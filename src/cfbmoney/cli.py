"""Command line interface.

Typical use during the season::

    python -m cfbmoney fetch            # refresh 2026 results from ESPN
    python -m cfbmoney money            # refresh federal finance filings
    python -m cfbmoney analyze          # correlations + regression
    python -m cfbmoney report           # markdown report and charts
    python -m cfbmoney all              # all of the above

Every subcommand accepts ``--season`` and can be pointed at earlier
seasons to build a historical baseline.
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import re
import sys
from collections.abc import Iterable

import pandas as pd

from . import __version__
from . import analyze
from . import build
from . import config
from . import dimensions as dimensions_module
from . import drivers as drivers_module
from . import espn
from . import finance
from . import gameday
from . import insights
from . import live as live_module
from . import plots
from . import postseason as postseason_module
from . import realignment
from . import report as report_module
from . import travel
from . import trends as trends_module
from .sources import draft as draft_source
from .sources import eada
from .sources import news as news_source

logger = logging.getLogger('cfbmoney')

# A release heading in CHANGELOG.md, e.g. ``## [0.10.0] - 2026-11-09``.
_RELEASE_HEADING = re.compile(r'^## \[(\d+)\.(\d+)\.\d+\]', re.MULTILINE)


def _configure_logging(verbose: bool) -> None:
  """Sets up root logging for the CLI."""
  logging.basicConfig(
    level=logging.DEBUG if verbose else logging.INFO,
    format='%(levelname)s %(name)s: %(message)s',
  )


def _group_ids(scope: str) -> list[int]:
  """Translates a scope flag into ESPN conference group ids.

  Args:
    scope: Either ``power`` or ``fbs``.

  Returns:
    The matching group ids.
  """
  return config.POWER_GROUP_IDS if scope == 'power' else config.FBS_GROUP_IDS


def command_fetch(args: argparse.Namespace) -> int:
  """Downloads teams, schedules and statistics from ESPN."""
  if getattr(args, 'delay', None) is not None:
    config.REQUEST_DELAY_SECONDS = args.delay
  use_cache = not (args.no_cache or getattr(args, 'fresh', False))
  workers = getattr(args, 'workers', 1)
  client = espn.EspnClient(season=args.season, use_cache=use_cache)
  teams = build.build_teams_frame(client.list_teams(_group_ids(args.scope)))
  logger.info('Fetched %d teams', len(teams))

  games = build.build_games_frame(client, teams, max_workers=workers)
  logger.info(
    'Fetched %d team-games (%d completed)',
    len(games),
    int(games['completed'].sum()),
  )
  stats = build.build_stats_frame(client, teams, max_workers=workers)
  season_frame = build.build_team_season_frame(teams, games, stats)

  frames: dict[str, pd.DataFrame] = {
    'teams': teams,
    'games': games,
    'games_unique': build.dedupe_games(games),
    'team_stats': stats,
    'team_season': season_frame,
  }
  reg_end = trends_module.regular_season_weeks(games)
  cfp_frames = []
  if reg_end:
    for poll_week in (reg_end, reg_end + 1, reg_end + 2):
      poll = build.build_cfp_rankings_frame(client, teams, week=poll_week)
      if not poll.empty:
        cfp_frames.append(poll)
  if not cfp_frames:
    latest_poll = build.build_cfp_rankings_frame(client, teams, week=None)
    if not latest_poll.empty:
      cfp_frames.append(latest_poll)
  if cfp_frames:
    frames['cfp_rankings'] = pd.concat(cfp_frames, ignore_index=True)

  post = build.build_postseason_frame(client, teams, include_scheduled=True)
  if not post.empty:
    frames['postseason'] = post

  build.write_frames(frames, args.season)
  try:
    news_source.fetch_and_merge_news(client, teams['school'], args.season)
  except espn.EspnError as exc:
    logger.warning('News intel fetch skipped: %s', exc)
  return 0


def command_money(args: argparse.Namespace) -> int:
  """Downloads and parses federal EADA filings and NFL Draft picks."""
  years = args.years
  if not years:
    latest = eada.latest_report_year()
    years = [latest - offset for offset in range(args.history)]
  eada.fetch_years(
    years,
    config.FINANCE_DIR / 'raw',
    config.FINANCE_DIR,
    fbs_only=bool(getattr(args, 'fbs_only', False)),
  )
  teams_path = config.PROCESSED_DIR / f'teams_{args.season}.csv'
  if teams_path.exists():
    try:
      schools = pd.read_csv(teams_path)['school'].dropna().unique().tolist()
      draft_source.fetch_and_write(
        schools, fresh=bool(getattr(args, 'fresh', False))
      )
    except draft_source.DraftError as exc:
      logger.warning('NFL draft refresh skipped: %s', exc)
  return 0


def command_draft(args: argparse.Namespace) -> int:
  """Downloads and aggregates nflverse NFL Draft picks by FBS school."""
  teams = build.read_frame('teams', args.season)
  schools = teams['school'].dropna().unique().tolist()
  draft_source.fetch_and_write(
    schools, fresh=bool(getattr(args, 'fresh', False))
  )
  return 0


def command_news(args: argparse.Namespace) -> int:
  """Fetches live ESPN CFB news and updates the season intel archive."""
  use_cache = not (args.no_cache or getattr(args, 'fresh', False))
  client = espn.EspnClient(season=args.season, use_cache=use_cache)
  teams = build.read_frame('teams', args.season)
  news_source.fetch_and_merge_news(client, teams['school'], args.season)
  return 0


def _load_analysis_table(season: int) -> pd.DataFrame:
  """Builds the merged money and results table for a season."""
  team_season = build.read_frame('team_season', season)
  money = finance.build_money_frame(team_season['school'], season=season)
  merged = analyze.merge_money_and_results(team_season, money)
  matched = merged['football_revenue'].notna().sum()
  logger.info('%d of %d teams matched to finance records', matched, len(merged))
  return merged


def command_analyze(args: argparse.Namespace) -> int:
  """Runs correlations and the regression, and writes the tables."""
  merged = _load_analysis_table(args.season)
  correlations = analyze.correlation_table(merged)
  model = None
  try:
    model = analyze.fit_ols(
      merged,
      outcome=args.outcome,
      predictor=args.predictor,
      conference_effects=not args.no_conference_effects,
    )
  except ValueError as exc:
    logger.error('Regression skipped: %s', exc)

  analyze.write_outputs(merged, correlations, model, args.season)

  if not correlations.empty:
    print('\nTop correlations with on-field performance:')
    print(
      correlations.head(12).to_string(
        index=False,
        float_format=lambda v: f'{v:0.3f}',
      )
    )
  if model:
    print(
      f'\nOLS {model["outcome"]} ~ {model["predictor"]}'
      f'{"" if args.no_conference_effects else " + conference"}: '
      f'n={model["n"]}, R2={model["r_squared"]:.3f}'
    )
    print(
      model['coefficients'].to_string(
        index=False, float_format=lambda v: f'{v:0.4f}'
      )
    )
    print('\nBiggest overperformers versus budget:')
    print(model['residuals'].head(10).to_string(index=False))
  return 0


def _prune_stale_figures(keep: Iterable[pathlib.Path]) -> list[str]:
  """Deletes PNGs in the figures directory that this run did not write.

  Chart filenames are derived from metric names, so renaming a metric or
  dropping a chart would otherwise leave an orphan PNG behind that the
  report no longer links to.

  Args:
    keep (Iterable[pathlib.Path]): Figures produced by the current run.

  Returns:
    list[str]: Names of the removed files, sorted.
  """
  if not config.FIGURES_DIR.exists():
    return []
  wanted = {path.resolve() for path in keep}
  removed = []
  for existing in config.FIGURES_DIR.glob('*.png'):
    if existing.resolve() not in wanted:
      existing.unlink()
      removed.append(existing.name)
  return sorted(removed)


def _load_games(seasons: Iterable[int]) -> dict[int, pd.DataFrame]:
  """Reads the long team-game frame for every season that has one."""
  games = {}
  for season in sorted(seasons):
    try:
      games[season] = build.read_frame('games', season)
    except FileNotFoundError:
      logger.debug('No games frame for %d', season)
  return games


def _load_cfp_rankings(
  seasons: Iterable[int],
  games_by_season: dict[int, pd.DataFrame],
  target_week: int | None = None,
) -> tuple[
  dict[int, pd.DataFrame], dict[int, pd.DataFrame], dict[int, pd.DataFrame]
]:
  """Reads latest, entering-week and pre-championship CFP polls per season.

  ESPN labels the poll published *before* week ``W``'s games as ``week = W``
  (e.g., ``week = 14`` enters Conference Championship Weekend and
  ``week = 15`` is Final Selection Sunday in a 13-week regular season).

  Args:
    seasons: Seasons to read.
    games_by_season: Long team-game frames per season.
    target_week: Current season's latest completed week (used to pick the
      exact poll entering that week for ranked-upset detection).

  Returns:
    Three mappings keyed by season: latest (penultimate/final) poll, poll
    entering ``target_week``, and poll entering championship week
    (``regular_season_weeks + 1``).
  """
  latest: dict[int, pd.DataFrame] = {}
  entering_week: dict[int, pd.DataFrame] = {}
  entering_ccg: dict[int, pd.DataFrame] = {}
  for year in sorted(seasons):
    try:
      frame = build.read_frame('cfp_rankings', year)
    except FileNotFoundError:
      continue
    if frame.empty:
      continue
    if 'week' not in frame.columns or frame['week'].isna().all():
      latest[int(year)] = frame
      entering_ccg[int(year)] = frame
      continue
    weeks = sorted(int(w) for w in frame['week'].dropna().unique())
    latest[int(year)] = frame[frame['week'] == weeks[-1]].reset_index(drop=True)
    reg_end = (
      trends_module.regular_season_weeks(games_by_season[year])
      if year in games_by_season
      else 0
    )
    ccg_week = reg_end + 1 if reg_end else 0
    if ccg_week and ccg_week in weeks:
      entering_ccg[int(year)] = frame[frame['week'] == ccg_week].reset_index(
        drop=True
      )
    else:
      entering_ccg[int(year)] = latest[int(year)]
    if target_week is not None and target_week in weeks:
      entering_week[int(year)] = frame[
        frame['week'] == target_week
      ].reset_index(drop=True)
    elif len(weeks) >= 2:
      entering_week[int(year)] = frame[frame['week'] == weeks[-2]].reset_index(
        drop=True
      )
  return latest, entering_week, entering_ccg


def _load_postseason(seasons: Iterable[int]) -> dict[int, pd.DataFrame]:
  """Reads completed postseason bowl/playoff frames for seasons that have one."""
  out = {}
  for year in sorted(seasons):
    try:
      frame = build.read_frame('postseason', year)
      if not frame.empty:
        out[int(year)] = frame
    except FileNotFoundError:
      continue
  return out


def _history_inputs(
  panel: pd.DataFrame, season: int, figures: list[str]
) -> dict[str, object]:
  """Builds the multi-season context: trends, drivers and relative spend.

  Args:
    panel (pd.DataFrame): Output of :func:`cfbmoney.analyze.build_panel`.
    season (int): The in-progress season.
    figures (list[str]): Figure paths; new charts are appended.

  Returns:
    dict[str, object]: Keyword arguments for
      :func:`cfbmoney.report.build_report`.
  """
  out: dict[str, object] = {
    'season_trend': analyze.correlation_by_season(panel),
  }
  history = plots.multi_season_scatter(
    panel, 'football_expenses', 'point_margin_per_game'
  )
  if history:
    figures.append(history)

  relative_panel = insights.add_relative_spend(panel)
  out['relative_by_season'] = insights.relative_spend_by_season(relative_panel)

  tiers = insights.budget_tiers(panel, season)
  if not tiers.empty:
    tiers.to_csv(config.PROCESSED_DIR / 'budget_tiers.csv', index=False)
    tiers_chart = plots.budget_tiers_chart(tiers, season)
    if tiers_chart:
      figures.append(tiers_chart)
  out['tiers'] = tiers

  # Beyond the budget: momentum, repeatable over-performance and the
  # box-score markers of a good team.
  momentum_table, momentum = drivers_module.momentum_vs_money(panel, season)
  residuals = drivers_module.budget_residuals(panel)
  residual_lag, over, under = drivers_module.residual_persistence(
    residuals, season
  )
  residuals.to_csv(config.PROCESSED_DIR / 'budget_residuals.csv', index=False)
  markers = drivers_module.box_score_markers(panel, season)
  markers_chart = plots.box_score_markers_chart(markers)
  if markers_chart:
    figures.append(markers_chart)
  out['drivers'] = {
    'momentum_table': momentum_table,
    'momentum': momentum,
    'residual_lag': residual_lag,
    'over': over,
    'under': under,
    'markers': markers,
    'schedule_strength': drivers_module.schedule_strength(panel, season),
    'budget_change': drivers_module.budget_change_effect(panel, season),
  }
  return out


def previous_release_week(changelog: str, week: int) -> int:
  """Returns the week covered by the last report before ``week``.

  Releases are versioned ``<season>.<week>.<fix>`` and each has a
  ``## [x.y.z]`` heading in the changelog.  Weeks without a release are
  skipped, so the report a reader last saw is not always ``week - 1``.

  Args:
    changelog (str): Contents of ``CHANGELOG.md``.
    week (int): The week of the report being built.

  Returns:
    int: The latest released week of this season below ``week``, or
    ``week - 1`` when the changelog names none.
  """
  major = __version__.split('.')[0]
  released = [
    int(minor)
    for season_part, minor in _RELEASE_HEADING.findall(changelog)
    if season_part == major
  ]
  earlier = [value for value in released if value < week]
  return max(earlier) if earlier else max(week - 1, 0)


def _since_week(week: int) -> int:
  """Reads the previous report's week from the project changelog."""
  path = config.PROJECT_ROOT / 'CHANGELOG.md'
  text = path.read_text() if path.exists() else ''
  return previous_release_week(text, week)


