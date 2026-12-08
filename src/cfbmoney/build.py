"""Turns raw ESPN payloads into tidy pandas frames.

Three tables come out of here:

``teams``    one row per FBS team (identity + conference).
``games``    one row per team-game (long format, so each game appears
             twice - once from each team's perspective).
``team_season``  one row per team with record, scoring and efficiency
             statistics aggregated over the season to date.
"""

from __future__ import annotations

import concurrent.futures
import logging
from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from . import config
from . import espn as espn_module

logger = logging.getLogger(__name__)

# Season statistics pulled out of ESPN's category tree.  Keys are
# ``<category>.<stat name>`` and values are the output column names.
STAT_FIELDS: dict[str, str] = {
  'passing.netPassingYardsPerGame': 'pass_yards_per_game',
  'passing.completionPct': 'completion_pct',
  'passing.interceptions': 'interceptions_thrown',
  'passing.QBRating': 'passer_rating',
  'rushing.rushingYardsPerGame': 'rush_yards_per_game',
  'rushing.yardsPerRushAttempt': 'yards_per_carry',
  'general.totalYardsPerGame': 'total_yards_per_game',
  'general.thirdDownConvPct': 'third_down_pct',
  'general.turnOverDifferential': 'turnover_differential',
  'general.fumblesLost': 'fumbles_lost',
  'scoring.totalPointsPerGame': 'points_per_game',
  'defensive.totalTackles': 'total_tackles',
  'defensive.sacks': 'sacks',
  'defensive.tacklesForLoss': 'tackles_for_loss',
  'defensiveInterceptions.interceptions': 'interceptions_caught',
}


def build_teams_frame(teams: list[dict[str, Any]]) -> pd.DataFrame:
  """Creates the team directory frame.

  Args:
    teams: Records produced by :meth:`espn.EspnClient.list_teams`.

  Returns:
    A frame indexed by position with one row per team.
  """
  frame = pd.DataFrame(teams)
  frame = frame.dropna(subset=['school']).drop_duplicates('team_id')
  return frame.sort_values(['conference', 'school']).reset_index(drop=True)


def _competitor_score(competitor: dict[str, Any]) -> float | None:
  """Extracts a numeric score from an ESPN competitor block."""
  score = competitor.get('score')
  if isinstance(score, dict):
    value = score.get('value')
    if value is not None:
      return float(value)
    display = score.get('displayValue')
    if display not in (None, ''):
      try:
        return float(display)
      except ValueError:
        return None
  if isinstance(score, int | float):
    return float(score)
  if isinstance(score, str) and score.strip():
    try:
      return float(score)
    except ValueError:
      return None
  return None


def _parse_team_games(
  client: espn_module.EspnClient,
  record: dict[str, Any],
) -> list[dict[str, Any]]:
  """Fetches and parses the schedule for one team into team-game rows."""
  team_id = record['team_id']
  try:
    payload = client.get_team_schedule(team_id)
  except espn_module.EspnError as exc:
    logger.warning('No schedule for %s: %s', record['school'], exc)
    return []

  team_rows: list[dict[str, Any]] = []
  for event in payload.get('events', []):
    competitions = event.get('competitions') or []
    if not competitions:
      continue
    competition = competitions[0]
    competitors = competition.get('competitors') or []
    me = next(
      (c for c in competitors if str(c.get('id')) == str(team_id)),
      None,
    )
    other = next(
      (c for c in competitors if str(c.get('id')) != str(team_id)),
      None,
    )
    if me is None or other is None:
      continue

    status = competition.get('status', {}).get('type', {}).get('name', '')
    completed = status == 'STATUS_FINAL'
    points_for = _competitor_score(me)
    points_against = _competitor_score(other)
    winner = me.get('winner')
    if winner is None and completed and points_for is not None:
      winner = points_for > (points_against or 0)

    team_rows.append(
      {
        'season': client.season,
        'game_id': competition.get('id') or event.get('id'),
        'date': event.get('date'),
        'week': (event.get('week') or {}).get('number'),
        'team_id': team_id,
        'school': record['school'],
        'conference': record['conference'],
        'opponent_id': other.get('id'),
        'opponent': other.get('team', {}).get('location'),
        'home_away': me.get('homeAway'),
        'neutral_site': bool(competition.get('neutralSite')),
        'conference_game': bool(competition.get('conferenceCompetition')),
        'completed': completed,
        'status': status,
        'points_for': points_for,
        'points_against': points_against,
        'won': bool(winner) if completed else None,
        'attendance': competition.get('attendance'),
        'venue': (competition.get('venue') or {}).get('fullName'),
      }
    )
  return team_rows


