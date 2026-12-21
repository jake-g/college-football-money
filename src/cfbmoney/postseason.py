"""Postseason, CFP selection, bowl economics and coaching carousel analysis.

Covers the end-of-season questions that emerge once regular-season play
finishes:

* **CFP selection and the budget wall** - how the CFP committee's Top 12
  and Top 25 compare with raw budgets across seasons, and whether budget
  separates ranked from unranked contenders once record and scoring margin
  are held fixed.
* **Championship weekend** - historical richer-team win rate in conference
  title games plus the upcoming season's championship matchups.
* **Bowls versus playoffs** - whether bigger budgets win December/January
  bowl games or only playoff rounds, contrasted with regular-season rates.
* **Bowl eligibility surplus and extremes** - NCAA countable wins (capping
  FCS wins at one), the surplus against available postseason slots, the
  richest teams staying home and the cheapest teams going bowling.
* **Rivalry-week ranked upsets** - upsets of CFP-ranked opponents in the
  closing regular-season week, separated from 2x budget mismatches.
* **Coaching carousel** - whether fired or resigned coaches missed their
  preseason forecast and budget expectations, plus Power Four buyout totals.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from scipy import stats

from . import config
from . import trends

logger = logging.getLogger(__name__)

MONEY = 'football_expenses'
MARGIN = 'point_margin_per_game'

#: Teams in the expanded College Football Playoff field.
CFP_FIELD_SIZE = 12

#: First-round seed pairs feeding each top-4 CFP Quarterfinal bye seed.
CFP_QUARTERFINAL_FEEDERS: dict[int, frozenset[int]] = {
  1: frozenset({8, 9}),
  2: frozenset({7, 10}),
  3: frozenset({6, 11}),
  4: frozenset({5, 12}),
}

#: US Eastern timezone used for college football game calendar dates.
_EASTERN_TZ = ZoneInfo('America/New_York')


def _eastern_date(raw_date: object) -> str:
  """Converts an ESPN ISO-8601 UTC timestamp to a US Eastern ``YYYY-MM-DD``."""
  text = str(raw_date or '').strip()
  if not text:
    return ''
  if 'T' not in text:
    return text[:10]
  try:
    dt = datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))
    return dt.astimezone(_EASTERN_TZ).strftime('%Y-%m-%d')
  except ValueError:
    return text[:10]


#: Number of CFP teams receiving a first-round bye.
CFP_BYE_SEEDS = 4

#: Highest seed hosting a first-round campus CFP game.
CFP_HOST_MAX_SEED = 8

#: Margin threshold (points) for a one-score championship game.
ONE_SCORE_MARGIN = 8

#: Default rows in the scheduled bowl-mismatch watchlist.
BOWL_MISMATCH_TOP_N = 6

#: Ordered College Football Playoff rounds.
CFP_ROUND_ORDER = (
  'First Round',
  'Quarterfinal',
  'Semifinal',
  'National Championship',
)

#: Substrings mapping bowl names to CFP round labels for legacy frames.
_CFP_ROUND_KEYWORDS = (
  ('First Round', 'First Round'),
  ('Quarterfinal', 'Quarterfinal'),
  ('Semifinal', 'Semifinal'),
  ('National Championship', 'National Championship'),
)

#: Placeholder name for undetermined postseason opponents.
_TBD_TEAM = 'TBD'

#: Maximum losses for a team to be tested in the CFP budget-wall analysis.
WALL_MAX_LOSSES = 3

#: Maximum losses for a team to be highlighted as an unranked contender.
UNRANKED_MAX_LOSSES = 2

#: Minimum losses for a team to be highlighted as a ranked multi-loss program.
RANKED_MIN_LOSSES = 4

#: Minimum wins plotted on the CFP budget-wall scatter.
WALL_PLOT_MIN_WINS = 8

#: Quantile defining the richest fifth of FBS budgets.
TOP_FIFTH_QUANTILE = 0.8

#: Minimum budget multiple (richer / poorer) for a postseason mismatch.
MISMATCH_RATIO = 2.0

#: Minimum games before running a binomial or Fisher rate test.
MIN_TEST_GAMES = 5

#: Minimum teams per group for Mann-Whitney comparisons.
MIN_GROUP_SIZE = 3

#: Minimum observations to fit the 4-parameter CFP selection OLS.
MIN_WALL_OLS = 12

#: OLS parameter count: intercept + losses + margin + log10(budget).
_WALL_OLS_PARAMS = 4

#: Coaching departure types counted as performance dismissals/resignations.
DISMISSAL_TYPES = frozenset({'fired', 'resigned'})

#: Coaching departure type for coaches hired away to a bigger job.
POACHED_TYPE = 'poached'

#: Minimum Power Four conference set plus Notre Dame for P4 wall checks.
_POWER_PLUS = config.POWER_CONFERENCES | frozenset({'FBS Independents'})


def cfp_budget_profile(
  panel: pd.DataFrame,
  rankings_by_season: Mapping[int, pd.DataFrame],
) -> pd.DataFrame:
  """Summarises the budget profile of each season's CFP Top 12 and Top 25.

  Args:
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    rankings_by_season (Mapping[int, pd.DataFrame]): CFP rankings per season
      (typically the penultimate poll right after the regular season).

  Returns:
    pd.DataFrame: One row per season with Top 12 and Top 25 median budgets,
    counts from the richest fifth, cheapest Top-12 program, and count of
    Group of Six teams ranked in the Top 25.
  """
  rows = []
  for year, ranks in sorted(rankings_by_season.items()):
    if ranks is None or ranks.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    q80 = float(spend.quantile(TOP_FIFTH_QUANTILE))
    ordered = ranks.sort_values('cfp_rank').copy()
    ordered['spend'] = ordered['school'].map(spend)
    matched = ordered.dropna(subset=['spend'])
    top12 = matched[matched['cfp_rank'] <= CFP_FIELD_SIZE]
    if top12.empty:
      continue
    p4_schools = set(
      panel[
        (panel['season'] == year)
        & (
          panel['conference'].isin(config.POWER_CONFERENCES)
          | (panel['school'] == 'Notre Dame')
        )
      ]['school']
    )
    g6_ranked = int((~ordered['school'].isin(p4_schools)).sum())
    cheapest = top12.loc[top12['spend'].idxmin()]
    poll_week = (
      int(ordered['week'].dropna().iloc[0])
      if 'week' in ordered.columns and ordered['week'].notna().any()
      else np.nan
    )
    rows.append(
      {
        'season': int(year),
        'poll_week': poll_week,
        'top12_n': int(len(top12)),
        'top12_top_fifth': int((top12['spend'] >= q80).sum()),
        'top12_median': float(top12['spend'].median()),
        'cheapest_top12': str(cheapest['school']),
        'cheapest_top12_budget': float(cheapest['spend']),
        'top25_n': int(len(matched)),
        'top25_top_fifth': int((matched['spend'] >= q80).sum()),
        'top25_median': float(matched['spend'].median()),
        'g6_in_top25': g6_ranked,
      }
    )
  return pd.DataFrame(rows)


def _selection_ols(frame: pd.DataFrame) -> dict[str, float]:
  """Regresses binary Top-25 selection on losses, margin and log budget."""
  usable = frame.dropna(subset=['losses', 'margin', MONEY])
  usable = usable[usable[MONEY] > 0]
  if len(usable) < MIN_WALL_OLS or usable['in_top25'].nunique() < 2:
    return {}
  design = np.column_stack(
    [
      np.ones(len(usable)),
      usable['losses'].to_numpy(dtype=float),
      usable['margin'].to_numpy(dtype=float),
      np.log10(usable[MONEY].to_numpy(dtype=float)),
    ]
  )
  y = usable['in_top25'].astype(float).to_numpy()
  beta, *_ = np.linalg.lstsq(design, y, rcond=None)
  resid = y - design @ beta
  dof = len(usable) - _WALL_OLS_PARAMS
  if dof <= 0:
    return {}
  s2 = float((resid @ resid) / dof)
  try:
    cov = s2 * np.linalg.inv(design.T @ design)
  except np.linalg.LinAlgError:
    return {}
  se = float(np.sqrt(max(cov[3, 3], 0.0)))
  if se <= 0:
    return {}
  t_stat = float(beta[3] / se)
  p_val = float(2.0 * (1.0 - stats.t.cdf(abs(t_stat), dof)))
  return {
    'coef': float(beta[3]),
    't': t_stat,
    'p': p_val,
    'n': float(len(usable)),
  }


def _completed_postseason(frame: pd.DataFrame) -> pd.DataFrame:
  """Filters a postseason frame to completed games when a status flag exists."""
  if frame.empty or 'completed' not in frame.columns:
    return frame
  return frame[frame['completed'].fillna(False).astype(bool)]


def _cfp_round_name(bowl_name: object, existing: object = None) -> str:
  """Resolves a CFP round label from an explicit column or bowl headline."""
  if isinstance(existing, str) and existing.strip():
    return existing.strip()
  text = str(bowl_name or '')
  for keyword, label in _CFP_ROUND_KEYWORDS:
    if keyword in text:
      return label
  return 'CFP'


def _season_record_map(
  merged: pd.DataFrame,
) -> dict[str, str]:
  """Builds a school -> ``W-L`` display mapping from a season analysis frame."""
  out: dict[str, str] = {}
  if merged.empty or not {'school', 'wins', 'losses'} <= set(merged.columns):
    return out
  for row in merged.itertuples():
    if not pd.isna(row.wins) and not pd.isna(row.losses):
      out[str(row.school)] = f'{int(row.wins)}-{int(row.losses)}'
  return out


def cfp_budget_wall(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  rankings_by_season: Mapping[int, pd.DataFrame],
  season: int,
  bracket_teams: set[str] | None = None,
) -> tuple[dict[str, float], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
  """Tests whether the CFP committee favors bigger budgets given record.

  Compares contenders (at most :data:`WALL_MAX_LOSSES` losses) who made
  the CFP Top 25 against those left unranked, both across all of FBS and
  within Power Four plus Notre Dame.  Each season's game log is cut at
  ``poll_week - 1`` so penultimate polls use regular-season records and
  Selection Sunday polls include conference championship games.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending and conferences.
    games_by_season (Mapping[int, pd.DataFrame]): Team-game frames.
    rankings_by_season (Mapping[int, pd.DataFrame]): CFP polls per season.
    season (int): Current season for the detail tables and scatter frame.
    bracket_teams (set[str] | None): Optional actual CFP bracket schools for
      ``season`` so auto-bids and displaced teams are tagged on the scatter.

  Returns:
    tuple[dict[str, float], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    Test statistics dict, current-season unranked ``<=2``-loss teams,
    current-season ranked ``4+``-loss teams, and the current-season
    plotting frame of teams with at least :data:`WALL_PLOT_MIN_WINS` wins.
  """
  frames = []
  current_includes_ccg = False
  for year, ranks in sorted(rankings_by_season.items()):
    games = games_by_season.get(year)
    if ranks is None or ranks.empty or games is None or games.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    played = trends.played_games(games)
    end = trends.regular_season_weeks(games)
    poll_week = (
      int(ranks['week'].dropna().iloc[0])
      if 'week' in ranks.columns and ranks['week'].notna().any()
      else 0
    )
    cut = poll_week - 1 if poll_week > 1 else end
    if end and cut > end + 1:
      cut = end + 1
    if int(year) == season and end and cut > end:
      current_includes_ccg = True
    reg = played[played['week'] <= cut] if cut else played
    won = reg['margin'] > 0
    rec = pd.DataFrame(
      {
        'wins': won.groupby(reg['school']).sum(),
        'games': reg.groupby('school').size(),
        'margin': reg.groupby('school')['margin'].mean(),
      }
    )
    rec['losses'] = rec['games'] - rec['wins']
    conf = (
      panel[panel['season'] == year]
      .drop_duplicates('school')
      .set_index('school')['conference']
    )
    rec[MONEY] = spend
    rec['conference'] = conf
    rec = rec.dropna(subset=[MONEY])
    rank_map = ranks.drop_duplicates('school').set_index('school')['cfp_rank']
    rec['cfp_rank'] = rec.index.map(rank_map)
    rec['in_top12'] = rec['cfp_rank'] <= CFP_FIELD_SIZE
    rec['in_top25'] = rec['cfp_rank'].notna()
    rec['is_p4_plus'] = rec['conference'].isin(config.POWER_CONFERENCES) | (
      rec.index == 'Notre Dame'
    )
    rec['season'] = int(year)
    frames.append(rec.reset_index())

  empty = pd.DataFrame()
  if not frames:
    return {}, empty, empty, empty

  all_teams = pd.concat(frames, ignore_index=True)
  pool = all_teams[all_teams['losses'] <= WALL_MAX_LOSSES]
  ranked = pool[pool['in_top25']]
  unranked = pool[~pool['in_top25']]

  summary: dict[str, float] = {}
  if len(ranked) >= MIN_GROUP_SIZE and len(unranked) >= MIN_GROUP_SIZE:
    _, p_mw = stats.mannwhitneyu(ranked[MONEY], unranked[MONEY])
    ols_all = _selection_ols(pool)
    ols_p4 = _selection_ols(pool[pool['is_p4_plus']])
    summary = {
      'ranked_n': float(len(ranked)),
      'unranked_n': float(len(unranked)),
      'ranked_median': float(ranked[MONEY].median()),
      'unranked_median': float(unranked[MONEY].median()),
      'mw_p': float(p_mw),
      'ols_all_t': ols_all.get('t', float('nan')),
      'ols_all_p': ols_all.get('p', float('nan')),
      'ols_p4_t': ols_p4.get('t', float('nan')),
      'ols_p4_p': ols_p4.get('p', float('nan')),
      'ols_p4_n': ols_p4.get('n', float('nan')),
      'includes_ccg': float(current_includes_ccg),
    }

  current = all_teams[all_teams['season'] == season].copy()
  if current.empty:
    return summary, empty, empty, empty

  if bracket_teams:
    current['in_bracket'] = current['school'].isin(bracket_teams)
    current['is_autobid'] = current['in_bracket'] & (~current['in_top12'])
    current['is_displaced'] = current['in_top12'] & (~current['in_bracket'])
  else:
    current['in_bracket'] = current['in_top12']
    current['is_autobid'] = False
    current['is_displaced'] = False

  unranked_contenders = (
    current[(current['losses'] <= UNRANKED_MAX_LOSSES) & (~current['in_top25'])]
    .sort_values(['losses', 'margin'], ascending=[True, False])
    .reset_index(drop=True)
  )
  ranked_four_loss = (
    current[(current['losses'] >= RANKED_MIN_LOSSES) & current['in_top25']]
    .sort_values('cfp_rank')
    .reset_index(drop=True)
  )
  plot_frame = (
    current[current['wins'] >= WALL_PLOT_MIN_WINS]
    .sort_values(['wins', MONEY], ascending=[False, False])
    .reset_index(drop=True)
  )
  return summary, unranked_contenders, ranked_four_loss, plot_frame


def championship_weekend(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  rankings_by_season: Mapping[int, pd.DataFrame],
  season: int,
) -> tuple[pd.DataFrame, dict[str, float]]:
  """Builds the conference championship matchups, results and richer win rate.

  Championship games sit in ``regular_season_weeks + 1`` of each season.
  Pass the poll entering championship week in ``rankings_by_season`` so
  finalists carry their pre-game CFP ranks.

  Args:
    panel (pd.DataFrame): Multi-season analysis table.
    games_by_season (Mapping[int, pd.DataFrame]): Team-game frames.
    rankings_by_season (Mapping[int, pd.DataFrame]): CFP rankings per season
      (entering championship week for ``season``).
    season (int): Current season.

  Returns:
    tuple[pd.DataFrame, dict[str, float]]: Current-season title-game
    matchups/results (one row per game) and historical + current-season
    richer-side summary stats.
  """
  past_wins = 0
  past_games = 0
  past_seasons: list[int] = []
  matchup_rows = []
  rank_map: dict[str, int] = {}
  cur_ranks = rankings_by_season.get(season)
  if cur_ranks is not None and not cur_ranks.empty:
    rank_map = dict(
      zip(cur_ranks['school'], cur_ranks['cfp_rank'].astype(int), strict=True)
    )

  for year, games in sorted(games_by_season.items()):
    if games.empty:
      continue
    spend = trends.season_money(panel, year)
    end = trends.regular_season_weeks(games)
    if not end or spend.empty:
      continue
    ccg_week = end + 1
    ccg = games[games['week'] == ccg_week].copy()
    if ccg.empty:
      continue
    if year < season:
      played = trends.played_games(ccg)
      own = played['school'].map(spend)
      opp = played['opponent'].map(spend)
      rich = played[
        own.notna() & opp.notna() & (own > opp) & (played['margin'] != 0)
      ]
      if not rich.empty:
        past_seasons.append(int(year))
      past_wins += int((rich['margin'] > 0).sum())
      past_games += int(len(rich))
    elif year == season:
      reg = trends.played_games(games)
      reg = reg[reg['week'] <= end]
      won = reg['margin'] > 0
      rec = pd.DataFrame(
        {
          'wins': won.groupby(reg['school']).sum(),
          'games': reg.groupby('school').size(),
        }
      )
      rec['losses'] = rec['games'] - rec['wins']
      seen: set[tuple[str, str]] = set()
      for row in ccg.itertuples():
        pair = tuple(sorted((str(row.school), str(row.opponent))))
        if pair in seen:
          continue
        seen.add(pair)
        a, b = str(row.school), str(row.opponent)
        sa, sb = spend.get(a, np.nan), spend.get(b, np.nan)
        pa = getattr(row, 'points_for', np.nan)
        pb = getattr(row, 'points_against', np.nan)
        # Put the richer team first for easy scanning, keeping scores aligned.
        if not pd.isna(sa) and not pd.isna(sb) and sb > sa:
          a, b, sa, sb, pa, pb = b, a, sb, sa, pb, pa
        ra = (
          f'{int(rec.at[a, "wins"])}-{int(rec.at[a, "losses"])}'
          if a in rec.index
          else '-'
        )
        rb = (
          f'{int(rec.at[b, "wins"])}-{int(rec.at[b, "losses"])}'
          if b in rec.index
          else '-'
        )
        ratio = (
          float(max(sa, sb) / min(sa, sb))
          if not pd.isna(sa) and not pd.isna(sb) and min(sa, sb) > 0
          else np.nan
        )
        done = bool(row.completed) and not pd.isna(pa) and not pd.isna(pb)
        if done and pa != pb:
          winner, loser = (a, b) if pa > pb else (b, a)
          score = f'{int(max(pa, pb))}-{int(min(pa, pb))}'
          margin = float(abs(pa - pb))
          richer_won: object = (
            bool(pa > pb)
            if not pd.isna(sa) and not pd.isna(sb) and sa != sb
            else np.nan
          )
          one_score = bool(margin <= ONE_SCORE_MARGIN)
        else:
          winner, loser, score = '', '', ''
          margin = np.nan
          richer_won = np.nan
          one_score = False
        matchup_rows.append(
          {
            'conference': str(row.conference),
            'is_power': str(row.conference) in config.POWER_CONFERENCES,
            'richer_team': a,
            'richer_rank': rank_map.get(a, np.nan),
            'richer_record': ra,
            'richer_spend': sa,
            'poorer_team': b,
            'poorer_rank': rank_map.get(b, np.nan),
            'poorer_record': rb,
            'poorer_spend': sb,
            'budget_ratio': ratio,
            'completed': done,
            'winner': winner,
            'loser': loser,
            'score': score,
            'margin': margin,
            'richer_won': richer_won,
            'one_score': one_score,
          }
        )

  history: dict[str, float] = {}
  if past_games >= MIN_TEST_GAMES:
    history = {
      'past_wins': float(past_wins),
      'past_games': float(past_games),
      'past_rate': float(past_wins / past_games),
      'past_p': float(stats.binomtest(past_wins, past_games, 0.5).pvalue),
      'past_first': float(min(past_seasons)),
      'past_last': float(max(past_seasons)),
    }
  matchups = pd.DataFrame(matchup_rows)
  if not matchups.empty:
    matchups = matchups.sort_values(
      ['is_power', 'budget_ratio'], ascending=[False, False]
    ).reset_index(drop=True)
    decided = matchups[matchups['completed'] & matchups['richer_won'].notna()]
    if not decided.empty:
      cur_w = int(decided['richer_won'].astype(bool).sum())
      cur_g = int(len(decided))
      p4_dec = decided[decided['is_power']]
      history.update(
        {
          'current_wins': float(cur_w),
          'current_games': float(cur_g),
          'current_rate': float(cur_w / cur_g),
          'current_p4_wins': float(p4_dec['richer_won'].astype(bool).sum()),
          'current_p4_games': float(len(p4_dec)),
          'current_one_score': float(decided['one_score'].sum()),
        }
      )
      if past_games > 0:
        tot_w = past_wins + cur_w
        tot_g = past_games + cur_g
        history.update(
          {
            'pooled_wins': float(tot_w),
            'pooled_games': float(tot_g),
            'pooled_rate': float(tot_w / tot_g),
            'pooled_p': float(stats.binomtest(tot_w, tot_g, 0.5).pvalue),
          }
        )
  return matchups, history


def cfp_round_breakdown(
  panel: pd.DataFrame,
  postseason_by_season: Mapping[int, pd.DataFrame],
) -> pd.DataFrame:
  """Summarises the richer team's CFP win rate by playoff round.

  Args:
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    postseason_by_season (Mapping[int, pd.DataFrame]): Postseason game frames.

  Returns:
    pd.DataFrame: One row per CFP round in bracket order with ``round``,
    ``games``, ``richer_wins``, ``richer_rate``, ``median_ratio`` and
    ``mean_margin``.
  """
  rows = []
  for year, frame in sorted(postseason_by_season.items()):
    if frame is None or frame.empty:
      continue
    done = _completed_postseason(frame)
    done = done[done['is_cfp'].astype(bool)]
    if done.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    for row in done.itertuples():
      sw = spend.get(row.winner, np.nan)
      sl = spend.get(row.loser, np.nan)
      if pd.isna(sw) or pd.isna(sl) or sw == sl:
        continue
      rows.append(
        {
          'round': _cfp_round_name(
            getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
          ),
          'richer_won': bool(sw > sl),
          'ratio': float(max(sw, sl) / min(sw, sl)),
          'margin': float(row.margin),
        }
      )
  if not rows:
    return pd.DataFrame()
  df = pd.DataFrame(rows)
  order = [r for r in CFP_ROUND_ORDER if r in set(df['round'])]
  extra = [r for r in df['round'].unique() if r not in order]
  out = []
  for label in order + extra:
    sub = df[df['round'] == label]
    out.append(
      {
        'round': label,
        'games': int(len(sub)),
        'richer_wins': int(sub['richer_won'].sum()),
        'richer_rate': float(sub['richer_won'].mean()),
        'median_ratio': float(sub['ratio'].median()),
        'mean_margin': float(sub['margin'].mean()),
      }
    )
  return pd.DataFrame(out)


def postseason_money_edge(
  panel: pd.DataFrame,
  postseason_by_season: Mapping[int, pd.DataFrame],
  schedule_split: pd.DataFrame | None = None,
  ccg_history: dict[str, float] | None = None,
  season: int | None = None,
  reg_mismatch_summary: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, dict[str, float], pd.DataFrame]:
  """Measures whether the bigger budget wins bowl games and CFP rounds.

  Args:
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    postseason_by_season (Mapping[int, pd.DataFrame]): FBS-vs-FBS postseason
      frames from :func:`cfbmoney.build.build_postseason_frame` (scheduled
      rows are ignored automatically).
    schedule_split (pd.DataFrame | None): Output of
      :func:`cfbmoney.insights.schedule_split` for regular-season context.
    ccg_history (dict[str, float] | None): Historical conference title rate
      from :func:`championship_weekend`.
    season (int | None): In-progress season to exclude from completed-season
      context averages.
    reg_mismatch_summary (pd.DataFrame | None): Per-season regular-season
      2x-mismatch summary from :func:`cfbmoney.trends.upsets`, enabling a
      direct Fisher test against 2x+ non-playoff bowl mismatches.

  Returns:
    tuple[pd.DataFrame, dict[str, float], pd.DataFrame]: Per-season bowl and
    CFP table, pooled test summary dict, and a game-context frame for
    plotting.
  """
  game_rows = []
  for year, frame in sorted(postseason_by_season.items()):
    if frame is None or frame.empty:
      continue
    done_frame = _completed_postseason(frame)
    if done_frame.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    for row in done_frame.itertuples():
      sw = spend.get(row.winner, np.nan)
      sl = spend.get(row.loser, np.nan)
      if pd.isna(sw) or pd.isna(sl) or sw == sl:
        continue
      richer_won = bool(sw > sl)
      ratio = float(max(sw, sl) / min(sw, sl))
      cfp_round = (
        _cfp_round_name(
          getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
        )
        if bool(row.is_cfp)
        else ''
      )
      game_rows.append(
        {
          'season': int(year),
          'is_cfp': bool(row.is_cfp),
          'cfp_round': cfp_round,
          'richer_won': richer_won,
          'ratio': ratio,
          'richer_margin': float(row.margin if richer_won else -row.margin),
        }
      )

  empty = pd.DataFrame()
  if not game_rows:
    return empty, {}, empty

  games = pd.DataFrame(game_rows)
  by_season_rows = []
  for year, group in games.groupby('season'):
    bowls = group[~group['is_cfp']]
    cfp = group[group['is_cfp']]
    by_season_rows.append(
      {
        'season': int(year),
        'bowl_games': int(len(bowls)),
        'bowl_richer_wins': int(bowls['richer_won'].sum()),
        'bowl_richer_rate': float(bowls['richer_won'].mean())
        if len(bowls)
        else np.nan,
        'cfp_games': int(len(cfp)),
        'cfp_richer_wins': int(cfp['richer_won'].sum()),
        'cfp_richer_rate': float(cfp['richer_won'].mean())
        if len(cfp)
        else np.nan,
      }
    )
  by_season = pd.DataFrame(by_season_rows)

  bowls_all = games[~games['is_cfp']]
  bowls_mis = bowls_all[bowls_all['ratio'] >= MISMATCH_RATIO]
  cfp_all = games[games['is_cfp']]
  cfp_mis = cfp_all[cfp_all['ratio'] >= MISMATCH_RATIO]
  cfp_r1 = cfp_all[cfp_all['cfp_round'] == 'First Round']
  summary: dict[str, float] = {
    'first_season': float(games['season'].min()),
    'last_season': float(games['season'].max()),
    'bowl_games': float(len(bowls_all)),
    'bowl_wins': float(bowls_all['richer_won'].sum()),
    'bowl_rate': float(bowls_all['richer_won'].mean())
    if len(bowls_all)
    else float('nan'),
    'bowl_p': float(
      stats.binomtest(
        int(bowls_all['richer_won'].sum()), len(bowls_all), 0.5
      ).pvalue
    )
    if len(bowls_all) >= MIN_TEST_GAMES
    else float('nan'),
    'bowl_mismatch_games': float(len(bowls_mis)),
    'bowl_mismatch_wins': float(bowls_mis['richer_won'].sum()),
    'bowl_mismatch_rate': float(bowls_mis['richer_won'].mean())
    if len(bowls_mis)
    else float('nan'),
    'bowl_mismatch_p': float(
      stats.binomtest(
        int(bowls_mis['richer_won'].sum()), len(bowls_mis), 0.5
      ).pvalue
    )
    if len(bowls_mis) >= MIN_TEST_GAMES
    else float('nan'),
    'cfp_games': float(len(cfp_all)),
    'cfp_wins': float(cfp_all['richer_won'].sum()),
    'cfp_rate': float(cfp_all['richer_won'].mean())
    if len(cfp_all)
    else float('nan'),
    'cfp_p': float(
      stats.binomtest(
        int(cfp_all['richer_won'].sum()), len(cfp_all), 0.5
      ).pvalue
    )
    if len(cfp_all) >= MIN_TEST_GAMES
    else float('nan'),
    'cfp_mismatch_games': float(len(cfp_mis)),
    'cfp_mismatch_wins': float(cfp_mis['richer_won'].sum()),
    'cfp_first_round_games': float(len(cfp_r1)),
    'cfp_first_round_wins': float(cfp_r1['richer_won'].sum()),
    'cfp_first_round_rate': float(cfp_r1['richer_won'].mean())
    if len(cfp_r1)
    else float('nan'),
  }

  reg_mis_w = 0
  reg_mis_g = 0
  if reg_mismatch_summary is not None and not reg_mismatch_summary.empty:
    done_mis = (
      reg_mismatch_summary[reg_mismatch_summary['season'] < season]
      if season is not None
      else reg_mismatch_summary
    )
    if not done_mis.empty:
      reg_mis_g = int(done_mis['mismatches'].sum())
      reg_mis_w = int(reg_mis_g - done_mis['upsets'].sum())
      if reg_mis_g:
        summary['reg_mismatch_games'] = float(reg_mis_g)
        summary['reg_mismatch_wins'] = float(reg_mis_w)
        summary['reg_mismatch_rate'] = float(reg_mis_w / reg_mis_g)
      if reg_mis_g and len(bowls_mis) >= MIN_TEST_GAMES:
        bm_w = int(bowls_mis['richer_won'].sum())
        bm_g = int(len(bowls_mis))
        _, p_mis = stats.fisher_exact(
          [[bm_w, bm_g - bm_w], [reg_mis_w, reg_mis_g - reg_mis_w]]
        )
        summary['bowl_vs_reg_mismatch_p'] = float(p_mis)

  context_rows = []
  if schedule_split is not None and not schedule_split.empty:
    done = (
      schedule_split[schedule_split['season'] < season]
      if season is not None
      else schedule_split
    )
    if not done.empty:
      nc_g = int(done['nonconf_fbs_games'].sum())
      nc_w = int(
        (done['nonconf_fbs_richer_win'] * done['nonconf_fbs_games'])
        .round()
        .sum()
      )
      c_g = int(done['conference_games'].sum())
      c_w = int(
        (done['conference_richer_win'] * done['conference_games']).round().sum()
      )
      if reg_mis_g and len(cfp_r1) >= MIN_TEST_GAMES:
        context_rows.append(
          {
            'context': 'CFP First Round',
            'rate': float(cfp_r1['richer_won'].mean()),
            'games': int(len(cfp_r1)),
          }
        )
      if reg_mis_g:
        context_rows.append(
          {
            'context': 'Reg season (2x+ gap)',
            'rate': reg_mis_w / reg_mis_g,
            'games': reg_mis_g,
          }
        )
      context_rows.append(
        {
          'context': 'Non-conf FBS',
          'rate': nc_w / nc_g if nc_g else np.nan,
          'games': nc_g,
        }
      )
      if ccg_history and ccg_history.get('past_games'):
        context_rows.append(
          {
            'context': 'Conf title games',
            'rate': ccg_history['past_rate'],
            'games': int(ccg_history['past_games']),
          }
        )
      if len(cfp_all):
        context_rows.append(
          {
            'context': 'CFP Playoff',
            'rate': float(cfp_all['richer_won'].mean()),
            'games': int(len(cfp_all)),
          }
        )
      context_rows.append(
        {
          'context': 'Conference play',
          'rate': c_w / c_g if c_g else np.nan,
          'games': c_g,
        }
      )
      if len(bowls_all):
        context_rows.append(
          {
            'context': 'Non-playoff bowls',
            'rate': float(bowls_all['richer_won'].mean()),
            'games': int(len(bowls_all)),
          }
        )
      if reg_mis_g and len(bowls_mis) >= MIN_TEST_GAMES:
        context_rows.append(
          {
            'context': 'Bowls (2x+ gap)',
            'rate': float(bowls_mis['richer_won'].mean()),
            'games': int(len(bowls_mis)),
          }
        )
      if c_g and len(bowls_all):
        _, p_vs_conf = stats.fisher_exact(
          [
            [
              int(bowls_all['richer_won'].sum()),
              int(len(bowls_all) - bowls_all['richer_won'].sum()),
            ],
            [c_w, c_g - c_w],
          ]
        )
        summary['bowl_vs_conf_p'] = float(p_vs_conf)
        summary['conf_rate'] = float(c_w / c_g)
  context = pd.DataFrame(context_rows)
  return by_season, summary, context


def _bracket_participants(post_frame: pd.DataFrame) -> dict[str, float]:
  """Extracts CFP bracket schools and their official seeds from a postseason frame."""
  seeds: dict[str, float] = {}
  if post_frame.empty or 'is_cfp' not in post_frame.columns:
    return seeds
  cfp = post_frame[post_frame['is_cfp'].astype(bool)]
  for row in cfp.itertuples():
    for col_t, col_s in (('team_a', 'seed_a'), ('team_b', 'seed_b')):
      team = getattr(row, col_t, None)
      if not isinstance(team, str) or not team.strip() or team == _TBD_TEAM:
        continue
      seed = getattr(row, col_s, np.nan)
      if team not in seeds or (pd.isna(seeds[team]) and not pd.isna(seed)):
        seeds[team] = float(seed) if not pd.isna(seed) else np.nan
    for col_t in ('winner', 'loser'):
      team = getattr(row, col_t, None)
      if (
        isinstance(team, str)
        and team.strip()
        and team != _TBD_TEAM
        and team not in seeds
      ):
        seeds[team] = np.nan
  return seeds


def cfp_bracket_analysis(
  panel: pd.DataFrame,
  merged: pd.DataFrame,
  rankings_by_season: Mapping[int, pd.DataFrame],
  postseason_by_season: Mapping[int, pd.DataFrame],
  season: int,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object]]:
  """Analyses the actual CFP bracket versus the committee's Top 12 rankings.

  Compares historical and current CFP bracket budgets against Final CFP Top 12
  polls (capturing conference-champion auto-bid swaps), builds the seeded
  12-team field for ``season``, and tabulates First-Round campus matchups.

  Args:
    panel (pd.DataFrame): Multi-season analysis table with spending.
    merged (pd.DataFrame): Current-season analysis table.
    rankings_by_season (Mapping[int, pd.DataFrame]): Latest/final CFP poll per
      season.
    postseason_by_season (Mapping[int, pd.DataFrame]): Postseason frames per
      season (may include scheduled games for ``season``).
    season (int): Current season.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, object]]:
    Per-season bracket history, current-season seeded bracket field,
    current-season First-Round campus matchups, and summary tier statistics.
  """
  empty = pd.DataFrame()
  hist_rows = []
  for year, post_frame in sorted(postseason_by_season.items()):
    if post_frame is None or post_frame.empty:
      continue
    participants = _bracket_participants(post_frame)
    if not participants:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    q80 = float(spend.quantile(TOP_FIFTH_QUANTILE))
    bs = spend.reindex(list(participants)).dropna()
    if bs.empty:
      continue
    p4_schools = set(
      panel[
        (panel['season'] == year)
        & (
          panel['conference'].isin(config.POWER_CONFERENCES)
          | (panel['school'] == 'Notre Dame')
        )
      ]['school']
    )
    ranks = rankings_by_season.get(year)
    poll_top12: list[str] = []
    poll_median = np.nan
    poll_top5 = np.nan
    if ranks is not None and not ranks.empty:
      t12 = ranks[ranks['cfp_rank'] <= CFP_FIELD_SIZE]
      poll_top12 = list(t12['school'])
      p12s = spend.reindex(poll_top12).dropna()
      if not p12s.empty:
        poll_median = float(p12s.median())
        poll_top5 = float((p12s >= q80).sum())
    autobid_in: list[str] = []
    autobid_out: list[str] = []
    if len(participants) >= CFP_FIELD_SIZE and poll_top12:
      autobid_in = sorted(set(participants) - set(poll_top12))
      autobid_out = sorted(set(poll_top12) - set(participants))
    cheapest = str(bs.idxmin())
    hist_rows.append(
      {
        'season': int(year),
        'bracket_n': int(len(participants)),
        'poll_top12_median': poll_median,
        'poll_top12_top_fifth': poll_top5,
        'bracket_top_fifth': int((bs >= q80).sum()),
        'bracket_median': float(bs.median()),
        'cheapest_bracket': cheapest,
        'cheapest_bracket_budget': float(bs.min()),
        'g6_in_bracket': int(
          sum(1 for t in participants if t not in p4_schools)
        ),
        'autobid_in': ', '.join(autobid_in),
        'autobid_out': ', '.join(autobid_out),
      }
    )

  bracket_history = pd.DataFrame(hist_rows)
  cur_post = postseason_by_season.get(season)
  if cur_post is None or cur_post.empty or merged.empty:
    return bracket_history, empty, empty, {}

  cur_participants = _bracket_participants(cur_post)
  if not cur_participants:
    return bracket_history, empty, empty, {}

  spend_now = trends.season_money(panel, season)
  q80_now = (
    float(spend_now.quantile(TOP_FIFTH_QUANTILE))
    if not spend_now.empty
    else np.nan
  )
  cur_ranks = rankings_by_season.get(season)
  rank_map: dict[str, int] = {}
  if cur_ranks is not None and not cur_ranks.empty:
    rank_map = dict(
      zip(cur_ranks['school'], cur_ranks['cfp_rank'].astype(int), strict=True)
    )
  top12_set = {s for s, r in rank_map.items() if r <= CFP_FIELD_SIZE}

  priced = merged.set_index('school')
  budget_ranks = merged.set_index('school')[MONEY].rank(
    ascending=False, method='min'
  )
  records = _season_record_map(merged)

  # Identify bye teams from Quarterfinal pairings when seeds are missing.
  cfp_games = cur_post[cur_post['is_cfp'].astype(bool)].copy()
  field_rows = []
  for school, raw_seed in cur_participants.items():
    seed = (
      int(raw_seed)
      if not pd.isna(raw_seed)
      else rank_map.get(school, CFP_FIELD_SIZE)
    )
    if seed <= CFP_BYE_SEEDS:
      role = 'First-round bye'
    elif seed <= CFP_HOST_MAX_SEED:
      role = 'First-round host'
    else:
      role = 'First-round visitor'
    conf = (
      str(priced.at[school, 'conference']) if school in priced.index else ''
    )
    exp = (
      float(priced.at[school, MONEY])
      if school in priced.index and not pd.isna(priced.at[school, MONEY])
      else np.nan
    )
    b_rank = (
      float(budget_ranks.at[school]) if school in budget_ranks.index else np.nan
    )
    margin = (
      float(priced.at[school, MARGIN])
      if school in priced.index and not pd.isna(priced.at[school, MARGIN])
      else np.nan
    )
    cfp_rk = rank_map.get(school, np.nan)
    field_rows.append(
      {
        'seed': seed,
        'school': school,
        'conference': conf,
        'record': records.get(school, '-'),
        MONEY: exp,
        'budget_rank': b_rank,
        MARGIN: margin,
        'role': role,
        'cfp_rank': cfp_rk,
        'is_autobid': bool(top12_set and school not in top12_set),
      }
    )
  bracket_field = (
    pd.DataFrame(field_rows)
    .sort_values(['seed', MONEY], ascending=[True, False])
    .reset_index(drop=True)
  )

  # Build First-Round campus matchups.
  r1_rows = []
  for row in cfp_games.itertuples():
    rnd = _cfp_round_name(
      getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
    )
    if rnd != 'First Round':
      continue
    ta, tb = str(row.team_a), str(row.team_b)
    if ta == _TBD_TEAM or tb == _TBD_TEAM:
      continue
    sa_seed = getattr(row, 'seed_a', np.nan)
    sb_seed = getattr(row, 'seed_b', np.nan)
    seed_a = int(sa_seed) if not pd.isna(sa_seed) else rank_map.get(ta, 99)
    seed_b = int(sb_seed) if not pd.isna(sb_seed) else rank_map.get(tb, 99)
    if seed_b < seed_a:
      ta, tb, seed_a, seed_b = tb, ta, seed_b, seed_a
    spend_a = spend_now.get(ta, np.nan)
    spend_b = spend_now.get(tb, np.nan)
    if (
      not pd.isna(spend_a)
      and not pd.isna(spend_b)
      and min(spend_a, spend_b) > 0
    ):
      ratio = float(max(spend_a, spend_b) / min(spend_a, spend_b))
      richer, poorer = (ta, tb) if spend_a >= spend_b else (tb, ta)
      higher_is_richer: object = bool(spend_a >= spend_b)
    else:
      ratio = np.nan
      richer, poorer = ta, tb
      higher_is_richer = np.nan
    done = bool(getattr(row, 'completed', False))
    winner = str(getattr(row, 'winner', '') or '') if done else ''
    score = ''
    richer_won: object = np.nan
    if done and not pd.isna(row.score_a) and not pd.isna(row.score_b):
      score = f'{int(max(row.score_a, row.score_b))}-{int(min(row.score_a, row.score_b))}'
      if not pd.isna(spend_a) and not pd.isna(spend_b) and spend_a != spend_b:
        richer_won = bool(winner == richer)
    r1_rows.append(
      {
        'date': str(getattr(row, 'date', ''))[:10],
        'bowl_name': str(row.bowl_name),
        'higher_seed': seed_a,
        'higher_team': ta,
        'higher_record': records.get(ta, '-'),
        'higher_spend': spend_a,
        'lower_seed': seed_b,
        'lower_team': tb,
        'lower_record': records.get(tb, '-'),
        'lower_spend': spend_b,
        'richer_team': richer,
        'poorer_team': poorer,
        'budget_ratio': ratio,
        'higher_is_richer': higher_is_richer,
        'completed': done,
        'score': score,
        'winner': winner,
        'richer_won': richer_won,
      }
    )
  first_round = (
    pd.DataFrame(r1_rows).sort_values('higher_seed').reset_index(drop=True)
    if r1_rows
    else empty
  )

  byes = bracket_field[bracket_field['role'] == 'First-round bye'][
    MONEY
  ].dropna()
  hosts = bracket_field[bracket_field['role'] == 'First-round host'][
    MONEY
  ].dropna()
  visitors = bracket_field[bracket_field['role'] == 'First-round visitor'][
    MONEY
  ].dropna()
  autobids = sorted(
    bracket_field[bracket_field['is_autobid']]['school'].tolist()
  )
  displaced = (
    sorted(top12_set - set(bracket_field['school']))
    if len(bracket_field) >= CFP_FIELD_SIZE
    else []
  )
  delta = np.nan
  if autobids and displaced:
    in_sum = float(spend_now.reindex(autobids).dropna().sum())
    out_sum = float(spend_now.reindex(displaced).dropna().sum())
    if in_sum > 0 and out_sum > 0:
      delta = in_sum - out_sum
  tier_summary: dict[str, object] = {
    'q80': q80_now,
    'bracket_n': int(len(bracket_field)),
    'bracket_median': float(bracket_field[MONEY].dropna().median())
    if bracket_field[MONEY].notna().any()
    else np.nan,
    'bracket_top_fifth': int((bracket_field[MONEY] >= q80_now).sum())
    if not pd.isna(q80_now)
    else 0,
    'bye_median': float(byes.median()) if not byes.empty else np.nan,
    'host_median': float(hosts.median()) if not hosts.empty else np.nan,
    'visitor_median': float(visitors.median())
    if not visitors.empty
    else np.nan,
    'first_round_mismatches': int(
      (first_round['budget_ratio'] >= MISMATCH_RATIO).sum()
    )
    if not first_round.empty
    else 0,
    'autobid_schools': autobids,
    'displaced_schools': displaced,
    'autobid_budget_delta': delta,
  }
  return bracket_history, bracket_field, first_round, tier_summary


def bowl_selection_audit(
  merged: pd.DataFrame,
  games: pd.DataFrame,
  postseason_frame: pd.DataFrame | None,
  rankings: pd.DataFrame | None = None,
  top_mismatches: int = BOWL_MISMATCH_TOP_N,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
  """Audits announced bowl pairings against eligible teams and budget gaps.

  Compares NCAA bowl-eligible FBS teams against the scheduled postseason
  slate to list eligible programs absent from the postseason (opt-outs or
  tie-in squeezes) and surfaces the biggest non-playoff bowl budget gaps.

  Args:
    merged (pd.DataFrame): Current-season analysis table.
    games (pd.DataFrame): Current-season long team-game frame.
    postseason_frame (pd.DataFrame | None): Scheduled/completed postseason
      games for the current season.
    rankings (pd.DataFrame | None): Latest CFP Top 25 rankings.
    top_mismatches (int): Maximum rows in the bowl-mismatch watchlist.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]: Eligible teams not
    in the postseason, top non-playoff bowl budget mismatches, and slate
    summary statistics.
  """
  empty = pd.DataFrame()
  if (
    merged.empty
    or games.empty
    or postseason_frame is None
    or postseason_frame.empty
  ):
    return empty, empty, {}

  played = trends.played_games(games)
  if played.empty:
    return empty, empty, {}
  bowl_wins = trends.countable_bowl_wins(played)
  fbs = set(merged['school'].dropna())

  cfp_teams: set[str] = set()
  bowl_teams: set[str] = set()
  bowl_rows = []
  spend = merged.set_index('school')[MONEY]
  records = _season_record_map(merged)

  for row in postseason_frame.itertuples():
    ta, tb = str(row.team_a), str(row.team_b)
    valid = [t for t in (ta, tb) if t in fbs]
    if bool(row.is_cfp):
      cfp_teams.update(valid)
      continue
    bowl_teams.update(valid)
    if len(valid) != 2:
      continue
    a, b = valid[0], valid[1]
    sa, sb = spend.get(a, np.nan), spend.get(b, np.nan)
    if not pd.isna(sa) and not pd.isna(sb) and sb > sa:
      a, b, sa, sb = b, a, sb, sa
    ratio = (
      float(sa / sb)
      if not pd.isna(sa) and not pd.isna(sb) and sb > 0
      else np.nan
    )
    done = bool(getattr(row, 'completed', False))
    winner = str(getattr(row, 'winner', '') or '') if done else ''
    score = ''
    richer_won: object = np.nan
    if done and not pd.isna(row.score_a) and not pd.isna(row.score_b):
      score = f'{int(max(row.score_a, row.score_b))}-{int(min(row.score_a, row.score_b))}'
      if not pd.isna(sa) and not pd.isna(sb) and sa != sb:
        richer_won = bool(winner == a)
    bowl_rows.append(
      {
        'date': _eastern_date(getattr(row, 'date', '')),
        'bowl_name': str(row.bowl_name),
        'richer_team': a,
        'richer_record': records.get(a, '-'),
        'richer_spend': sa,
        'poorer_team': b,
        'poorer_record': records.get(b, '-'),
        'poorer_spend': sb,
        'budget_ratio': ratio,
        'completed': done,
        'score': score,
        'winner': winner,
        'richer_won': richer_won,
      }
    )

  invited = cfp_teams | bowl_teams
  frame = merged.copy()
  frame['bowl_wins'] = frame['school'].map(bowl_wins).fillna(0).astype(int)
  frame['bowl_eligible'] = frame['bowl_wins'] >= trends.BOWL_WINS
  frame['budget_rank'] = frame[MONEY].rank(ascending=False, method='min')
  if rankings is not None and not rankings.empty:
    rk_map = rankings.drop_duplicates('school').set_index('school')['cfp_rank']
    frame['cfp_rank'] = frame['school'].map(rk_map)
  else:
    frame['cfp_rank'] = np.nan

  left_out = (
    frame[frame['bowl_eligible'] & (~frame['school'].isin(invited))][
      [
        'school',
        'conference',
        'wins',
        'losses',
        MONEY,
        'budget_rank',
        'cfp_rank',
        MARGIN,
      ]
    ]
    .sort_values(MONEY, ascending=False, na_position='last')
    .reset_index(drop=True)
  )

  all_bowls = pd.DataFrame(bowl_rows)
  priced_bowls = (
    all_bowls.dropna(subset=['budget_ratio']) if not all_bowls.empty else empty
  )
  mismatches = (
    priced_bowls.sort_values('budget_ratio', ascending=False)
    .head(top_mismatches)
    .reset_index(drop=True)
    if not priced_bowls.empty
    else empty
  )
  mis_count = (
    int((priced_bowls['budget_ratio'] >= MISMATCH_RATIO).sum())
    if not priced_bowls.empty
    else 0
  )
  summary: dict[str, float] = {
    'eligible_all': float(frame['bowl_eligible'].sum()),
    'invited_teams': float(len(invited)),
    'cfp_teams': float(len(cfp_teams)),
    'bowl_teams': float(len(bowl_teams)),
    'bowl_games': float(len(all_bowls)),
    'priced_bowls': float(len(priced_bowls)),
    'median_ratio': float(priced_bowls['budget_ratio'].median())
    if not priced_bowls.empty
    else float('nan'),
    'mismatch_count': float(mis_count),
    'mismatch_share': float(mis_count / len(priced_bowls))
    if not priced_bowls.empty
    else float('nan'),
    'left_out_n': float(len(left_out)),
    'slots_filled': float(len(invited) >= config.POSTSEASON_BOWL_SPOTS),
  }
  return left_out, mismatches, summary


#: Ordered game settings for the matchup budget-ratio comparison.
RATIO_SETTINGS = (
  'Non-conf FBS',
  'CFP First Round',
  'Non-playoff bowls',
  'Conference play',
)


def matchup_budget_ratios(
  panel: pd.DataFrame,
  games: pd.DataFrame,
  postseason_frame: pd.DataFrame | None,
  season: int,
) -> pd.DataFrame:
  """Computes per-game richer/poorer budget ratios across game settings.

  Compares regular-season non-conference FBS games, conference games,
  CFP First-Round matchups, and scheduled/completed non-playoff bowls
  for ``season`` so the report can visualise why bowl pairings flatten
  the budget edge.

  Args:
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    games (pd.DataFrame): Long team-game frame for ``season``.
    postseason_frame (pd.DataFrame | None): Postseason matchups for
      ``season``.
    season (int): Season year.

  Returns:
    pd.DataFrame: One row per priced game with ``setting`` and ``ratio``.
  """
  spend = trends.season_money(panel, season)
  if spend.empty:
    return pd.DataFrame()

  rows: list[dict[str, object]] = []
  if games is not None and not games.empty:
    played = trends.played_games(games)
    if 'game_id' in played.columns:
      unique_games = played.drop_duplicates('game_id')
    else:
      pairs = [
        tuple(sorted((str(a), str(b)))) + (int(w),)
        for a, b, w in zip(
          played['school'], played['opponent'], played['week'], strict=True
        )
      ]
      unique_games = played.assign(_pair=pairs).drop_duplicates('_pair')
    for game_type, label in (
      ('nonconf_fbs', 'Non-conf FBS'),
      ('conference', 'Conference play'),
    ):
      sub = unique_games[unique_games['game_type'] == game_type]
      sa = sub['school'].map(spend)
      sb = sub['opponent'].map(spend)
      valid = sa.notna() & sb.notna() & (sa > 0) & (sb > 0)
      ratios = np.maximum(sa[valid], sb[valid]) / np.minimum(
        sa[valid], sb[valid]
      )
      for val in ratios:
        rows.append({'setting': label, 'ratio': float(val)})

  if postseason_frame is not None and not postseason_frame.empty:
    for row in postseason_frame.itertuples():
      ta, tb = str(row.team_a), str(row.team_b)
      if ta == _TBD_TEAM or tb == _TBD_TEAM:
        continue
      sa, sb = spend.get(ta, np.nan), spend.get(tb, np.nan)
      if pd.isna(sa) or pd.isna(sb) or min(sa, sb) <= 0:
        continue
      is_cfp = bool(row.is_cfp)
      if is_cfp:
        rnd = _cfp_round_name(
          getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
        )
        if rnd != 'First Round':
          continue
        label = 'CFP First Round'
      else:
        label = 'Non-playoff bowls'
      rows.append({'setting': label, 'ratio': float(max(sa, sb) / min(sa, sb))})

  return pd.DataFrame(rows)


def bowl_extremes(
  merged: pd.DataFrame,
  games: pd.DataFrame,
  top_n: int = 5,
  slots_filled: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
  """Counts NCAA-eligible FBS teams and finds the budget extremes.

  Applies the NCAA cap of at most one FCS win toward the six-win threshold
  across all FBS teams (including service academies), counts teams sitting
  at five countable wins with a regular-season game left (e.g. Army-Navy,
  unless postseason slots are already locked), and lists the richest teams
  missing a bowl alongside the cheapest teams that qualified.

  Args:
    merged (pd.DataFrame): Current-season analysis table.
    games (pd.DataFrame): Current-season long team-game frame.
    top_n (int): Rows in each extreme table.
    slots_filled (bool): When ``True``, postseason invitations are already
      finalised so late 5-win teams are no longer counted as pending.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]: Richest ineligible
    programs, cheapest eligible programs, and counts dict (``eligible_all``,
    ``fbs_teams``, ``pending_five``, ``ineligible_two_fcs``, ``spots``,
    ``surplus``).
  """
  empty = pd.DataFrame()
  if merged.empty or games.empty:
    return empty, empty, {}
  played = trends.played_games(games)
  if played.empty:
    return empty, empty, {}
  total_wins = (played['margin'] > 0).groupby(played['school']).sum()
  bowl_wins = trends.countable_bowl_wins(played)
  unplayed = games[~games['completed'].fillna(False).astype(bool)]
  # Only count remaining non-CCG regular games (e.g. Army-Navy).
  end = trends.regular_season_weeks(games)
  pending_games = (
    unplayed[unplayed['week'] != end + 1]
    if end and 'week' in unplayed.columns
    else unplayed
  )
  has_game_left = set(pending_games['school'].dropna())

  frame = merged.copy()
  frame['bowl_wins'] = frame['school'].map(bowl_wins).fillna(0).astype(int)
  frame['raw_wins'] = frame['school'].map(total_wins).fillna(0).astype(int)
  frame['bowl_eligible'] = frame['bowl_wins'] >= trends.BOWL_WINS
  frame['budget_rank'] = frame[MONEY].rank(ascending=False, method='min')

  eligible_all = int(frame['bowl_eligible'].sum())
  pending_five = (
    0
    if slots_filled
    else int(
      (
        (frame['bowl_wins'] == trends.BOWL_WINS - 1)
        & frame['school'].isin(has_game_left)
      ).sum()
    )
  )
  ineligible_two_fcs = int(
    ((frame['raw_wins'] >= trends.BOWL_WINS) & (~frame['bowl_eligible'])).sum()
  )
  counts = {
    'eligible_all': eligible_all,
    'fbs_teams': int(len(frame)),
    'pending_five': pending_five,
    'ineligible_two_fcs': ineligible_two_fcs,
    'spots': config.POSTSEASON_BOWL_SPOTS,
    'surplus': eligible_all - config.POSTSEASON_BOWL_SPOTS,
  }

  priced = frame.dropna(subset=[MONEY])
  cols = [
    'school',
    'conference',
    MONEY,
    'budget_rank',
    'wins',
    'losses',
    MARGIN,
  ]
  richest_out = (
    priced[~priced['bowl_eligible']]
    .nlargest(top_n, MONEY)[cols]
    .reset_index(drop=True)
  )
  cheapest_in = (
    priced[priced['bowl_eligible']]
    .nsmallest(top_n, MONEY)[cols]
    .reset_index(drop=True)
  )
  return richest_out, cheapest_in, counts


def rivalry_week_upsets(
  games: pd.DataFrame,
  panel: pd.DataFrame,
  prev_rankings: pd.DataFrame | None,
  season: int,
  week: int,
) -> pd.DataFrame:
  """Lists upsets of CFP-ranked opponents in ``week`` with budgets.

  Args:
    games (pd.DataFrame): Long team-game frame for ``season``.
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    prev_rankings (pd.DataFrame | None): CFP rankings published heading
      into ``week``.
    season (int): Season year.
    week (int): Week to inspect (typically the final regular-season week).

  Returns:
    pd.DataFrame: One row per ranked upset sorted by the loser's rank.
  """
  if games.empty or prev_rankings is None or prev_rankings.empty:
    return pd.DataFrame()
  spend = trends.season_money(panel, season)
  played = trends.played_games(games)
  wk = played[(played['week'] == week) & (played['margin'] > 0)].copy()
  if wk.empty:
    return pd.DataFrame()
  rk = prev_rankings.drop_duplicates('school').set_index('school')['cfp_rank']
  wk['winner_rank'] = wk['school'].map(rk)
  wk['loser_rank'] = wk['opponent'].map(rk)
  upsets = wk[
    wk['loser_rank'].notna()
    & (wk['winner_rank'].isna() | (wk['winner_rank'] > wk['loser_rank']))
  ].copy()
  if upsets.empty:
    return pd.DataFrame()
  upsets['winner_spend'] = upsets['school'].map(spend)
  upsets['loser_spend'] = upsets['opponent'].map(spend)
  upsets['score'] = [
    f'{int(pf)}-{int(pa)}'
    for pf, pa in zip(
      upsets['points_for'], upsets['points_against'], strict=True
    )
  ]
  return (
    upsets.rename(columns={'school': 'winner', 'opponent': 'loser'})[
      [
        'winner',
        'winner_rank',
        'winner_spend',
        'loser',
        'loser_rank',
        'loser_spend',
        'score',
      ]
    ]
    .sort_values('loser_rank')
    .reset_index(drop=True)
  )


def load_coaching_changes(season: int) -> pd.DataFrame:
  """Loads the curated coaching-carousel CSV for ``season`` if present.

  Args:
    season (int): Season year.

  Returns:
    pd.DataFrame: Coaching changes table, or empty when no file exists.
  """
  path = config.FINANCE_DIR / f'coaching_changes_{season}.csv'
  if not path.exists():
    return pd.DataFrame()
  return pd.read_csv(path)


def coaching_carousel_analysis(
  merged: pd.DataFrame,
  changes: pd.DataFrame | None,
  forecast: pd.DataFrame | None,
  residuals: pd.DataFrame | None,
  season: int,
) -> tuple[pd.DataFrame, dict[str, float]]:
  """Tests whether fired/resigned coaches missed their budget and forecast.

  Poached Group of Six coaches hired into bigger jobs are separated from
  performance dismissals/resignations so the test isolates firings.

  Args:
    merged (pd.DataFrame): Current-season analysis table.
    changes (pd.DataFrame | None): Output of :func:`load_coaching_changes`.
    forecast (pd.DataFrame | None): Full-field forecast frame containing
      ``school`` and ``surprise`` (actual minus preseason forecast).
    residuals (pd.DataFrame | None): Output of
      :func:`cfbmoney.drivers.budget_residuals`.
    season (int): Current season.

  Returns:
    tuple[pd.DataFrame, dict[str, float]]: Enriched carousel table (joined
    with record, budget, forecast gap and budget residual) and summary test
    statistics dict.
  """
  empty = pd.DataFrame()
  if merged.empty or changes is None or changes.empty:
    return empty, {}

  base = merged.set_index('school')[
    ['conference', 'wins', 'losses', 'win_pct', MARGIN, MONEY]
  ].copy()
  base['is_power'] = base['conference'].isin(config.POWER_CONFERENCES)
  if (
    forecast is not None
    and not forecast.empty
    and 'surprise' in forecast.columns
  ):
    base['forecast_gap'] = forecast.drop_duplicates('school').set_index(
      'school'
    )['surprise']
  else:
    base['forecast_gap'] = np.nan
  if residuals is not None and not residuals.empty:
    r_cur = residuals[residuals['season'] == season].drop_duplicates('school')
    base['budget_residual'] = r_cur.set_index('school')['residual']
  else:
    base['budget_residual'] = np.nan

  table = changes.copy()
  key = 'espn_school' if 'espn_school' in table.columns else 'school'
  table['school'] = table[key]
  for col in (
    'conference',
    'is_power',
    'wins',
    'losses',
    'win_pct',
    MARGIN,
    MONEY,
    'forecast_gap',
    'budget_residual',
  ):
    table[col] = table['school'].map(base[col])
  if 'buyout_usd' in table.columns:
    table['buyout_usd'] = pd.to_numeric(table['buyout_usd'], errors='coerce')
  else:
    table['buyout_usd'] = np.nan

  dismissed_schools = set(
    table[table['departure_type'].isin(DISMISSAL_TYPES)]['school']
  )
  poached_schools = set(
    table[table['departure_type'] == POACHED_TYPE]['school']
  )
  dismissed = base[base.index.isin(dismissed_schools)]
  retained = base[
    (~base.index.isin(dismissed_schools)) & (~base.index.isin(poached_schools))
  ]

  p4_dismissed = table[
    table['departure_type'].isin(DISMISSAL_TYPES)
    & table['is_power'].fillna(False)
  ]
  g6_dismissed = table[
    table['departure_type'].isin(DISMISSAL_TYPES)
    & (~table['is_power'].fillna(False))
  ]
  summary: dict[str, float] = {
    'dismissed_n': float(len(dismissed_schools)),
    'p4_dismissed_n': float(len(p4_dismissed)),
    'g6_dismissed_n': float(len(g6_dismissed)),
    'poached_n': float(len(poached_schools)),
    'p4_buyout_total': float(p4_dismissed['buyout_usd'].dropna().sum()),
    'below_budget_n': float((dismissed['budget_residual'] < 0).sum()),
    'below_budget_total': float(dismissed['budget_residual'].notna().sum()),
  }
  for metric, key_prefix in (
    ('forecast_gap', 'forecast'),
    ('budget_residual', 'residual'),
    ('win_pct', 'win_pct'),
  ):
    a = dismissed[metric].dropna()
    b = retained[metric].dropna()
    if len(a) >= MIN_GROUP_SIZE and len(b) >= MIN_GROUP_SIZE:
      _, p_val = stats.mannwhitneyu(a, b)
      summary[f'{key_prefix}_dismissed_med'] = float(a.median())
      summary[f'{key_prefix}_retained_med'] = float(b.median())
      summary[f'{key_prefix}_p'] = float(p_val)

  table = table.sort_values(
    ['departure_type', 'buyout_usd', MONEY],
    ascending=[True, False, False],
    na_position='last',
  ).reset_index(drop=True)
  return table, summary


def load_postseason_drama(season: int) -> pd.DataFrame:
  """Loads curated postseason disruption and governance notes for ``season``.

  Args:
    season (int): Season year.

  Returns:
    pd.DataFrame: Drama/governance table, or empty when no file exists.
  """
  path = config.FINANCE_DIR / f'postseason_drama_{season}.csv'
  if not path.exists():
    return pd.DataFrame()
  return pd.read_csv(path)


def _school_disruption_tags(
  changes: pd.DataFrame | None,
  drama: pd.DataFrame | None,
) -> dict[str, str]:
  """Maps schools to a short postseason disruption label (coaching/QB)."""
  tags: dict[str, list[str]] = {}
  if changes is not None and not changes.empty:
    key = 'espn_school' if 'espn_school' in changes.columns else 'school'
    for row in changes.itertuples():
      school = str(getattr(row, key, '') or '')
      dep = str(getattr(row, 'departure_type', '') or '')
      if not school:
        continue
      if dep == POACHED_TYPE:
        tags.setdefault(school, []).append('coach poached')
      elif dep in DISMISSAL_TYPES:
        tags.setdefault(school, []).append('coach fired')
  if drama is not None and not drama.empty:
    key = 'espn_school' if 'espn_school' in drama.columns else 'school'
    cat_labels = {
      'coaching_cfp': 'interim CFP coach',
      'legal_qb': 'QB eligibility TRO',
      'bowl_opt_out': 'QB/team opt-out',
      'portal_qb': 'QB/roster portal exit',
    }
    for row in drama.itertuples():
      school = str(getattr(row, key, '') or '')
      cat = str(getattr(row, 'category', '') or '')
      label = cat_labels.get(cat)
      if school and label and label not in tags.get(school, []):
        tags.setdefault(school, []).append(label)
  return {k: '; '.join(v) for k, v in tags.items()}


def live_postseason_tracker(
  panel: pd.DataFrame,
  postseason_frame: pd.DataFrame | None,
  changes: pd.DataFrame | None,
  drama: pd.DataFrame | None,
  season: int,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
  """Tracks completed current-season bowls/CFP and locked CFP Quarterfinals.

  Args:
    panel (pd.DataFrame): Multi-season analysis panel with spending.
    postseason_frame (pd.DataFrame | None): Output of
      :func:`cfbmoney.build.build_postseason_frame` for ``season``.
    changes (pd.DataFrame | None): Coaching carousel frame for ``season``.
    drama (pd.DataFrame | None): Curated postseason drama table for ``season``.
    season (int): Current season year.

  Returns:
    tuple: ``(completed_bowls, cfp_quarterfinals, live_summary)``.
  """
  empty = pd.DataFrame()
  if postseason_frame is None or postseason_frame.empty:
    return empty, empty, {}

  spend = trends.season_money(panel, season)
  tags = _school_disruption_tags(changes, drama)
  done_mask = postseason_frame['completed'].fillna(False).astype(bool)

  cfp_done = postseason_frame[
    done_mask & postseason_frame['is_cfp'].astype(bool)
  ]
  bowl_done = postseason_frame[
    done_mask & (~postseason_frame['is_cfp'].astype(bool))
  ]

  cfp_played = 0
  cfp_richer = 0
  cfp_mis_played = 0
  cfp_mis_richer = 0
  for row in cfp_done.itertuples():
    sa, sb = (
      spend.get(str(row.team_a), np.nan),
      spend.get(str(row.team_b), np.nan),
    )
    if pd.isna(sa) or pd.isna(sb) or min(sa, sb) <= 0 or sa == sb:
      continue
    richer = str(row.team_a) if sa > sb else str(row.team_b)
    ratio = float(max(sa, sb) / min(sa, sb))
    won = str(row.winner) == richer
    cfp_played += 1
    cfp_richer += int(won)
    if ratio >= MISMATCH_RATIO:
      cfp_mis_played += 1
      cfp_mis_richer += int(won)

  bowl_rows = []
  bowls_played = 0
  bowls_richer = 0
  for row in bowl_done.itertuples():
    winner = str(row.winner)
    loser = str(row.loser)
    sw, sl = spend.get(winner, np.nan), spend.get(loser, np.nan)
    has_money = not pd.isna(sw) and not pd.isna(sl) and min(sw, sl) > 0
    ratio = float(max(sw, sl) / min(sw, sl)) if has_money else np.nan
    richer_won: object = bool(sw > sl) if has_money and sw != sl else np.nan
    if has_money and sw != sl:
      bowls_played += 1
      bowls_richer += int(sw > sl)
    score = (
      f'{int(max(row.score_a, row.score_b))}-{int(min(row.score_a, row.score_b))}'
      if not pd.isna(row.score_a) and not pd.isna(row.score_b)
      else '-'
    )
    notes = []
    if winner in tags:
      notes.append(f'{winner}: {tags[winner]}')
    if loser in tags:
      notes.append(f'{loser}: {tags[loser]}')
    bowl_rows.append(
      {
        'date': _eastern_date(getattr(row, 'date', '')),
        'bowl_name': str(row.bowl_name),
        'winner': winner,
        'winner_spend': sw,
        'loser': loser,
        'loser_spend': sl,
        'score': score,
        'budget_ratio': ratio,
        'richer_won': richer_won,
        'note': '; '.join(notes),
      }
    )
  completed_bowls = (
    pd.DataFrame(bowl_rows)
    .sort_values(['date', 'bowl_name'])
    .reset_index(drop=True)
    if bowl_rows
    else empty
  )

  r1_winners: dict[frozenset[int], str] = {}
  for row in cfp_done.itertuples():
    rnd = _cfp_round_name(
      getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
    )
    sa_seed = getattr(row, 'seed_a', np.nan)
    sb_seed = getattr(row, 'seed_b', np.nan)
    winner = str(getattr(row, 'winner', '') or '')
    if (
      rnd == 'First Round'
      and winner
      and winner != _TBD_TEAM
      and not pd.isna(sa_seed)
      and not pd.isna(sb_seed)
    ):
      r1_winners[frozenset({int(sa_seed), int(sb_seed)})] = winner

  qf_rows = []
  for row in postseason_frame[
    postseason_frame['is_cfp'].astype(bool)
  ].itertuples():
    rnd = _cfp_round_name(
      getattr(row, 'bowl_name', ''), getattr(row, 'cfp_round', None)
    )
    if rnd != 'Quarterfinal':
      continue
    ta, tb = str(row.team_a), str(row.team_b)
    seed_a = getattr(row, 'seed_a', np.nan)
    seed_b = getattr(row, 'seed_b', np.nan)
    if tb == _TBD_TEAM and not pd.isna(seed_a):
      feeder = CFP_QUARTERFINAL_FEEDERS.get(int(seed_a))
      if feeder and feeder in r1_winners:
        tb = r1_winners[feeder]
    elif ta == _TBD_TEAM and not pd.isna(seed_b):
      feeder = CFP_QUARTERFINAL_FEEDERS.get(int(seed_b))
      if feeder and feeder in r1_winners:
        ta = r1_winners[feeder]
    sa = spend.get(ta, np.nan) if ta != _TBD_TEAM else np.nan
    sb = spend.get(tb, np.nan) if tb != _TBD_TEAM else np.nan
    ratio = (
      float(max(sa, sb) / min(sa, sb))
      if not pd.isna(sa) and not pd.isna(sb) and min(sa, sb) > 0
      else np.nan
    )
    notes = []
    for t in (ta, tb):
      if t != _TBD_TEAM and t in tags:
        notes.append(f'{t}: {tags[t]}')
    qf_rows.append(
      {
        'date': _eastern_date(getattr(row, 'date', '')),
        'bowl_name': str(row.bowl_name)
        .replace('College Football Playoff Quarterfinal at the ', '')
        .replace(' Presented by Prudential', ''),
        'team_a': ta,
        'spend_a': sa,
        'team_b': tb,
        'spend_b': sb,
        'budget_ratio': ratio,
        'completed': bool(getattr(row, 'completed', False)),
        'note': '; '.join(notes),
      }
    )
  quarterfinals = (
    pd.DataFrame(qf_rows)
    .sort_values(['date', 'bowl_name'])
    .reset_index(drop=True)
    if qf_rows
    else empty
  )

  live_summary = {
    'total_played': int(done_mask.sum()),
    'total_games': int(len(postseason_frame)),
    'cfp_played': int(cfp_done.shape[0]),
    'cfp_priced_played': cfp_played,
    'cfp_richer_wins': cfp_richer,
    'cfp_mismatch_played': cfp_mis_played,
    'cfp_mismatch_wins': cfp_mis_richer,
    'bowls_played': int(bowl_done.shape[0]),
    'bowls_priced_played': bowls_played,
    'bowls_richer_wins': bowls_richer,
  }
  return completed_bowls, quarterfinals, live_summary