def _trend_inputs(
  panel: pd.DataFrame,
  games_by_season: dict[int, pd.DataFrame],
  season: int,
  figures: list[str],
) -> tuple[dict[str, object], int | None, dict[int, int]]:
  """Builds the same-point comparison, upsets and the in-season forecast.

  Returns:
    tuple[dict[str, object], int | None, dict[int, int]]: Report keyword
    arguments, the latest completed week of ``season`` (``None`` before
    kickoff) and the matched week of every season
    (:func:`cfbmoney.trends.matched_weeks`), which is what "the same
    point of the season" means everywhere downstream.
  """
  out: dict[str, object] = {}
  schedule = insights.schedule_split(panel, games_by_season)
  if not schedule.empty:
    schedule.to_csv(config.PROCESSED_DIR / 'schedule_split.csv', index=False)
  out['schedule_split'] = schedule

  weekly = trends_module.week_by_week(panel, games_by_season)
  current_weeks = weekly[weekly['season'] == season]['week']
  if current_weeks.empty:
    return out, None, {}
  latest = int(current_weeks.max())
  cuts = trends_module.matched_weeks(games_by_season, season, latest)
  since = _since_week(latest)
  logger.info(
    'Week %d of %d matched on games played to %s; previous report: week %d',
    latest,
    season,
    {year: week for year, week in sorted(cuts.items()) if year != season},
    since,
  )
  weekly.to_csv(config.PROCESSED_DIR / 'week_by_week.csv', index=False)
  upset_summary, upset_details = trends_module.upsets(
    panel, games_by_season, cuts
  )
  upset_details.to_csv(config.PROCESSED_DIR / 'upsets.csv', index=False)
  better, worse, forecast_fit = trends_module.expectation_vs_reality(
    panel, games_by_season, season, cuts
  )
  contender_summary, contender_details = trends_module.contenders(
    panel, games_by_season, season, cuts
  )
  contender_details.to_csv(config.PROCESSED_DIR / 'contenders.csv', index=False)
  edge = trends_module.late_season_edge(panel, games_by_season)
  if not edge.empty:
    edge.to_csv(config.PROCESSED_DIR / 'late_season_edge.csv', index=False)
    edge_chart = plots.late_season_edge_chart(edge, season)
    if edge_chart:
      figures.append(edge_chart)
  comparison = trends_module.same_week_comparison(weekly, season, latest)
  card = trends_module.scorecard(
    panel, games_by_season, weekly, season, [since, latest]
  )
  card.to_csv(config.PROCESSED_DIR / 'scorecard.csv', index=False)
  eligibility = trends_module.tier_eligibility(
    panel, games_by_season, season, cuts
  )
  if not eligibility.empty:
    eligibility.to_csv(
      config.PROCESSED_DIR / 'bowl_eligibility.csv', index=False
    )
  out['trends'] = {
    'week': latest,
    'since_week': since,
    'cuts': cuts,
    'regular_weeks': trends_module.regular_season_weeks(
      games_by_season[season]
    ),
    'comparison': comparison,
    'conf_test': trends_module.conf_rate_test(comparison, season),
    'projection_track': trends_module.projection_track(weekly, season),
    'upset_summary': upset_summary,
    'upset_test': trends_module.upset_rate_test(upset_summary, season),
    'upsets': upset_details,
    'better': better,
    'worse': worse,
    'forecast_fit': forecast_fit,
    'contender_summary': contender_summary,
    'contender_test': trends_module.contender_share_test(
      contender_summary, season
    ),
    'contenders': contender_details,
    'dropouts': trends_module.contender_dropouts(
      panel, games_by_season, season, latest, since
    ),
    'late_edge': edge,
    'eligibility': eligibility,
    'race': trends_module.eligibility_race(
      panel, games_by_season, season, cuts
    ),
    'scorecard': card,
  }
  trajectory = plots.season_trajectory_chart(weekly, season)
  if trajectory:
    figures.append(trajectory)
  return out, latest, cuts