def build_games_frame(
  client: espn_module.EspnClient,
  teams_frame: pd.DataFrame,
  max_workers: int = 1,
) -> pd.DataFrame:
  """Fetches every team's schedule and flattens it to team-games.

  Args:
    client: A configured ESPN client.
    teams_frame: Output of :func:`build_teams_frame`.
    max_workers: Parallel workers for fetching schedules.

  Returns:
    One row per team-game with result, scores and context columns.
  """
  records = teams_frame.to_dict('records')
  rows: list[dict[str, Any]] = []

  if max_workers > 1:
    with concurrent.futures.ThreadPoolExecutor(
      max_workers=max_workers
    ) as executor:
      for result in executor.map(
        lambda rec: _parse_team_games(client, rec), records
      ):
        rows.extend(result)
  else:
    for record in records:
      rows.extend(_parse_team_games(client, record))

  frame = pd.DataFrame(rows)
  if frame.empty:
    return frame
  frame['date'] = pd.to_datetime(frame['date'], errors='coerce', utc=True)
  frame = tag_conference_games(frame)
  return frame.sort_values(['school', 'date']).reset_index(drop=True)


def flatten_team_stats(payload: dict[str, Any]) -> dict[str, float]:
  """Flattens ESPN's nested season statistics payload.

  Args:
    payload: Response from
      :meth:`espn.EspnClient.get_team_season_stats`.

  Returns:
    A mapping of output column name to numeric value for the subset of
    statistics listed in :data:`STAT_FIELDS`.
  """
  out: dict[str, float] = {}
  categories = (payload.get('splits') or {}).get('categories') or []
  for category in categories:
    cat_name = category.get('name')
    for stat in category.get('stats') or []:
      key = f'{cat_name}.{stat.get("name")}'
      column = STAT_FIELDS.get(key)
      if column is None:
        continue
      value = stat.get('value')
      if value is None:
        try:
          value = float(str(stat.get('displayValue', '')).replace(',', ''))
        except ValueError:
          continue
      out[column] = float(value)
  return out


def _parse_team_stats(
  client: espn_module.EspnClient,
  record: dict[str, Any],
) -> dict[str, Any] | None:
  """Fetches and flattens season stats for one team."""
  try:
    payload = client.get_team_season_stats(record['team_id'])
  except espn_module.EspnError as exc:
    logger.warning('No stats for %s: %s', record['school'], exc)
    return None
  stats = flatten_team_stats(payload)
  if not stats:
    return None
  stats.update(
    {
      'team_id': record['team_id'],
      'school': record['school'],
    }
  )
  return stats


def build_stats_frame(
  client: espn_module.EspnClient,
  teams_frame: pd.DataFrame,
  max_workers: int = 1,
) -> pd.DataFrame:
  """Fetches season statistics for every team.

  Args:
    client: A configured ESPN client.
    teams_frame: Output of :func:`build_teams_frame`.
    max_workers: Parallel workers for fetching statistics.

  Returns:
    One row per team with the statistics in :data:`STAT_FIELDS`.
  """
  records = teams_frame.to_dict('records')
  rows: list[dict[str, Any]] = []

  if max_workers > 1:
    with concurrent.futures.ThreadPoolExecutor(
      max_workers=max_workers
    ) as executor:
      for stats in executor.map(
        lambda rec: _parse_team_stats(client, rec), records
      ):
        if stats:
          rows.append(stats)
  else:
    for record in records:
      stats = _parse_team_stats(client, record)
      if stats:
        rows.append(stats)

  return pd.DataFrame(rows)


