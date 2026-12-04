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

import logging
from collections.abc import Mapping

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


def cfp_budget_wall(
  panel: pd.DataFrame,
  games_by_season: Mapping[int, pd.DataFrame],
  rankings_by_season: Mapping[int, pd.DataFrame],
  season: int,
) -> tuple[dict[str, float], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
  """Tests whether the CFP committee favors bigger budgets given record.

  Compares regular-season contenders (at most :data:`WALL_MAX_LOSSES`
  losses) who made the CFP Top 25 against those left unranked, both
  across all of FBS and within Power Four plus Notre Dame.

  Args:
    panel (pd.DataFrame): Multi-season frame with spending and conferences.
    games_by_season (Mapping[int, pd.DataFrame]): Team-game frames.
    rankings_by_season (Mapping[int, pd.DataFrame]): Penultimate CFP polls.
    season (int): Current season for the detail tables and scatter frame.

  Returns:
    tuple[dict[str, float], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    Test statistics dict, current-season unranked ``<=2``-loss teams,
    current-season ranked ``4+``-loss teams, and the current-season
    plotting frame of teams with at least :data:`WALL_PLOT_MIN_WINS` wins.
  """
  frames = []
  for year, ranks in sorted(rankings_by_season.items()):
    games = games_by_season.get(year)
    if ranks is None or ranks.empty or games is None or games.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    played = trends.played_games(games)
    end = trends.regular_season_weeks(games)
    reg = played[played['week'] <= end] if end else played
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
    }

  current = all_teams[all_teams['season'] == season].copy()
  if current.empty:
    return summary, empty, empty, empty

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
  """Builds the conference championship matchups and historical richer rate.

  Championship games sit in ``regular_season_weeks + 1`` of each season.

  Args:
    panel (pd.DataFrame): Multi-season analysis table.
    games_by_season (Mapping[int, pd.DataFrame]): Team-game frames.
    rankings_by_season (Mapping[int, pd.DataFrame]): CFP rankings per season.
    season (int): Current season.

  Returns:
    tuple[pd.DataFrame, dict[str, float]]: Current-season title-game
    matchups (one row per game) and historical 2023-25 richer-side stats.
  """
  past_wins = 0
  past_games = 0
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
        # Put the richer team first for easy scanning.
        if not pd.isna(sa) and not pd.isna(sb) and sb > sa:
          a, b, sa, sb = b, a, sb, sa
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
            'completed': bool(row.completed),
          }
        )

  history: dict[str, float] = {}
  if past_games >= MIN_TEST_GAMES:
    history = {
      'past_wins': float(past_wins),
      'past_games': float(past_games),
      'past_rate': float(past_wins / past_games),
      'past_p': float(stats.binomtest(past_wins, past_games, 0.5).pvalue),
    }
  matchups = pd.DataFrame(matchup_rows)
  if not matchups.empty:
    matchups = matchups.sort_values(
      ['is_power', 'budget_ratio'], ascending=[False, False]
    ).reset_index(drop=True)
  return matchups, history


def postseason_money_edge(
  panel: pd.DataFrame,
  postseason_by_season: Mapping[int, pd.DataFrame],
  schedule_split: pd.DataFrame | None = None,
  ccg_history: dict[str, float] | None = None,
  season: int | None = None,
) -> tuple[pd.DataFrame, dict[str, float], pd.DataFrame]:
  """Measures whether the bigger budget wins bowl games and CFP rounds.

  Args:
    panel (pd.DataFrame): Multi-season analysis frame with spending.
    postseason_by_season (Mapping[int, pd.DataFrame]): Completed FBS-vs-FBS
      postseason frames from :func:`cfbmoney.build.build_postseason_frame`.
    schedule_split (pd.DataFrame | None): Output of
      :func:`cfbmoney.insights.schedule_split` for regular-season context.
    ccg_history (dict[str, float] | None): Historical conference title rate
      from :func:`championship_weekend`.
    season (int | None): In-progress season to exclude from completed-season
      context averages.

  Returns:
    tuple[pd.DataFrame, dict[str, float], pd.DataFrame]: Per-season bowl and
    CFP table, pooled test summary dict, and a 5-row game-context frame for
    plotting (Non-conf FBS, Conf titles, CFP Playoff, Conf regular season,
    Non-playoff bowls).
  """
  game_rows = []
  for year, frame in sorted(postseason_by_season.items()):
    if frame is None or frame.empty:
      continue
    spend = trends.season_money(panel, year)
    if spend.empty:
      continue
    for row in frame.itertuples():
      sw = spend.get(row.winner, np.nan)
      sl = spend.get(row.loser, np.nan)
      if pd.isna(sw) or pd.isna(sl) or sw == sl:
        continue
      richer_won = bool(sw > sl)
      ratio = float(max(sw, sl) / min(sw, sl))
      game_rows.append(
        {
          'season': int(year),
          'is_cfp': bool(row.is_cfp),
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
  cfp_all = games[games['is_cfp']]
  cfp_mis = cfp_all[cfp_all['ratio'] >= MISMATCH_RATIO]
  summary: dict[str, float] = {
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
  }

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
  context = pd.DataFrame(context_rows)
  return by_season, summary, context


def bowl_extremes(
  merged: pd.DataFrame,
  games: pd.DataFrame,
  top_n: int = 5,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
  """Counts NCAA-eligible FBS teams and finds the budget extremes.

  Applies the NCAA cap of at most one FCS win toward the six-win threshold
  across all FBS teams (including service academies), counts teams sitting
  at five countable wins with a regular-season game left (e.g. Army-Navy),
  and lists the richest teams missing a bowl alongside the cheapest teams
  that qualified.

  Args:
    merged (pd.DataFrame): Current-season analysis table.
    games (pd.DataFrame): Current-season long team-game frame.
    top_n (int): Rows in each extreme table.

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
  pending_five = int(
    (
      (frame['bowl_wins'] == trends.BOWL_WINS - 1)
      & frame['school'].isin(has_game_left)
    ).sum()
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