def _gameday_inputs(
  merged: pd.DataFrame,
  panel: pd.DataFrame,
  games_by_season: dict[int, pd.DataFrame],
  season: int,
  week: int | None,
  figures: list[str],
  cuts: dict[int, int] | None = None,
) -> dict[str, object]:
  """Builds the luck, close-game, home-field and attendance results.

  Args:
    merged (pd.DataFrame): Merged analysis table for ``season``.
    panel (pd.DataFrame): Multi-season frame.
    games_by_season (dict[int, pd.DataFrame]): Long team-game frames.
    season (int): The in-progress season.
    week (int | None): Latest completed week, quoted in the report.
    figures (list[str]): Figure paths; new charts are appended.
    cuts (dict[int, int] | None): Matched week of every season, so each
      is compared at the same point; defaults to ``week`` everywhere.

  Returns:
    dict[str, object]: The ``gameday`` mapping for the report.
  """
  same_point = cuts or week
  luck_summary, luck_teams = gameday.pythagorean_luck(panel, season)
  if not luck_teams.empty:
    luck_teams.to_csv(
      config.PROCESSED_DIR / f'pythagorean_{season}.csv', index=False
    )
    luck_chart = plots.pythagorean_chart(luck_teams, season)
    if luck_chart:
      figures.append(luck_chart)

  close = gameday.close_games(panel, games_by_season, same_point)
  if not close.empty:
    close.to_csv(config.PROCESSED_DIR / 'close_games.csv', index=False)
    close_chart = plots.close_games_chart(close, season)
    if close_chart:
      figures.append(close_chart)

  attendance = gameday.home_attendance(games_by_season)
  same_week = gameday.home_attendance(games_by_season, same_point)
  league, gainers, losers, change = gameday.attendance_change(same_week, season)
  if not attendance.empty:
    attendance.to_csv(config.PROCESSED_DIR / 'attendance.csv', index=False)
    crowd_chart = plots.attendance_chart(merged, attendance, season)
    if crowd_chart:
      figures.append(crowd_chart)

  return {
    'week': week,
    'luck_summary': luck_summary,
    'luck_teams': luck_teams,
    'luck_persistence': gameday.luck_persistence(games_by_season, season),
    'close': close,
    'home': gameday.home_field(panel, games_by_season, same_point),
    'attendance_summary': gameday.attendance_summary(panel, attendance),
    'attendance_regression': gameday.attendance_vs_budget(
      panel, attendance, season
    ),
    'attendance_league': league,
    'attendance_gainers': gainers,
    'attendance_losers': losers,
    'attendance_change': change,
  }