def _opponent_strength(games: pd.DataFrame) -> pd.DataFrame:
  """Computes a simple opponent win-percentage strength of schedule.

  Args:
    games: The team-game frame.

  Returns:
    A frame with ``school`` and ``opponent_win_pct`` columns.
  """
  completed = games[games['completed'] & games['won'].notna()]
  if completed.empty:
    return pd.DataFrame(columns=['school', 'opponent_win_pct'])
  record = (
    completed.groupby('school')['won']
    .mean()
    .rename('team_win_pct')
    .reset_index()
  )
  merged = completed.merge(
    record,
    left_on='opponent',
    right_on='school',
    how='left',
    suffixes=('', '_opp'),
  )
  strength = (
    merged.groupby('school')['team_win_pct']
    .mean()
    .rename('opponent_win_pct')
    .reset_index()
  )
  return strength


def build_team_season_frame(
  teams_frame: pd.DataFrame,
  games: pd.DataFrame,
  stats: pd.DataFrame,
) -> pd.DataFrame:
  """Aggregates games and statistics into one row per team.

  Args:
    teams_frame: Team directory.
    games: Team-game frame.
    stats: Season statistics frame.

  Returns:
    The season summary frame.
  """
  if games.empty:
    raise ValueError('No games available; fetch the season first.')

  played = games[games['completed'] & games['won'].notna()].copy()
  grouped = played.groupby('school')
  summary = pd.DataFrame(
    {
      'games_played': grouped.size(),
      'wins': grouped['won'].sum(),
      'points_for': grouped['points_for'].sum(),
      'points_against': grouped['points_against'].sum(),
    }
  ).reset_index()
  summary['wins'] = summary['wins'].astype(int)
  summary['losses'] = summary['games_played'] - summary['wins']
  summary['win_pct'] = summary['wins'] / summary['games_played']
  summary['points_per_game'] = summary['points_for'] / summary['games_played']
  summary['points_allowed_per_game'] = (
    summary['points_against'] / summary['games_played']
  )
  summary['point_margin_per_game'] = (
    summary['points_per_game'] - summary['points_allowed_per_game']
  )

  scheduled = (
    games.groupby('school').size().rename('games_scheduled').reset_index()
  )

  frame = teams_frame.merge(summary, on='school', how='left')
  frame = frame.merge(scheduled, on='school', how='left')
  frame = frame.merge(_opponent_strength(games), on='school', how='left')
  if not stats.empty:
    stat_columns = [
      c for c in stats.columns if c not in ('team_id', 'points_per_game')
    ]
    frame = frame.merge(stats[stat_columns], on='school', how='left')
  frame['season'] = games['season'].iloc[0]
  return frame.sort_values(
    ['win_pct', 'point_margin_per_game'], ascending=False
  ).reset_index(drop=True)


def dedupe_games(games: pd.DataFrame) -> pd.DataFrame:
  """Collapses the long team-game frame to one row per game.

  Args:
    games: Team-game frame.

  Returns:
    A frame with one row per unique ``game_id``.
  """
  if games.empty:
    return games
  return games.drop_duplicates('game_id').reset_index(drop=True)


def tag_conference_games(games: pd.DataFrame) -> pd.DataFrame:
  """Derives conference-game and game-type columns from the teams.

  ESPN's team schedule endpoint does not return the
  ``conferenceCompetition`` flag, so it cannot be trusted.  A game is a
  conference game when both teams are FBS members of the same
  conference that season (independents never play conference games).
  Opponents that never appear as a ``school`` are outside the FBS.

  Args:
    games (pd.DataFrame): Long team-game frame for a single season.

  Returns:
    pd.DataFrame: Copy with ``conference_game`` (bool) and ``game_type``
    (``conference``, ``nonconf_fbs`` or ``nonconf_fcs``).
  """
  out = games.copy()
  if out.empty or not {'school', 'opponent', 'conference'} <= set(out.columns):
    return out
  conference_of = out.drop_duplicates('school').set_index('school')[
    'conference'
  ]
  opponent_conference = out['opponent'].map(conference_of)
  opponent_fbs = opponent_conference.notna()
  same = (opponent_conference == out['conference']) & (
    out['conference'] != 'FBS Independents'
  )
  out['conference_game'] = same
  out['game_type'] = np.select(
    [same, opponent_fbs],
    ['conference', 'nonconf_fbs'],
    default='nonconf_fcs',
  )
  return out


