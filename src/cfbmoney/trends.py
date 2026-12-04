"""In-season trends: how 2026 compares with past seasons at the same point.

Every in-progress number in the report carries the same caveat: early
season schedules are full of non-conference mismatches, so money looks
stronger than it will by December.  This module removes the guesswork
by replaying completed seasons week by week:

* **Season clock** - seasons are lined up on games played per team, not
  on the week number.  2024 and 2025 ran 14 regular-season weeks against
  13 in 2023 and 2026, which leaves them a full game behind at the same
  week number by November.
* **Same-point comparison** - the money correlation and the richer
  team's win rate *at the same point* of every season, so 2026 is judged
  against 2023-25 after the same number of games rather than against
  their finals.
* **Upsets** - games won by the team with less than half the
  opponent's budget, and how often that happens.
* **Expectation vs reality** - a forecast from last season's margin and
  this season's budget, fitted on completed seasons *at the same point*,
  applied to 2026.
* **Contenders** - the teams with at most one loss at the same point of
  each season, how many come from the richest fifth of budgets, and how
  many of them went on to finish with two losses or fewer.
* **Scorecard** - the headline tests replayed at the week of the last
  report and now, so each update can say what held and what moved.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from collections.abc import Sequence

import numpy as np
import pandas as pd
from scipy import stats

from . import build
from . import drivers

logger = logging.getLogger(__name__)

MONEY = 'football_expenses'
MARGIN = 'point_margin_per_game'

#: Share of teams in action that makes a week part of the regular season.
#: Ordinary weeks run above 0.65; conference-championship week is about
#: 0.15 and Army-Navy week 0.02.
REGULAR_WEEK_MIN_SHARE = 0.4

#: Budget ratio (richer / poorer) that makes a game a money mismatch.
MISMATCH_RATIO = 2.0

#: Budget quantile above which a team is in the richest fifth.
TOP_FIFTH_QUANTILE = 0.8

#: Number of budget tiers.
TIERS = 5

#: Wins that make a team bowl eligible.
BOWL_WINS = 6

#: Maximum wins over FCS opponents that count toward NCAA bowl eligibility.
MAX_COUNTABLE_FCS_WINS = 1

#: Fewest games on either side before a rate is tested.
MIN_TEST_GAMES = 20

#: Fewest teams with both a margin and a budget for a correlation.
MIN_CORRELATION_TEAMS = 20

#: Fewest team-seasons to fit the forecast on, and to apply it to.
MIN_FORECAST_TRAIN = 30
MIN_FORECAST_TEST = 10

#: Stages of the season as (label, first week, last week).
SEASON_STAGES = (
  ('Weeks 1-4', 1, 4),
  ('Weeks 5-8', 5, 8),
  ('Weeks 9-12', 9, 12),
  ('Weeks 13+', 13, 99),
)

#: First week of the late-season stages: November, give or take a week.
LATE_STAGE_START = 9

#: Columns of the :func:`scorecard` frame.
SCORECARD_COLUMNS = [
  'week',
  'claim',
  'value',
  'baseline',
  'low',
  'high',
  'p',
  'n',
]

#: One week applied to every season, or a season-to-week mapping from
#: :func:`matched_weeks`.
WeekCut = int | Mapping[int, int]


def season_money(panel: pd.DataFrame, season: int) -> pd.Series:
  """Returns positive football spending for one season keyed by school."""
  frame = panel[panel['season'] == season]
  spend = frame.set_index('school')[MONEY]
  spend = spend[spend > 0]
  return spend[~spend.index.duplicated()]


def played_games(games: pd.DataFrame) -> pd.DataFrame:
  """Returns completed team-game rows with a ``margin`` and game type."""
  tagged = build.tag_conference_games(games)
  done = tagged[tagged['completed'].fillna(False).astype(bool)].dropna(
    subset=['points_for', 'points_against', 'week']
  )
  return done.assign(
    margin=done['points_for'] - done['points_against'],
    week=done['week'].astype(int),
  )


def week_cut(week: WeekCut | None, season: int) -> int | None:
  """Returns the last week to count for ``season``.

  Args:
    week (WeekCut | None): One week for every season, a season-to-week
      mapping from :func:`matched_weeks`, or ``None`` for no cut-off.
    season (int): Season being cut.

  Returns:
    int | None: The cut-off week.  ``None`` keeps the whole season; a
    season missing from a mapping gets ``0`` and so keeps nothing.
  """
  if week is None:
    return None
  if isinstance(week, Mapping):
    return int(week.get(season, 0))
  return int(week)


def regular_season_weeks(games: pd.DataFrame) -> int:
  """Returns the last week of the regular season, read off the schedule.

  Seasons differ in length, so this cannot be a constant: 2023 and 2026
  fit 13 weeks before the conference championships, 2024 and 2025 fit
  14.  The regular season ends with the last week in which at least
  :data:`REGULAR_WEEK_MIN_SHARE` of teams are in action.  Scheduled games
  count, so the answer is known before the season is over.

  Args:
    games (pd.DataFrame): Long team-game frame for a single season.

  Returns:
    int: The final regular-season week, or ``0`` without a schedule.
  """
  if games.empty or not {'week', 'school'} <= set(games.columns):
    return 0
  rows = games.dropna(subset=['week'])
  if rows.empty:
    return 0
  active = rows.groupby(rows['week'].astype(int))['school'].nunique()
  full = active[active >= REGULAR_WEEK_MIN_SHARE * rows['school'].nunique()]
  return int(full.index.max()) if not full.empty else 0


def season_clock(games: pd.DataFrame) -> pd.Series:
  """Mean games played per team through each week of one season.

  The clock, not the week number, is what lines seasons up: a second
  bye week leaves 2024 and 2025 a full game behind 2023 and 2026 at the
  same week number by November.

  Args:
    games (pd.DataFrame): Long team-game frame for a single season.

  Returns:
    pd.Series: Cumulative games per team indexed by week; empty before
    the first completed game.
  """
  if games.empty:
    return pd.Series(dtype=float)
  played = played_games(games)
  if played.empty:
    return pd.Series(dtype=float)
  teams = games['school'].nunique()
  return played.groupby('week').size().sort_index().cumsum() / teams


def _clock_at(clock: pd.Series, week: int) -> float:
  """Returns the clock reading at ``week``, or NaN before any game."""
  to_date = clock[clock.index <= week]
  return float(to_date.iloc[-1]) if not to_date.empty else float('nan')


def _match(
  clocks: Mapping[int, pd.Series],
  ends: Mapping[int, int],
  season: int,
  week: int,
) -> dict[int, int]:
  """Matches ``week`` of ``season`` to the same point of other seasons.

  Args:
    clocks (Mapping[int, pd.Series]): :func:`season_clock` per season.
    ends (Mapping[int, int]): :func:`regular_season_weeks` per season.
    season (int): The in-progress season.
    week (int): A week of the in-progress season.

  Returns:
    dict[int, int]: Season to matched week; see :func:`matched_weeks`.
  """
  current = clocks.get(season)
  if current is None or current.empty:
    return {}
  target = _clock_at(current, week)
  if np.isnan(target):
    return {}
  end = ends.get(season, 0)
  out: dict[int, int] = {}
  for year, clock in clocks.items():
    if clock.empty:
      continue
    if year == season:
      out[int(year)] = int(week)
      continue
    year_end = ends.get(year, 0)
    if end and year_end and week > end:
      # Past the regular season: championship week meets championship
      # week, however many weeks each season took to get there.
      out[int(year)] = int(min(year_end + week - end, clock.index.max()))
      continue
    regular = clock[clock.index <= year_end] if year_end else clock
    if regular.empty:
      regular = clock
    out[int(year)] = int((regular - target).abs().idxmin())
  return out


def matched_weeks(
  games_by_season: Mapping[int, pd.DataFrame], season: int, week: int
) -> dict[int, int]:
  """Finds the week of every season that matches ``week`` of ``season``.

  Seasons are matched on games played per team (:func:`season_clock`)
  rather than on the week number, so a season with a second bye week is
  read one week later.  Once the regular season is over the match is by
  weeks past its end instead, so championship week lines up with
  championship week.

  Args:
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (int): A completed week of the in-progress season.

  Returns:
    dict[int, int]: Season to the last week to count.  ``season`` maps
    to ``week`` itself; seasons with no completed games are left out.
    Pass the result wherever a :data:`WeekCut` is accepted.
  """
  clocks = {
    int(year): season_clock(games) for year, games in games_by_season.items()
  }
  ends = {
    int(year): regular_season_weeks(games)
    for year, games in games_by_season.items()
  }
  return _match(clocks, ends, season, week)


def _richer_win(rows: pd.DataFrame, spend: pd.Series) -> tuple[float, int]:
  """Returns the richer side's win rate and the number of games."""
  own = rows['school'].map(spend)
  opp = rows['opponent'].map(spend)
  usable = rows[
    own.notna() & opp.notna() & (own != opp) & (rows['margin'] != 0)
  ]
  if usable.empty:
    return float('nan'), 0
  richer = own[usable.index] > opp[usable.index]
  won = usable['margin'] > 0
  # Each game appears twice (once per team), so halve the count.
  return float((richer == won).mean()), int(len(usable) // 2)


def week_by_week(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  max_week: int | None = None,
) -> pd.DataFrame:
  """Replays every season cumulatively, one week at a time.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    max_week (int | None): Last week to replay; defaults to each
      season's final week.

  Returns:
    pd.DataFrame: One row per season and week with ``r_margin`` (log
    spending vs margin per game to date), ``richer_win_conf`` and
    ``richer_win_nonconf`` (cumulative), ``conf_share`` (conference
    share of FBS-vs-FBS games to date), ``teams``, ``games_per_team``
    (the :func:`season_clock`) and ``regular_season`` (whether the week
    is part of the regular season).
  """
  rows = []
  for season, games in sorted(games_by_season.items()):
    spend = season_money(panel, season)
    if spend.empty or games.empty:
      continue
    played = played_games(games)
    last = int(played['week'].max()) if not played.empty else 0
    if max_week is not None:
      last = min(last, max_week)
    clock = season_clock(games)
    regular = regular_season_weeks(games)
    for week in range(1, last + 1):
      to_date = played[played['week'] <= week]
      per_team = to_date.groupby('school')['margin'].mean()
      joined = pd.DataFrame({'m': per_team, 's': spend}).dropna()
      if len(joined) < MIN_CORRELATION_TEAMS:
        continue
      r_margin = float(
        stats.pearsonr(np.log10(joined['s']), joined['m']).statistic
      )
      conf = to_date[to_date['game_type'] == 'conference']
      nonconf = to_date[to_date['game_type'] == 'nonconf_fbs']
      conf_rate, conf_games = _richer_win(conf, spend)
      nonconf_rate, nonconf_games = _richer_win(nonconf, spend)
      fbs_games = conf_games + nonconf_games
      rows.append(
        {
          'season': int(season),
          'week': week,
          'teams': len(joined),
          'r_margin': r_margin,
          'richer_win_conf': conf_rate,
          'richer_win_nonconf': nonconf_rate,
          'conf_games': conf_games,
          'nonconf_games': nonconf_games,
          'conf_share': conf_games / fbs_games if fbs_games else np.nan,
          'games_per_team': _clock_at(clock, week),
          'regular_season': week <= regular,
        }
      )
  return pd.DataFrame(rows)


def _weekly_matches(
  weekly: pd.DataFrame, season: int, week: int
) -> dict[int, int]:
  """Matched weeks read from a :func:`week_by_week` frame.

  Frames without the clock columns fall back to the same week number
  for every season.

  Args:
    weekly (pd.DataFrame): Output of :func:`week_by_week`.
    season (int): The in-progress season.
    week (int): A week of the in-progress season.

  Returns:
    dict[int, int]: Season to matched week.
  """
  seasons = [int(year) for year in weekly['season'].unique()]
  same_number = dict.fromkeys(seasons, int(week))
  if not {'games_per_team', 'regular_season'} <= set(weekly.columns):
    return same_number
  clocks: dict[int, pd.Series] = {}
  ends: dict[int, int] = {}
  for year, group in weekly.groupby('season'):
    clocks[int(year)] = group.set_index('week')['games_per_team'].dropna()
    regular = group[group['regular_season'].astype(bool)]['week']
    ends[int(year)] = int(regular.max()) if not regular.empty else 0
  return _match(clocks, ends, season, week) or same_number


def same_week_comparison(
  weekly: pd.DataFrame, season: int, week: int
) -> pd.DataFrame:
  """Lines up every season at the same point next to its final value.

  Completed seasons are read at the week that matches ``week`` of the
  in-progress season on games played (:func:`matched_weeks`), which is
  not always the same week number.

  Args:
    weekly (pd.DataFrame): Output of :func:`week_by_week`.
    season (int): The in-progress season.
    week (int): The in-progress season's latest completed week.

  Returns:
    pd.DataFrame: One row per season with ``week`` (the matched week),
    ``games_per_team``, ``r_at_week``, ``conf_share_at_week``,
    ``richer_win_conf_at_week`` and, for completed seasons, ``r_final``
    and ``richer_win_conf_final``.
  """
  if weekly.empty:
    return pd.DataFrame()
  cuts = _weekly_matches(weekly, season, week)
  rows = []
  for year, group in weekly.groupby('season'):
    at = group[group['week'] <= cuts.get(int(year), 0)]
    if at.empty:
      continue
    point = at.iloc[-1]
    final = group.iloc[-1]
    rows.append(
      {
        'season': int(year),
        'week': int(point['week']),
        'teams': int(final['teams']) if 'teams' in weekly.columns else np.nan,
        'games_per_team': float(point.get('games_per_team', np.nan)),
        'r_at_week': float(point['r_margin']),
        'conf_share_at_week': float(point['conf_share']),
        'richer_win_conf_at_week': float(point['richer_win_conf']),
        'conf_games_at_week': int(point['conf_games']),
        'r_final': float(final['r_margin']) if year != season else np.nan,
        'richer_win_conf_final': (
          float(final['richer_win_conf']) if year != season else np.nan
        ),
      }
    )
  return pd.DataFrame(rows)


def projected_final_r(comparison: pd.DataFrame, season: int) -> float:
  """Projects the in-progress season's final r from past fade rates.

  Each completed season's final r is divided by its r at the same point;
  the mean of those ratios is applied to the in-progress value.

  Args:
    comparison (pd.DataFrame): Output of :func:`same_week_comparison`.
    season (int): The in-progress season.

  Returns:
    float: The projected final r, or NaN without both sides.
  """
  if comparison.empty:
    return float('nan')
  done = comparison[comparison['season'] < season].dropna(
    subset=['r_final', 'r_at_week']
  )
  current = comparison[comparison['season'] == season]
  if done.empty or current.empty:
    return float('nan')
  ratio = (done['r_final'] / done['r_at_week']).mean()
  return float(current['r_at_week'].iloc[0] * ratio)


def _rate_test(
  hits: int, total: int, past_hits: int, past_total: int
) -> dict[str, float]:
  """Compares an in-progress rate with completed seasons pooled.

  A two-sided Fisher exact test on the 2x2 table of hits and misses.
  Both sides are samples, so this is the right test whenever a 2026
  share is set against a 2023-25 share.

  Args:
    hits (int): In-progress successes.
    total (int): In-progress trials.
    past_hits (int): Successes over completed seasons.
    past_total (int): Trials over completed seasons.

  Returns:
    dict[str, float]: ``rate``, ``n``, ``past_rate``, ``past_n`` and
    ``p``; empty when either side has no trials.
  """
  if total <= 0 or past_total <= 0:
    return {}
  result = stats.fisher_exact(
    [[hits, total - hits], [past_hits, past_total - past_hits]]
  )
  return {
    'rate': hits / total,
    'n': float(total),
    'past_rate': past_hits / past_total,
    'past_n': float(past_total),
    'p': float(result.pvalue),
  }


def conf_rate_test(comparison: pd.DataFrame, season: int) -> dict[str, float]:
  """Tests the richer side's conference win rate against past seasons.

  Completed seasons are pooled at the same point of the season and set
  against the in-progress season with :func:`_rate_test`, the same test
  the upset rate uses.

  Args:
    comparison (pd.DataFrame): Output of :func:`same_week_comparison`.
    season (int): The in-progress season.

  Returns:
    dict[str, float]: ``rate``, ``n``, ``past_rate``, ``past_n`` and
    ``p``; empty with fewer than :data:`MIN_TEST_GAMES` conference games
    on either side.
  """
  if comparison.empty:
    return {}
  usable = comparison.dropna(
    subset=['richer_win_conf_at_week', 'conf_games_at_week']
  )
  games = usable['conf_games_at_week'].astype(int)
  # The rate is wins over games, so the product is a whole number.
  wins = (usable['richer_win_conf_at_week'] * games).round().astype(int)
  now = usable['season'] == season
  past = usable['season'] < season
  if games[now].sum() < MIN_TEST_GAMES or games[past].sum() < MIN_TEST_GAMES:
    return {}
  return _rate_test(
    int(wins[now].sum()),
    int(games[now].sum()),
    int(wins[past].sum()),
    int(games[past].sum()),
  )


def upsets(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  week: WeekCut,
  ratio: float = MISMATCH_RATIO,
) -> tuple[pd.DataFrame, pd.DataFrame]:
  """Finds wins by teams with a fraction of the opponent's budget.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    week (WeekCut): Only games through this week count, so seasons are
      compared at the same point.
    ratio (float): Minimum budget ratio (richer / poorer) for a game
      to count as a money mismatch.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame]: A per-season summary (mismatch
    games, upsets, upset rate) and every upset with the winner, loser,
    budgets, ratio, score and week.
  """
  summary_rows = []
  upset_rows = []
  for season, games in sorted(games_by_season.items()):
    spend = season_money(panel, season)
    if spend.empty or games.empty:
      continue
    played = played_games(games)
    played = played[played['week'] <= week_cut(week, season)]
    own = played['school'].map(spend)
    opp = played['opponent'].map(spend)
    # Keep one row per game: the poorer side's perspective.
    poorer = played[own.notna() & opp.notna() & (opp >= own * ratio)]
    poorer = poorer[poorer['margin'] != 0]
    wins = poorer[poorer['margin'] > 0]
    summary_rows.append(
      {
        'season': int(season),
        'mismatches': len(poorer),
        'upsets': len(wins),
        'upset_rate': len(wins) / len(poorer) if len(poorer) else np.nan,
      }
    )
    for row in wins.itertuples():
      upset_rows.append(
        {
          'season': int(season),
          'week': int(row.week),
          'winner': row.school,
          'winner_conf': row.conference,
          'loser': row.opponent,
          'winner_spend': float(spend[row.school]),
          'loser_spend': float(spend[row.opponent]),
          'ratio': float(spend[row.opponent] / spend[row.school]),
          'score': f'{int(row.points_for)}-{int(row.points_against)}',
          'game_type': row.game_type,
        }
      )
  summary = pd.DataFrame(summary_rows)
  details = pd.DataFrame(upset_rows)
  if not details.empty:
    details = details.sort_values(
      ['season', 'ratio'], ascending=[True, False]
    ).reset_index(drop=True)
  return summary, details


def upset_rate_test(summary: pd.DataFrame, season: int) -> dict[str, float]:
  """Tests the in-progress upset rate against past seasons pooled.

  Args:
    summary (pd.DataFrame): Per-season summary from :func:`upsets`.
    season (int): The in-progress season.

  Returns:
    dict[str, float]: Current and past rates and counts plus a two-sided
    Fisher exact ``p``, or empty when either side has no games.
  """
  if summary.empty:
    return {}
  current = summary[summary['season'] == season]
  past = summary[summary['season'] < season]
  if current.empty or past.empty:
    return {}
  return _rate_test(
    int(current['upsets'].sum()),
    int(current['mismatches'].sum()),
    int(past['upsets'].sum()),
    int(past['mismatches'].sum()),
  )


def margin_to_date(
  games_by_season: Mapping[int, pd.DataFrame], week: WeekCut
) -> pd.DataFrame:
  """Returns each team's margin against FBS opponents through ``week``.

  FCS games are dropped: they are scheduled unevenly and won by about
  30 points, which would swamp a three- or four-game sample.

  Args:
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    week (WeekCut): Last week included.

  Returns:
    pd.DataFrame: ``season``, ``school``, ``fbs_margin`` and
    ``fbs_games``.
  """
  frames = []
  for season, games in sorted(games_by_season.items()):
    if games.empty:
      continue
    played = played_games(games)
    played = played[
      (played['week'] <= week_cut(week, season))
      & (played['game_type'] != 'nonconf_fcs')
    ]
    grouped = played.groupby('school')['margin'].agg(['mean', 'size'])
    frames.append(
      pd.DataFrame(
        {
          'season': int(season),
          'school': grouped.index,
          'fbs_margin': grouped['mean'].to_numpy(),
          'fbs_games': grouped['size'].to_numpy(),
        }
      )
    )
  if not frames:
    return pd.DataFrame()
  return pd.concat(frames, ignore_index=True)


def expectation_vs_reality(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  season: int,
  week: WeekCut,
  top_n: int = 8,
  min_games: int = 2,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
  """Compares each team with a same-point forecast from last year and budget.

  The forecast is fitted on completed seasons using their margin
  against FBS opponents *at the same point of the season*, so
  early-season schedule quirks are baked into the expectation rather
  than mistaken for surprises.

  Args:
    panel (pd.DataFrame): Multi-season frame.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (WeekCut): The in-progress season's latest completed week, or
      the matched weeks of every season.
    top_n (int): Rows in each list.
    min_games (int): Minimum FBS games played to be ranked.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]: Biggest
    positive surprises, biggest disappointments, and fit statistics
    (``r_forecast`` between forecast and actual, coefficients, ``n``).
  """
  empty = pd.DataFrame()
  to_date = margin_to_date(games_by_season, week)
  if to_date.empty:
    return empty, empty, {}
  data = drivers.add_prior_margin(panel)
  data = data[data[MONEY] > 0].copy()
  data['log_money'] = np.log10(data[MONEY].astype(float))
  data = data.merge(to_date, on=['season', 'school'], how='inner')
  data = data[data['fbs_games'] >= min_games].dropna(
    subset=['prior_margin', 'log_money', 'fbs_margin']
  )
  train = data[data['season'] < season]
  test = data[data['season'] == season]
  if len(train) < MIN_FORECAST_TRAIN or len(test) < MIN_FORECAST_TEST:
    return empty, empty, {}
  design = np.column_stack(
    [np.ones(len(train)), train['prior_margin'], train['log_money']]
  )
  beta, *_ = np.linalg.lstsq(design, train['fbs_margin'].to_numpy(), rcond=None)
  forecast = (
    beta[0] + beta[1] * test['prior_margin'] + beta[2] * test['log_money']
  )
  columns = [
    'school',
    'conference',
    MONEY,
    'prior_margin',
    'fbs_margin',
    'fbs_games',
  ]
  out = test[columns].assign(
    expected=forecast, surprise=test['fbs_margin'] - forecast
  )
  fit = {
    'n': float(len(out)),
    'r_forecast': float(stats.pearsonr(out['expected'], out['fbs_margin'])[0]),
    'coef_prior': float(beta[1]),
    'coef_money': float(beta[2]),
    'train_first': float(train['season'].min()),
    'train_last': float(train['season'].max()),
    'week': float(week_cut(week, season) or 0),
  }
  better = out.nlargest(top_n, 'surprise').reset_index(drop=True)
  worse = out.nsmallest(top_n, 'surprise').reset_index(drop=True)
  return better, worse, fit


def _records(played: pd.DataFrame) -> pd.DataFrame:
  """Returns wins, losses and games per school from team-game rows."""
  won = played['margin'] > 0
  lost = played['margin'] < 0
  return pd.DataFrame(
    {
      'wins': won.groupby(played['school']).sum(),
      'losses': lost.groupby(played['school']).sum(),
      'games': played.groupby('school').size(),
    }
  )


def contenders(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  season: int,
  week: WeekCut,
  max_losses: int = 1,
  min_games: int = 4,
) -> tuple[pd.DataFrame, pd.DataFrame]:
  """Finds the teams still in the playoff picture at the same point.

  A contender has at most ``max_losses`` losses through ``week``.  For
  each season the table reports how many contenders there are, how
  many come from the richest fifth of FBS budgets, the median budget of
  contenders against everyone else and, for completed seasons, how many
  of the same-point contenders finished the regular season (through
  :func:`regular_season_weeks`) with at most ``max_losses + 1`` losses.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (WeekCut): Last week counted, so seasons line up.
    max_losses (int): Most losses a contender may have at ``week``.
    min_games (int): Minimum games played to be counted.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame]: A per-season summary and the
    in-progress season's contenders with budget, budget rank, record
    and margin per game.
  """
  summary_rows = []
  details = pd.DataFrame()
  for year, games in sorted(games_by_season.items()):
    spend = season_money(panel, year)
    if spend.empty or games.empty:
      continue
    played = played_games(games)
    to_date = played[played['week'] <= week_cut(week, year)]
    records = _records(to_date)
    records = records[records['games'] >= min_games]
    records = records.join(spend.rename('spend'), how='inner')
    if records.empty:
      continue
    records['rank'] = records['spend'].rank(ascending=False, method='min')
    records['top_fifth'] = records['spend'] >= spend.quantile(
      TOP_FIFTH_QUANTILE
    )
    alive = records[records['losses'] <= max_losses]
    others = records[records['losses'] > max_losses]
    row = {
      'season': int(year),
      'teams': int(len(records)),
      'contenders': int(len(alive)),
      'from_top_fifth': int(alive['top_fifth'].sum()),
      'median_budget_contenders': float(alive['spend'].median()),
      'median_budget_others': float(others['spend'].median()),
      'poorest_contender': alive['spend'].idxmin() if len(alive) else None,
      'poorest_budget': float(alive['spend'].min()) if len(alive) else np.nan,
      'survived': np.nan,
    }
    if year != season:
      final = _records(played[played['week'] <= regular_season_weeks(games)])
      final = final.reindex(alive.index)
      row['survived'] = int((final['losses'] <= max_losses + 1).sum())
    summary_rows.append(row)
    if year == season and not alive.empty:
      per_game = to_date.groupby('school')['margin'].mean()
      conf = to_date.groupby('school')['conference'].first()
      details = pd.DataFrame(
        {
          'school': alive.index,
          'conference': conf.reindex(alive.index).to_numpy(),
          MONEY: alive['spend'].to_numpy(),
          'budget_rank': alive['rank'].astype(int).to_numpy(),
          'wins': alive['wins'].astype(int).to_numpy(),
          'losses': alive['losses'].astype(int).to_numpy(),
          MARGIN: per_game.reindex(alive.index).to_numpy(),
        }
      ).sort_values(['losses', MARGIN], ascending=[True, False])
      details = details.reset_index(drop=True)
  return pd.DataFrame(summary_rows), details


def contender_share_test(
  summary: pd.DataFrame, season: int
) -> dict[str, float]:
  """Tests the richest fifth's share of contenders against past seasons.

  A dozen contenders is a small sample: one team is eight points of
  share.  The test says whether a "cheaper" or "richer" field is more
  than that.

  Args:
    summary (pd.DataFrame): Per-season summary from :func:`contenders`.
    season (int): The in-progress season.

  Returns:
    dict[str, float]: Current and past shares and counts plus a
    two-sided Fisher exact ``p``, or empty when either side is empty.
  """
  if summary.empty:
    return {}
  current = summary[summary['season'] == season]
  past = summary[summary['season'] < season]
  if current.empty or past.empty:
    return {}
  return _rate_test(
    int(current['from_top_fifth'].sum()),
    int(current['contenders'].sum()),
    int(past['from_top_fifth'].sum()),
    int(past['contenders'].sum()),
  )


def contender_dropouts(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  season: int,
  week: int,
  since_week: int | None = None,
  min_games: int = 4,
) -> pd.DataFrame:
  """Lists teams that were contenders at ``since_week`` and are not now.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (int): Latest completed week.
    since_week (int | None): Week to compare against, normally the week
      of the previous report; defaults to ``week - 1``.
    min_games (int): Passed to :func:`contenders`.

  Returns:
    pd.DataFrame: ``school``, ``conference``, ``football_expenses``,
    ``margin_before`` (per game, through ``since_week``) and ``record``
    now; empty when nobody dropped.
  """
  before_week = week - 1 if since_week is None else since_week
  if before_week < 1 or before_week >= week or season not in games_by_season:
    return pd.DataFrame()
  current = {season: games_by_season[season]}
  _, before = contenders(
    panel, current, season, before_week, min_games=min_games
  )
  _, after = contenders(panel, current, season, week, min_games=min_games)
  if before.empty:
    return pd.DataFrame()
  gone = before[~before['school'].isin(after.get('school', []))]
  if gone.empty:
    return pd.DataFrame()
  played = played_games(games_by_season[season])
  now = _records(played[played['week'] <= week]).reindex(gone['school'])
  return pd.DataFrame(
    {
      'school': gone['school'].to_numpy(),
      'conference': gone['conference'].to_numpy(),
      MONEY: gone[MONEY].to_numpy(),
      'margin_before': gone[MARGIN].to_numpy(),
      'record': [
        f'{int(w)}-{int(lo)}'
        for w, lo in zip(now['wins'], now['losses'], strict=True)
      ],
    }
  )


def projection_track(
  weekly: pd.DataFrame, season: int, first_week: int = 4
) -> pd.DataFrame:
  """Replays the fade forecast: what it projected at each past week.

  At week ``w`` the projection is the in-progress ``r`` times the mean
  ratio of final to same-point ``r`` across completed seasons, exactly
  as :func:`projected_final_r` computes it for the current week.

  Args:
    weekly (pd.DataFrame): Output of :func:`week_by_week`.
    season (int): The in-progress season.
    first_week (int): First week to show; earlier weeks are too noisy.

  Returns:
    pd.DataFrame: ``week``, ``r_at_week`` and ``projected_final``.
  """
  if weekly.empty:
    return pd.DataFrame()
  done = weekly[weekly['season'] < season]
  current = weekly[weekly['season'] == season].set_index('week')['r_margin']
  if done.empty or current.empty:
    return pd.DataFrame()
  finals = done.groupby('season')['r_margin'].last()
  rows = []
  for week, r_now in current.items():
    if week < first_week:
      continue
    cuts = _weekly_matches(weekly, season, int(week))
    ratios = []
    for year, final in finals.items():
      at = done[
        (done['season'] == year) & (done['week'] == cuts.get(int(year), 0))
      ]
      if not at.empty:
        ratios.append(float(final / at['r_margin'].iloc[0]))
    if not ratios:
      continue
    rows.append(
      {
        'week': int(week),
        'r_at_week': float(r_now),
        'projected_final': float(r_now * np.mean(ratios)),
      }
    )
  return pd.DataFrame(rows)


def late_season_edge(
  panel: pd.DataFrame, games_by_season: Mapping[int, pd.DataFrame]
) -> pd.DataFrame:
  """Richer team's win rate in conference games by stage of the season.

  Tests the "depth wins November" idea: if a bigger budget buys depth,
  the richer side should win more often late in the year than in
  September and October.  Conference games only, so the matchups are
  comparable across stages.  Stages are not cumulative.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.

  Returns:
    pd.DataFrame: ``season``, ``stage``, ``richer_win`` and ``games``.
  """
  rows = []
  for season, games in sorted(games_by_season.items()):
    spend = season_money(panel, season)
    if spend.empty or games.empty:
      continue
    played = played_games(games)
    conf = played[played['game_type'] == 'conference']
    for label, lo, hi in SEASON_STAGES:
      stage = conf[(conf['week'] >= lo) & (conf['week'] <= hi)]
      rate, n = _richer_win(stage, spend)
      if n:
        rows.append(
          {
            'season': int(season),
            'stage': label,
            'richer_win': rate,
            'games': n,
          }
        )
  return pd.DataFrame(rows)


def late_edge_test(edge: pd.DataFrame) -> dict[str, float]:
  """Tests whether the richer side wins more conference games late.

  The stages starting at :data:`LATE_STAGE_START` or later are pooled and
  set against the earlier ones with :func:`_rate_test`, so every game
  counts once however the stages are cut.

  Args:
    edge (pd.DataFrame): The rows of :func:`late_season_edge` to pool:
      the completed seasons, or the in-progress season on its own.

  Returns:
    dict[str, float]: ``late_rate`` and ``late_games``, ``early_rate`` and
    ``early_games``, ``gap`` (late minus early, as a share) and a
    two-sided Fisher exact ``p``; empty with fewer than
    :data:`MIN_TEST_GAMES` games on either side.
  """
  if edge is None or edge.empty:
    return {}
  starts = {label: first for label, first, _ in SEASON_STAGES}
  first_week = edge['stage'].map(starts)
  games = edge['games'].astype(int)
  # The rate is wins over games, so the product is a whole number.
  wins = (edge['richer_win'] * games).round().astype(int)
  late = first_week >= LATE_STAGE_START
  early = first_week < LATE_STAGE_START
  if min(games[late].sum(), games[early].sum()) < MIN_TEST_GAMES:
    return {}
  test = _rate_test(
    int(wins[late].sum()),
    int(games[late].sum()),
    int(wins[early].sum()),
    int(games[early].sum()),
  )
  return {
    'late_rate': test['rate'],
    'late_games': test['n'],
    'early_rate': test['past_rate'],
    'early_games': test['past_n'],
    'gap': test['rate'] - test['past_rate'],
    'p': test['p'],
  }


def countable_bowl_wins(played: pd.DataFrame) -> pd.Series:
  """Counts NCAA bowl-countable wins per school (at most one FCS win).

  Args:
    played (pd.DataFrame): Completed team-game rows from :func:`played_games`.

  Returns:
    pd.Series: Countable wins indexed by school.
  """
  if played.empty:
    return pd.Series(dtype=int)
  won = played['margin'] > 0
  total = won.groupby(played['school']).sum()
  if 'game_type' not in played.columns:
    return total.astype(int)
  fcs = (
    (won & (played['game_type'] == 'nonconf_fcs'))
    .groupby(played['school'])
    .sum()
  )
  excess = (fcs - MAX_COUNTABLE_FCS_WINS).clip(lower=0)
  return (total - excess).astype(int)


def _eligibility_records(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  week: WeekCut,
  wins: int,
) -> pd.DataFrame:
  """One row per team-season at the cut: budget fifth and what is left.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    week (WeekCut): Last week counted in every season.
    wins (int): Win threshold.

  Returns:
    pd.DataFrame: ``season``, ``tier`` (1 = poorest fifth), ``eligible``
    (threshold reached), ``short`` (exactly one win short with a
    regular-season game still to play) and ``final_eligible`` (threshold
    reached by the end of the regular season).
  """
  frames = []
  for year, games in sorted(games_by_season.items()):
    spend = season_money(panel, year)
    if spend.empty or games.empty:
      continue
    played = played_games(games)
    cut = week_cut(week, year)
    end = max(regular_season_weeks(games), cut)
    to_cut = played[played['week'] <= cut]
    records = _records(to_cut)
    records['bowl_wins'] = (
      countable_bowl_wins(to_cut).reindex(records.index).fillna(0).astype(int)
    )
    records = records.join(spend.rename('spend'), how='inner')
    if records.empty:
      continue
    pct = records['spend'].rank(pct=True, method='first')
    records['tier'] = np.minimum(np.ceil(pct * TIERS), TIERS).astype(int)
    scheduled = games.dropna(subset=['week'])
    later = scheduled[(scheduled['week'] > cut) & (scheduled['week'] <= end)]
    left = later.groupby('school').size().reindex(records.index).fillna(0)
    final = countable_bowl_wins(played[played['week'] <= end])
    records['eligible'] = records['bowl_wins'] >= wins
    records['short'] = (records['bowl_wins'] == wins - 1) & (left > 0)
    records['final_eligible'] = final.reindex(records.index).fillna(0) >= wins
    records['season'] = int(year)
    frames.append(
      records[['season', 'tier', 'eligible', 'short', 'final_eligible']]
    )
  if not frames:
    return pd.DataFrame()
  return pd.concat(frames)


def tier_eligibility(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  season: int,
  week: WeekCut,
  wins: int = BOWL_WINS,
) -> pd.DataFrame:
  """Share of each budget fifth with ``wins`` wins at the same point.

  Six wins is bowl eligibility, the mid-table prize that a mid-sized
  budget is supposed to buy.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (WeekCut): Last week counted in every season.
    wins (int): Win threshold.

  Returns:
    pd.DataFrame: ``tier`` (1 = poorest fifth), ``completed`` (pooled
    share over completed seasons at the same point), ``completed_final``
    (the same seasons at the end of the regular season), ``current``
    (in-progress share), ``eligible_now``, ``short_now`` (in-progress
    teams one win short with a game left), ``teams_now``, ``teams``
    (team-seasons pooled over completed seasons) and ``p`` (Fisher exact,
    in-progress share against the completed share for that fifth).
  """
  data = _eligibility_records(panel, games_by_season, week, wins)
  if data.empty:
    return pd.DataFrame()
  done = data[data['season'] < season]
  now = data[data['season'] == season]
  out = pd.DataFrame({'tier': list(range(1, TIERS + 1))}).set_index('tier')
  out['completed'] = done.groupby('tier')['eligible'].mean()
  out['completed_final'] = done.groupby('tier')['final_eligible'].mean()
  out['current'] = now.groupby('tier')['eligible'].mean()
  out['eligible_now'] = now.groupby('tier')['eligible'].sum()
  out['short_now'] = now.groupby('tier')['short'].sum()
  out['teams_now'] = now.groupby('tier').size()
  out['teams'] = done.groupby('tier').size()
  past_hits = done.groupby('tier')['eligible'].sum()
  counts = out[['eligible_now', 'teams_now', 'teams']].fillna(0).astype(int)
  out['p'] = [
    _rate_test(
      int(counts.at[tier, 'eligible_now']),
      int(counts.at[tier, 'teams_now']),
      int(past_hits.get(tier, 0)),
      int(counts.at[tier, 'teams']),
    ).get('p', np.nan)
    for tier in out.index
  ]
  return out.reset_index()


def eligibility_race(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  season: int,
  week: WeekCut,
  wins: int = BOWL_WINS,
) -> dict[str, float]:
  """Sums up who is in, who is one win short and how that usually ends.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (WeekCut): Last week counted in every season.
    wins (int): Win threshold.

  Returns:
    dict[str, float]: ``eligible_now``, ``short_now`` and ``teams_now``
    for the in-progress season; ``past_short`` (completed-season teams
    one win short with a game left at the same point) and ``past_rate``
    (the share of them that got there).  Empty without data.
  """
  data = _eligibility_records(panel, games_by_season, week, wins)
  if data.empty:
    return {}
  now = data[data['season'] == season]
  past_short = data[(data['season'] < season) & data['short']]
  if now.empty:
    return {}
  return {
    'eligible_now': float(now['eligible'].sum()),
    'short_now': float(now['short'].sum()),
    'teams_now': float(len(now)),
    'past_short': float(len(past_short)),
    'past_rate': (
      float(past_short['final_eligible'].mean())
      if len(past_short)
      else float('nan')
    ),
  }


def scorecard(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  weekly: pd.DataFrame,
  season: int,
  weeks: Sequence[int],
) -> pd.DataFrame:
  """Replays the season's headline tests at each of ``weeks``.

  Running the same tests at the week of the previous report and at the
  latest week shows which claims held and which moved, with one method
  throughout rather than whatever the report used at the time.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending per season.
    games_by_season (Mapping[int, pd.DataFrame]): Long team-game frames.
    weekly (pd.DataFrame): Output of :func:`week_by_week`.
    season (int): The in-progress season.
    weeks (Sequence[int]): Weeks of the in-progress season to replay.

  Returns:
    pd.DataFrame: One row per week and claim.  ``money_r`` carries the
    correlation to date with the completed seasons' ``low`` and ``high``
    at the same point; ``projected_r`` the projected final; and
    ``conf_rate``, ``upset_rate`` and ``contender_share`` the 2026
    ``value``, the 2023-25 ``baseline``, a Fisher exact ``p`` and ``n``.
  """
  rows: list[dict[str, float | int | str]] = []
  for week in weeks:
    comparison = same_week_comparison(weekly, season, week)
    if comparison.empty:
      continue
    now = comparison[comparison['season'] == season]
    done = comparison[comparison['season'] < season]
    if now.empty or done.empty:
      continue
    rows.append(
      {
        'week': int(week),
        'claim': 'money_r',
        'value': float(now['r_at_week'].iloc[0]),
        'baseline': float(done['r_at_week'].mean()),
        'low': float(done['r_at_week'].min()),
        'high': float(done['r_at_week'].max()),
      }
    )
    rows.append(
      {
        'week': int(week),
        'claim': 'projected_r',
        'value': projected_final_r(comparison, season),
      }
    )
    cuts = matched_weeks(games_by_season, season, week)
    upset_summary, _ = upsets(panel, games_by_season, cuts)
    contender_summary, _ = contenders(panel, games_by_season, season, cuts)
    tests = {
      'conf_rate': conf_rate_test(comparison, season),
      'upset_rate': upset_rate_test(upset_summary, season),
      'contender_share': contender_share_test(contender_summary, season),
    }
    for claim, test in tests.items():
      if test:
        rows.append(
          {
            'week': int(week),
            'claim': claim,
            'value': test['rate'],
            'baseline': test['past_rate'],
            'p': test['p'],
            'n': test['n'],
          }
        )
  return pd.DataFrame(rows, columns=SCORECARD_COLUMNS)