def _realignment_inputs(
  panel: pd.DataFrame,
  games_by_season: dict[int, pd.DataFrame],
  season: int,
  figures: list[str],
) -> dict[str, object]:
  """Builds the conference-move and travel results."""
  out: dict[str, object] = {}
  moves = realignment.detect_moves(panel)
  if not moves.empty:
    changes = realignment.before_after(panel, moves)
    diaspora = realignment.diaspora(panel, moves)
    changes.to_csv(
      config.PROCESSED_DIR / 'realignment_changes.csv', index=False
    )
    out['realignment_changes'] = changes
    out['pac12_diaspora'] = diaspora
    if not diaspora.empty:
      diaspora.to_csv(config.PROCESSED_DIR / 'pac12_diaspora.csv', index=False)
      chart = plots.pac12_diaspora_chart(diaspora)
      if chart:
        figures.append(chart)

  # Travel burden: does flying east cost points?
  offsets = travel.school_offsets(
    panel[panel['season'] == season][['school', 'state']]
  )
  if games_by_season and offsets:
    annotated = travel.add_travel_columns(
      pd.concat(games_by_season.values(), ignore_index=True), offsets
    )
    by_shift = travel.performance_by_shift(annotated)
    within_team = travel.within_team_travel_effect(annotated)
    out['travel_by_shift'] = by_shift
    out['travel_within_team'] = within_team
    if not moves.empty:
      out['realignment_travel'] = travel.realignment_travel_change(
        annotated, moves
      )
    travel.travel_burden(annotated).to_csv(
      config.PROCESSED_DIR / 'travel_burden.csv', index=False
    )
  return out