#: Substrings in ESPN game notes identifying College Football Playoff games.
CFP_NOTE_KEYWORDS = ('Playoff', 'CFP', 'National Championship')

#: Sentinel rank ESPN assigns to unranked or TBD postseason competitors.
_ESPN_UNRANKED_SENTINEL = 99

#: Ordered keywords mapping ESPN CFP note headlines to round labels.
_CFP_ROUND_LABELS = (
  ('First Round', 'First Round'),
  ('Quarterfinal', 'Quarterfinal'),
  ('Semifinal', 'Semifinal'),
  ('National Championship', 'National Championship'),
)


def _cfp_round_label(note: str, is_cfp: bool) -> str:
  """Classifies a postseason headline into a CFP round label."""
  if not is_cfp:
    return ''
  for keyword, label in _CFP_ROUND_LABELS:
    if keyword in note:
      return label
  return 'CFP'


def _competitor_rank(competitor: dict[str, Any]) -> float:
  """Extracts a numeric CFP seed/rank from an ESPN competitor block."""
  rank = (competitor.get('curatedRank') or {}).get('current')
  if rank is None:
    return float('nan')
  try:
    value = int(rank)
  except (TypeError, ValueError):
    return float('nan')
  return float(value) if 0 < value < _ESPN_UNRANKED_SENTINEL else float('nan')


def _cfp_team_id(entry: dict[str, Any]) -> str:
  """Extracts an ESPN team id from a site or core ranking entry."""
  team = entry.get('team') or {}
  if team.get('id') is not None:
    return str(team['id'])
  ref = str(team.get('$ref', ''))
  if '/teams/' in ref:
    return ref.split('/teams/')[1].split('?')[0]
  return ''


def build_cfp_rankings_frame(
  client: espn_module.EspnClient,
  teams_frame: pd.DataFrame,
  week: int | None = None,
) -> pd.DataFrame:
  """Fetches CFP Selection Committee rankings for one week into a DataFrame.

  Args:
    client: A configured ESPN client.
    teams_frame: Output of :func:`build_teams_frame`.
    week: Regular-season week number, or ``None`` for the latest poll.

  Returns:
    DataFrame with ``season``, ``week``, ``cfp_rank``, ``previous_rank``,
    ``team_id``, ``school``, ``conference`` and ``record``; empty when no
    CFP rankings exist for that week.
  """
  payload = client.get_cfp_rankings(week)
  ranks = payload.get('ranks') or []
  if not ranks:
    return pd.DataFrame()
  poll_week = week
  if poll_week is None:
    poll_week = (payload.get('occurrence') or {}).get('number')
  id_map = (
    teams_frame.assign(team_id=teams_frame['team_id'].astype(str))
    .drop_duplicates('team_id')
    .set_index('team_id')
  )
  rows: list[dict[str, Any]] = []
  for item in ranks:
    tid = _cfp_team_id(item)
    school = (
      str(id_map.at[tid, 'school'])
      if tid in id_map.index
      else str((item.get('team') or {}).get('location', ''))
    )
    conference = (
      str(id_map.at[tid, 'conference']) if tid in id_map.index else ''
    )
    record = item.get('recordSummary') or (item.get('record') or {}).get(
      'summary', ''
    )
    rows.append(
      {
        'season': client.season,
        'week': int(poll_week) if poll_week is not None else np.nan,
        'cfp_rank': int(item.get('current', 0)),
        'previous_rank': int(item.get('previous', 0) or 0),
        'team_id': tid,
        'school': school,
        'conference': conference,
        'record': record,
      }
    )
  return pd.DataFrame(rows).sort_values('cfp_rank').reset_index(drop=True)


def build_postseason_frame(
  client: espn_module.EspnClient,
  teams_frame: pd.DataFrame,
  include_scheduled: bool = False,
) -> pd.DataFrame:
  """Fetches FBS bowl and CFP games for a season.

  Args:
    client: A configured ESPN client.
    teams_frame: Output of :func:`build_teams_frame`.
    include_scheduled: When ``True``, also includes scheduled bowls and
      CFP bracket games (including Quarterfinal bye pairings where the
      opponent is still ``TBD``).

  Returns:
    One row per postseason game with ``season``, ``game_id``, ``date``,
    ``bowl_name``, ``is_cfp``, ``cfp_round``, ``completed``, ``team_a``,
    ``team_b``, ``seed_a``, ``seed_b``, ``home_team``, ``score_a``,
    ``score_b``, ``winner``, ``loser``, ``margin`` and ``neutral_site``.
  """
  try:
    payload = client.get_postseason_scoreboard()
  except espn_module.EspnError as exc:
    logger.warning('No postseason scoreboard for %d: %s', client.season, exc)
    return pd.DataFrame()
  fbs_schools = set(teams_frame['school'].dropna())
  rows: list[dict[str, Any]] = []
  for event in payload.get('events', []):
    competitions = event.get('competitions') or []
    if not competitions:
      continue
    comp = competitions[0]
    status = comp.get('status', {}).get('type', {}).get('name', '')
    completed = status == 'STATUS_FINAL'
    if not completed and not include_scheduled:
      continue
    competitors = comp.get('competitors') or []
    if len(competitors) < 2:
      continue
    c0, c1 = competitors[0], competitors[1]
    t0 = (c0.get('team') or {}).get('location') or 'TBD'
    t1 = (c1.get('team') or {}).get('location') or 'TBD'
    note = ((comp.get('notes') or [{}])[0]).get('headline', '')
    is_cfp = any(keyword in note for keyword in CFP_NOTE_KEYWORDS)
    in_fbs = (t0 in fbs_schools, t1 in fbs_schools)
    if completed:
      if not all(in_fbs):
        continue
      s0 = _competitor_score(c0)
      s1 = _competitor_score(c1)
      if s0 is None or s1 is None or s0 == s1:
        continue
      winner, loser = (t0, t1) if s0 > s1 else (t1, t0)
      margin: float = abs(s0 - s1)
    else:
      if is_cfp:
        if not any(in_fbs):
          continue
      elif not all(in_fbs):
        continue
      s0, s1 = np.nan, np.nan
      winner, loser = '', ''
      margin = np.nan
    home_team = ''
    for comp_team, loc in ((c0, t0), (c1, t1)):
      if comp_team.get('homeAway') == 'home' and loc in fbs_schools:
        home_team = loc
        break
    rows.append(
      {
        'season': client.season,
        'game_id': comp.get('id') or event.get('id'),
        'date': event.get('date'),
        'bowl_name': note or event.get('name', ''),
        'is_cfp': is_cfp,
        'cfp_round': _cfp_round_label(note, is_cfp),
        'completed': completed,
        'team_a': t0,
        'team_b': t1,
        'seed_a': _competitor_rank(c0),
        'seed_b': _competitor_rank(c1),
        'home_team': home_team,
        'score_a': s0,
        'score_b': s1,
        'winner': winner,
        'loser': loser,
        'margin': margin,
        'neutral_site': bool(comp.get('neutralSite')),
      }
    )
  return pd.DataFrame(rows)


def write_frames(frames: dict[str, pd.DataFrame], season: int) -> None:
  """Writes frames to ``data/processed`` as CSV files.

  Args:
    frames: Mapping of logical table name to frame.
    season: Season year, used in the filenames.
  """
  config.ensure_directories()
  for name, frame in frames.items():
    path = config.PROCESSED_DIR / f'{name}_{season}.csv'
    frame.to_csv(path, index=False)
    logger.info('Wrote %s rows to %s', len(frame), path)


def read_frame(name: str, season: int) -> pd.DataFrame:
  """Reads a previously written processed frame.

  Args:
    name: Logical table name, e.g. ``team_season``.
    season: Season year.

  Returns:
    The frame.

  Raises:
    FileNotFoundError: If the table has not been built yet.
  """
  path = config.PROCESSED_DIR / f'{name}_{season}.csv'
  if not path.exists():
    raise FileNotFoundError(
      f'{path} is missing; run "python -m cfbmoney fetch" first.'
    )
  return pd.read_csv(path)


def iter_headline(schools: Iterable[str]) -> list[str]:
  """Returns the configured headline programs present in ``schools``."""
  available = set(schools)
  return [s for s in config.HEADLINE_PROGRAMS if s in available]