def _postseason_inputs(
  merged: pd.DataFrame,
  panel: pd.DataFrame,
  games_by_season: dict[int, pd.DataFrame],
  seasons: Iterable[int],
  season: int,
  week: int | None,
  cuts: dict[int, int],
  schedule_split: pd.DataFrame | None,
  figures: list[str],
  upset_summary: pd.DataFrame | None = None,
) -> dict[str, object]:
  """Builds CFP, championship weekend, bowl and coaching-carousel inputs.

  Args:
    merged (pd.DataFrame): Current-season merged analysis table.
    panel (pd.DataFrame): Multi-season panel frame.
    games_by_season (dict[int, pd.DataFrame]): Long team-game frames.
    seasons (Iterable[int]): Seasons included in the panel.
    season (int): Current season.
    week (int | None): Latest completed week of ``season``.
    cuts (dict[int, int]): Matched weeks from :func:`cfbmoney.trends.matched_weeks`.
    schedule_split (pd.DataFrame | None): Conference/non-conference split.
    figures (list[str]): Figure paths; new charts are appended.
    upset_summary (pd.DataFrame | None): Regular-season 2x-mismatch summary
      from :func:`cfbmoney.trends.upsets`.

  Returns:
    dict[str, object]: The ``postseason`` mapping for the report.
  """
  rankings, entering_week, entering_ccg = _load_cfp_rankings(
    seasons, games_by_season, target_week=week
  )
  post_games = _load_postseason(seasons)

  bracket_history, bracket_field, cfp_first_round, bracket_summary = (
    postseason_module.cfp_bracket_analysis(
      panel, merged, rankings, post_games, season
    )
  )
  if not bracket_field.empty:
    bracket_field.to_csv(
      config.PROCESSED_DIR / f'cfp_bracket_{season}.csv', index=False
    )
  bracket_teams = (
    set(bracket_field['school']) if not bracket_field.empty else None
  )

  cfp_profile = postseason_module.cfp_budget_profile(panel, rankings)
  wall_summary, unranked_contenders, ranked_four_loss, wall_plot = (
    postseason_module.cfp_budget_wall(
      panel, games_by_season, rankings, season, bracket_teams=bracket_teams
    )
  )
  matchups, ccg_history = postseason_module.championship_weekend(
    panel, games_by_season, entering_ccg, season
  )
  if not matchups.empty:
    matchups.to_csv(
      config.PROCESSED_DIR / f'championship_games_{season}.csv', index=False
    )
  post_by_season, post_summary, post_context = (
    postseason_module.postseason_money_edge(
      panel,
      post_games,
      schedule_split,
      ccg_history,
      season,
      reg_mismatch_summary=upset_summary,
    )
  )
  cfp_rounds = postseason_module.cfp_round_breakdown(panel, post_games)
  ratio_frame = postseason_module.matchup_budget_ratios(
    panel,
    games_by_season.get(season, pd.DataFrame()),
    post_games.get(season),
    season,
  )

  bracket_chart = plots.cfp_bracket_chart(
    bracket_field, cfp_first_round, bracket_history, bracket_summary, season
  )
  if bracket_chart:
    figures.append(bracket_chart)

  post_chart = plots.postseason_money_edge_chart(
    post_context,
    wall_plot,
    season,
    includes_ccg=bool(wall_summary.get('includes_ccg')),
  )
  if post_chart:
    figures.append(post_chart)

  parity_chart = plots.cfp_rounds_and_bowl_parity_chart(
    cfp_rounds, ratio_frame, season
  )
  if parity_chart:
    figures.append(parity_chart)

  cfp_top12 = pd.DataFrame()
  cur_ranks = rankings.get(season)
  reg_end = (
    trends_module.regular_season_weeks(games_by_season[season])
    if season in games_by_season
    else 0
  )
  cur_poll_week = (
    int(cur_ranks['week'].dropna().iloc[0])
    if cur_ranks is not None
    and not cur_ranks.empty
    and 'week' in cur_ranks.columns
    and cur_ranks['week'].notna().any()
    else 0
  )
  is_final_poll = bool(reg_end and cur_poll_week >= reg_end + 2)
  if cur_ranks is not None and not cur_ranks.empty:
    priced = merged[
      ['school', 'conference', 'football_expenses', 'point_margin_per_game']
    ].copy()
    priced['budget_rank'] = priced['football_expenses'].rank(
      ascending=False, method='min'
    )
    top = cur_ranks[
      cur_ranks['cfp_rank'] <= postseason_module.CFP_FIELD_SIZE
    ].merge(priced, on='school', how='left', suffixes=('', '_m'))
    cfp_top12 = top.sort_values('cfp_rank').reset_index(drop=True)

  bowl_left_out, bowl_mismatches, bowl_slate_summary = (
    postseason_module.bowl_selection_audit(
      merged,
      games_by_season.get(season, pd.DataFrame()),
      post_games.get(season),
      cur_ranks,
    )
  )
  if not bowl_mismatches.empty:
    bowl_mismatches.to_csv(
      config.PROCESSED_DIR / f'bowl_mismatches_{season}.csv', index=False
    )
  richest_out, cheapest_in, bowl_counts = postseason_module.bowl_extremes(
    merged,
    games_by_season.get(season, pd.DataFrame()),
    slots_filled=bool(bowl_slate_summary.get('slots_filled')),
  )
  rivalry = (
    postseason_module.rivalry_week_upsets(
      games_by_season.get(season, pd.DataFrame()),
      panel,
      entering_week.get(season),
      season,
      week,
    )
    if week
    else pd.DataFrame()
  )

  changes = postseason_module.load_coaching_changes(season)
  drama = postseason_module.load_postseason_drama(season)
  news_intel = news_source.load_news_intel(season)
  live_bowls, cfp_quarterfinals, live_summary = (
    postseason_module.live_postseason_tracker(
      panel, post_games.get(season), changes, drama, season
    )
  )
  forecast_all = pd.DataFrame()
  if cuts:
    forecast_all, _, _ = trends_module.expectation_vs_reality(
      panel, games_by_season, season, cuts, top_n=len(merged)
    )
  residuals = drivers_module.budget_residuals(panel)
  carousel_table, carousel_summary = (
    postseason_module.coaching_carousel_analysis(
      merged, changes, forecast_all, residuals, season
    )
  )
  if not carousel_table.empty:
    carousel_table.to_csv(
      config.PROCESSED_DIR / f'coaching_carousel_{season}.csv', index=False
    )
  carousel_chart = plots.coaching_carousel_chart(merged, changes, season)
  if carousel_chart:
    figures.append(carousel_chart)
  forecast_chart = plots.forecast_surprises_chart(
    forecast_all, bracket_teams, changes, season
  )
  if forecast_chart:
    figures.append(forecast_chart)

  return {
    'cfp_profile': cfp_profile,
    'cfp_top12': cfp_top12,
    'cfp_is_final': is_final_poll,
    'cfp_wall_summary': wall_summary,
    'cfp_unranked_contenders': unranked_contenders,
    'cfp_ranked_four_loss': ranked_four_loss,
    'cfp_bracket_history': bracket_history,
    'cfp_bracket_field': bracket_field,
    'cfp_first_round': cfp_first_round,
    'cfp_bracket_summary': bracket_summary,
    'cfp_quarterfinals': cfp_quarterfinals,
    'live_bowls': live_bowls,
    'live_postseason_summary': live_summary,
    'postseason_drama': drama,
    'news_intel': news_intel,
    'championship_matchups': matchups,
    'championship_history': ccg_history,
    'postseason_by_season': post_by_season,
    'postseason_summary': post_summary,
    'postseason_context': post_context,
    'cfp_rounds': cfp_rounds,
    'bowl_left_out': bowl_left_out,
    'bowl_mismatches': bowl_mismatches,
    'bowl_slate_summary': bowl_slate_summary,
    'bowl_richest_out': richest_out,
    'bowl_cheapest_in': cheapest_in,
    'bowl_counts': bowl_counts,
    'rivalry_upsets': rivalry,
    'carousel_table': carousel_table,
    'carousel_summary': carousel_summary,
  }


def _dimensions_inputs(
  panel: pd.DataFrame,
  season: int,
  cfp_teams: set[str],
  figures: list[str],
) -> dict[str, object]:
  """Builds NFL Draft, institutional scale and variance-accounting inputs."""
  draft_picks = draft_source.load_draft_picks()
  residuals = drivers_module.budget_residuals(panel)

  draft_table, draft_over, draft_under, reload_frame, draft_summary = (
    dimensions_module.nfl_draft_pipeline(panel, draft_picks, residuals, season)
  )
  if not draft_table.empty:
    draft_table.to_csv(
      config.PROCESSED_DIR / f'nfl_draft_pipeline_{season}.csv', index=False
    )
  draft_chart = plots.nfl_draft_vs_money_chart(
    draft_table, reload_frame, draft_summary, season
  )
  if draft_chart:
    figures.append(draft_chart)

  sector_table, small_campus, inst_summary = (
    dimensions_module.institutional_profile(panel, season)
  )
  if not sector_table.empty:
    sector_table.to_csv(
      config.PROCESSED_DIR / f'institutional_profile_{season}.csv', index=False
    )
  inst_chart = plots.university_dimensions_chart(
    panel, sector_table, cfp_teams, season
  )
  if inst_chart:
    figures.append(inst_chart)

  factors, betas, var_summary = dimensions_module.variance_decomposition(
    panel, draft_picks, season
  )
  if not factors.empty:
    factors.to_csv(
      config.PROCESSED_DIR / f'variance_decomposition_{season}.csv',
      index=False,
    )
  var_chart = plots.what_explains_winning_chart(
    factors, betas, var_summary, season
  )
  if var_chart:
    figures.append(var_chart)

  return {
    'draft_table': draft_table,
    'draft_over': draft_over,
    'draft_under': draft_under,
    'draft_reload': reload_frame,
    'draft_summary': draft_summary,
    'sector_table': sector_table,
    'small_campus': small_campus,
    'inst_summary': inst_summary,
    'variance_factors': factors,
    'variance_betas': betas,
    'variance_summary': var_summary,
  }


def command_report(args: argparse.Namespace) -> int:
  """Generates charts and the markdown report."""
  merged = insights.add_relative_spend(_load_analysis_table(args.season))
  correlations = analyze.correlation_table(merged)
  overlap = analyze.collinearity(merged)
  model = None
  try:
    model = analyze.fit_ols(
      merged, outcome=args.outcome, predictor=args.predictor
    )
  except ValueError as exc:
    logger.error('Regression skipped: %s', exc)

  analyze.write_outputs(merged, correlations, model, args.season)

  # One figure per idea: the four-season panel already shows the current
  # year's spending-vs-margin scatter alongside 2023-25, so a separate
  # single-season revenue-vs-spending duplicate is omitted.
  figures: list[str] = []

  relative_high, relative_low = insights.relative_spend_extremes(
    merged, sorted(config.POWER_CONFERENCES)
  )
  decomposition = insights.spending_decomposition(merged)
  decomposition.to_csv(
    config.PROCESSED_DIR / f'spending_decomposition_{args.season}.csv',
    index=False,
  )
  extras: dict[str, object] = {
    'relative_summary': insights.relative_spend_summary(merged),
    'relative_extremes': (relative_high, relative_low),
    'decomposition': decomposition,
  }

  # Completed prior seasons give the small-sample 2026 numbers context.
  seasons = args.seasons or [args.season - offset for offset in range(4)]
  latest_completed: int | None = None
  try:
    panel = analyze.build_panel(sorted(seasons))
    games_by_season = _load_games(seasons)
    extras.update(_history_inputs(panel, args.season, figures))
    trend_inputs, latest_completed, cuts = _trend_inputs(
      panel, games_by_season, args.season, figures
    )
    extras.update(trend_inputs)
    extras['gameday'] = _gameday_inputs(
      merged,
      panel,
      games_by_season,
      args.season,
      latest_completed,
      figures,
      cuts,
    )
    extras.update(
      _realignment_inputs(panel, games_by_season, args.season, figures)
    )
    post_out = _postseason_inputs(
      merged,
      panel,
      games_by_season,
      seasons,
      args.season,
      latest_completed,
      cuts,
      extras.get('schedule_split'),
      figures,
      upset_summary=(trend_inputs.get('trends') or {}).get('upset_summary'),
    )
    extras['postseason'] = post_out
    bf = post_out.get('cfp_bracket_field')
    cfp_set = (
      set(bf['school'])
      if isinstance(bf, pd.DataFrame) and not bf.empty
      else set()
    )
    extras['dimensions'] = _dimensions_inputs(
      panel, args.season, cfp_set, figures
    )
  except (ValueError, FileNotFoundError) as exc:
    logger.warning('Multi-season section skipped: %s', exc)

  box = plots.conference_money_box(merged, season=args.season)
  if box:
    figures.append(box)

  # Prefer the latest week with completed games, which is what every
  # same-week table uses; ESPN's current week is the *upcoming* one.
  week = latest_completed
  if week is None:
    try:
      week = espn.EspnClient(season=args.season).current_week()
    except espn.EspnError:
      logger.warning('Could not determine the current week')

  text = report_module.build_report(
    merged,
    correlations,
    model,
    analyze.conference_summary(merged),
    args.season,
    week,
    figures,
    figure_prefix='figures/',
    revenue_spending_overlap=overlap,
    **extras,
  )
  path = report_module.write_report(text, args.season)

  removed = _prune_stale_figures(pathlib.Path(p) for p in figures)
  if removed:
    logger.info(
      'Removed %d stale figure(s): %s', len(removed), ', '.join(removed)
    )
  print(f'Report written to {path}')
  return 0


def command_panel(args: argparse.Namespace) -> int:
  """Pools several seasons and tracks the correlation over time."""
  seasons = args.seasons or [args.season - offset for offset in range(3)]
  panel = analyze.build_panel(sorted(seasons))
  by_season = analyze.correlation_by_season(panel)
  if by_season.empty:
    logger.error('No season had enough matched teams for a correlation')
    return 1
  path = config.PROCESSED_DIR / 'correlation_by_season.csv'
  by_season.to_csv(path, index=False)
  figure = plots.money_vs_wins_history(panel)
  print('\nlog10(football revenue) vs win pct, by season:')
  print(by_season.to_string(index=False, float_format=lambda v: f'{v:0.3f}'))
  if figure:
    print(f'\nChart: {figure}')
  return 0


def command_refresh(args: argparse.Namespace) -> int:
  """Refreshes live data from ESPN and rebuilds the report."""
  status = command_fetch(args)
  if status:
    return status
  return command_report(args)


def command_live(args: argparse.Namespace) -> int:
  """Streams a live terminal broadcast console for college football games."""
  return live_module.run_live(args)


def command_all(args: argparse.Namespace) -> int:
  """Runs fetch, money and report in order.

  ``report`` writes every table ``analyze`` does, so running both would
  compute and write the same outputs twice.
  """
  for step in (command_fetch, command_money, command_report):
    status = step(args)
    if status:
      return status
  return 0


def build_parser() -> argparse.ArgumentParser:
  """Builds the argument parser."""
  parser = argparse.ArgumentParser(
    prog='cfbmoney', description=__doc__.splitlines()[0]
  )
  parser.add_argument('--verbose', action='store_true')
  parser.add_argument(
    '--season',
    type=int,
    default=config.DEFAULT_SEASON,
    help='Football season year (default: %(default)s)',
  )
  parser.add_argument(
    '--scope',
    choices=('power', 'fbs'),
    default='fbs',
    help='Which teams to fetch (default: %(default)s)',
  )
  parser.add_argument('--no-cache', action='store_true')
  parser.add_argument(
    '--fresh',
    action='store_true',
    help='Bypass cache to fetch latest scores and stats',
  )
  parser.add_argument(
    '--workers',
    type=int,
    default=8,
    help=(
      'Number of worker threads for parallel fetching (default: %(default)s)'
    ),
  )
  parser.add_argument(
    '--delay',
    type=float,
    default=None,
    help='Seconds to pause between uncached HTTP requests (overrides default)',
  )
  parser.add_argument(
    '--outcome',
    default='win_pct',
    help='Performance column for the regression',
  )
  parser.add_argument(
    '--predictor',
    default='football_revenue',
    help='Money column for the regression',
  )
  parser.add_argument('--no-conference-effects', action='store_true')
  parser.add_argument(
    '--years',
    type=int,
    nargs='+',
    default=None,
    help='EADA report years for the "money" command',
  )
  parser.add_argument(
    '--history',
    type=int,
    default=3,
    help='How many recent EADA years to download (default: %(default)s)',
  )
  parser.add_argument('--all-divisions', action='store_true')
  parser.add_argument(
    '--fbs-only',
    action='store_true',
    help='Restrict EADA export to schools classified FBS in that filing year',
  )
  parser.add_argument(
    '--seasons',
    type=int,
    nargs='+',
    default=None,
    help='Seasons to pool for the "panel" command',
  )

  subparsers = parser.add_subparsers(dest='command', required=True)
  for name, handler, help_text in (
    (
      'fetch',
      command_fetch,
      'Download results, bowls, polls and news from ESPN',
    ),
    (
      'money',
      command_money,
      'Download federal EADA filings and NFL Draft picks',
    ),
    ('draft', command_draft, 'Download nflverse NFL Draft picks by FBS school'),
    ('news', command_news, 'Fetch live ESPN CFB news intel archive'),
    ('analyze', command_analyze, 'Correlations and regression'),
    ('report', command_report, 'Charts and markdown report'),
    ('panel', command_panel, 'Pool seasons and trend the correlation'),
    ('refresh', command_refresh, 'Fetch latest data and rebuild report'),
    ('all', command_all, 'Run the whole pipeline'),
  ):
    subparser = subparsers.add_parser(name, help=help_text)
    subparser.set_defaults(handler=handler)

  live_parser = subparsers.add_parser(
    'live',
    help='Stream a near-realtime Rich terminal broadcast console',
  )
  live_parser.add_argument(
    '--team',
    help='Filter by team name or abbreviation (e.g. Miami, Texas, OSU)',
  )
  live_parser.add_argument(
    '--event',
    help='Explicit ESPN event ID (works for live, scheduled, or past games)',
  )
  live_parser.add_argument(
    '--conference',
    help='Filter by conference name (e.g. SEC, Big Ten, ACC, Big 12)',
  )
  live_parser.add_argument(
    '--date',
    help='ESPN scoreboard date YYYYMMDD or range YYYYMMDD-YYYYMMDD',
  )
  live_parser.add_argument(
    '--cfp',
    action='store_true',
    help='Show College Football Playoff games only',
  )
  live_parser.add_argument(
    '--ranked',
    action='store_true',
    help='Show games featuring a Top-25 ranked team only',
  )
  live_parser.add_argument(
    '--multi',
    action='store_true',
    help='Side-by-side multi-game card grid (up to --max-games)',
  )
  live_parser.add_argument(
    '--max-games',
    type=int,
    default=live_module.MULTI_MAX_GAMES,
    help='Maximum simultaneous games in --multi mode (default: %(default)s)',
  )
  live_parser.add_argument(
    '--cycle',
    type=int,
    default=0,
    help='Auto-rotate featured live games every N seconds (0 = off)',
  )
  live_parser.add_argument(
    '--interval',
    type=int,
    default=live_module.DEFAULT_INTERVAL_SEC,
    help='Polling interval in seconds (default: %(default)s, min: 3)',
  )
  live_parser.add_argument(
    '--no-ticker',
    action='store_true',
    help='Hide the bottom multi-game scoreboard ticker',
  )
  live_parser.add_argument(
    '--once',
    action='store_true',
    help='Render a single snapshot to stdout and exit',
  )
  live_parser.add_argument(
    '--list',
    dest='list_games',
    action='store_true',
    help='List matching games with ESPN event IDs and budget gaps, then exit',
  )
  live_parser.set_defaults(handler=command_live)
  return parser


def _normalize_cli_args(argv: list[str]) -> list[str]:
  """Ensures subcommands following multi-argument options parse cleanly.

  When flags with ``nargs='+'`` (such as ``--seasons`` or ``--years``)
  appear before a subcommand, standard argparse consumes the subcommand
  name into the list of values unless ``--`` separates them.  This
  helper inserts ``--`` before the subcommand if omitted.

  Args:
    argv: Raw argument strings.

  Returns:
    Normalized argument list.
  """
  subcommands = {
    'fetch',
    'money',
    'draft',
    'news',
    'analyze',
    'report',
    'panel',
    'refresh',
    'live',
    'all',
  }
  for i, arg in enumerate(argv):
    if arg in subcommands and i > 0 and argv[i - 1] != '--':
      preceding = argv[:i]
      for flag in ('--seasons', '--years'):
        if flag in preceding:
          flag_idx = preceding.index(flag)
          if '--' not in preceding[flag_idx:i]:
            return argv[:i] + ['--'] + argv[i:]
  return argv


def main(argv: list[str] | None = None) -> int:
  """CLI entry point.

  Args:
    argv: Optional argument vector.

  Returns:
    Process exit status.
  """
  raw_args = list(argv if argv is not None else sys.argv[1:])
  parser = build_parser()
  args = parser.parse_args(_normalize_cli_args(raw_args))
  _configure_logging(args.verbose)
  try:
    return args.handler(args)
  except (
    FileNotFoundError,
    ValueError,
    espn.EspnError,
    eada.EadaError,
    draft_source.DraftError,
  ) as exc:
    logger.error('%s', exc)
    return 1


if __name__ == '__main__':
  sys.exit(main())
