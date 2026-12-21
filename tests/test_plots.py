"""Tests for chart generation.

These do not inspect pixels; they check that figures are actually
written, that reference programs get labelled, and that the axis
conventions the charts rely on are not silently broken.
"""

from __future__ import annotations

import matplotlib
import numpy as np
import pandas as pd
import pytest

matplotlib.use('Agg')

import matplotlib.pyplot as plt  # noqa: E402

from cfbmoney import config  # noqa: E402
from cfbmoney import plots  # noqa: E402


@pytest.fixture
def frame() -> pd.DataFrame:
  """Builds a small but realistic cross-section.

  Returns:
    pd.DataFrame: Synthetic single-season analysis table.
  """
  rng = np.random.default_rng(0)
  schools = [*config.REFERENCE_PROGRAMS, 'Tiny State', 'Middling Tech']
  spend = np.linspace(5e6, 1.2e8, len(schools))
  return pd.DataFrame(
    {
      'school': schools,
      'conference': ['Big Ten'] * len(schools),
      'football_expenses': spend,
      'football_revenue': spend * 1.4,
      'point_margin_per_game': np.log10(spend) * 6
      - 45
      + rng.normal(0, 1, len(schools)),
      'win_pct': np.linspace(0.1, 0.9, len(schools)),
      'season': 2026,
    }
  )


@pytest.fixture(autouse=True)
def _figures_dir(tmp_path, monkeypatch):
  """Redirects figure output into a temporary directory."""
  monkeypatch.setattr(config, 'FIGURES_DIR', tmp_path)
  return tmp_path


def test_scatter_writes_a_file(frame, _figures_dir):
  """The main scatter renders and returns its path."""
  path = plots.scatter_money_vs_performance(
    frame, 'football_expenses', 'point_margin_per_game', 2026
  )
  assert path is not None
  assert (
    _figures_dir / 'football_expenses_vs_point_margin_per_game_2026.png'
  ).exists()


def test_reference_programs_are_always_labelled(frame):
  """Named programs stay on the chart even if they are not outliers."""
  figure, axes = plt.subplots()
  labelled = plots._annotate_points(
    axes, frame, 'football_expenses', 'point_margin_per_game', scale_x=1e6
  )
  plt.close(figure)
  for school in config.REFERENCE_PROGRAMS:
    assert school in labelled


def test_explicit_annotation_list_is_respected(frame):
  """Passing schools explicitly overrides the automatic choice."""
  figure, axes = plt.subplots()
  labelled = plots._annotate_points(
    axes,
    frame,
    'football_expenses',
    'point_margin_per_game',
    annotate=['Tiny State'],
    scale_x=1e6,
  )
  plt.close(figure)
  assert labelled == ['Tiny State']


def test_annotation_survives_missing_values(frame):
  """Rows with NaN on either axis cannot crash the labeller."""
  frame = frame.copy()
  frame.loc[0, 'football_expenses'] = np.nan
  figure, axes = plt.subplots()
  labelled = plots._annotate_points(
    axes, frame, 'football_expenses', 'point_margin_per_game', scale_x=1e6
  )
  plt.close(figure)
  assert frame.loc[0, 'school'] not in labelled


def _with_popular(frame: pd.DataFrame, crowded: bool) -> pd.DataFrame:
  """Adds one popular program, alone or buried in a cluster.

  The anchor sits in the upper-middle of the frame so the added school
  is never one of the automatic extremes; it must earn its label as a
  second-tier program.
  """
  anchor = frame.iloc[len(frame) * 3 // 4]
  rows = [
    {
      **anchor.to_dict(),
      'school': 'Clemson',
      'football_expenses': anchor['football_expenses'] * 1.02,
    }
  ]
  if crowded:
    for i in range(12):
      rows.append(
        {
          **anchor.to_dict(),
          'school': f'Neighbour {i}',
          'football_expenses': anchor['football_expenses']
          * (1.02 + 0.004 * (i - 6)),
          'point_margin_per_game': anchor['point_margin_per_game']
          + 0.15 * (i - 6),
        }
      )
  return pd.concat([frame, pd.DataFrame(rows)], ignore_index=True)


def _annotate_on_scatter(data: pd.DataFrame, size: tuple) -> list[str]:
  """Draws the points, then labels them, as the real charts do."""
  figure, axes = plt.subplots(figsize=size)
  axes.scatter(data['football_expenses'] / 1e6, data['point_margin_per_game'])
  axes.set_xscale('log')
  labelled = plots._annotate_points(
    axes, data, 'football_expenses', 'point_margin_per_game', scale_x=1e6
  )
  plt.close(figure)
  return labelled


def test_popular_programs_labelled_only_when_there_is_room(frame):
  """A second-tier school is labelled in open space but not in a crowd."""
  roomy = _annotate_on_scatter(_with_popular(frame, crowded=False), (10, 7))
  assert 'Clemson' in roomy
  crowded = _annotate_on_scatter(_with_popular(frame, crowded=True), (4, 3))
  assert 'Clemson' not in crowded


def test_popular_programs_skipped_when_max_optional_is_zero(frame):
  """Dense small multiples can switch extras off entirely."""
  figure, axes = plt.subplots()
  labelled = plots._annotate_points(
    axes,
    _with_popular(frame, crowded=False),
    'football_expenses',
    'point_margin_per_game',
    annotate=['Tiny State'],
    scale_x=1e6,
    max_optional=0,
  )
  plt.close(figure)
  assert labelled == ['Tiny State']


def test_explicit_list_still_adds_headline_programs_when_room(frame):
  """Hand-picked charts pick up headline schools as fit-only extras."""
  data = _with_popular(frame, crowded=False)
  figure, axes = plt.subplots(figsize=(10, 7))
  axes.scatter(data['football_expenses'] / 1e6, data['point_margin_per_game'])
  axes.set_xscale('log')
  labelled = plots._annotate_points(
    axes,
    data,
    'football_expenses',
    'point_margin_per_game',
    annotate=['Tiny State'],
    scale_x=1e6,
  )
  plt.close(figure)
  assert labelled[0] == 'Tiny State'
  assert any(s in labelled for s in config.REFERENCE_PROGRAMS)


def test_trend_helper_expects_log_inputs():
  """Guards the bug where raw percentages blew the axis up to 1e41.

  ``_trend_with_projection`` plots ``10 ** x`` because every money chart
  uses a log axis.  Any caller passing linear values must draw its own
  fit instead.
  """
  figure, axes = plt.subplots()
  log_x = np.log10(np.array([10.0, 20.0, 40.0, 80.0]))
  plots._trend_with_projection(
    axes, log_x, np.array([1.0, 2.0, 3.0, 4.0]), False
  )
  line = axes.get_lines()[0]
  # Plotted back in linear space, so within the original 10-80 range.
  assert line.get_xdata().max() <= 80.0 + 1e-9
  plt.close(figure)


def test_multi_season_scatter_covers_each_season(_figures_dir):
  """One panel per season is produced from a panel frame."""
  rows = []
  for season in (2023, 2024, 2025, 2026):
    for index, school in enumerate(config.REFERENCE_PROGRAMS):
      rows.append(
        {
          'school': school,
          'season': season,
          'conference': 'Big Ten',
          'football_expenses': 1e7 * (index + 1),
          'point_margin_per_game': index - 3.0,
        }
      )
  path = plots.multi_season_scatter(
    pd.DataFrame(rows), 'football_expenses', 'point_margin_per_game'
  )
  assert path is not None


def test_diaspora_chart_skips_when_money_is_missing(_figures_dir):
  """Schools with no post-move filing must not produce an empty chart."""
  diaspora = pd.DataFrame(
    {
      'school': ['A', 'B'],
      'role': ['joined', 'joined'],
      'football_revenue_pct_change': [np.nan, np.nan],
    }
  )
  assert plots.pac12_diaspora_chart(diaspora) is None


def test_realignment_scatter_needs_enough_points(_figures_dir):
  """Two schools are not a trend."""
  changes = pd.DataFrame(
    {
      'school': ['A', 'B'],
      'football_revenue_pct_change': [1.0, 2.0],
      'point_margin_per_game_change': [1.0, 2.0],
    }
  )
  assert plots.realignment_scatter(changes) is None


def test_annotate_points_reserves_slots_for_extremes():
  """A tight label cap still labels the top outlier alongside headlines."""
  rows = [
    {
      'school': school,
      'football_expenses': 2e7 + i * 5e6,
      'point_margin_per_game': float(i - 5),
    }
    for i, school in enumerate(config.HEADLINE_PROGRAMS)
  ]
  rows.append(
    {
      'school': 'Outlier U',
      'football_expenses': 3e7,
      'point_margin_per_game': 45.0,
    }
  )
  data = pd.DataFrame(rows)
  figure, axes = plt.subplots(figsize=(10, 7))
  axes.scatter(data['football_expenses'] / 1e6, data['point_margin_per_game'])
  axes.set_xscale('log')
  labelled = plots._annotate_points(
    axes,
    data,
    'football_expenses',
    'point_margin_per_game',
    scale_x=1e6,
    max_labels=10,
    max_optional=0,
  )
  plt.close(figure)
  assert 'Outlier U' in labelled


def test_season_trajectory_uses_games_played_when_present(_figures_dir):
  """Trajectory chart aligns on games_per_team and falls back to week."""
  weekly = pd.DataFrame(
    {
      'season': [2025, 2025, 2025, 2026, 2026],
      'week': [1, 2, 3, 1, 2],
      'r_margin': [0.5, 0.6, 0.45, 0.45, 0.42],
      'richer_win_conf': [0.6, 0.62, 0.61, 0.55, 0.58],
      'conf_games': [5, 30, 60, 5, 30],
      'games_per_team': [1.0, 1.5, 2.0, 1.0, 2.0],
    }
  )
  assert plots._trajectory_axis(weekly)[0] == 'games_per_team'
  assert plots._trajectory_axis(weekly.drop(columns='games_per_team'))[0] == (
    'week'
  )
  path = plots.season_trajectory_chart(weekly, 2026)
  assert path is not None and (_figures_dir / 'season_trajectory.png').exists()


def test_late_edge_title_follows_the_fisher_test():
  """Flat seasons say flat; a real rise or drop switches the title."""
  base = pd.DataFrame(
    [
      {'season': 2025, 'stage': 'Weeks 1-4', 'richer_win': 0.55, 'games': 100},
      {'season': 2025, 'stage': 'Weeks 5-8', 'richer_win': 0.55, 'games': 100},
      {'season': 2025, 'stage': 'Weeks 9-12', 'richer_win': 0.56, 'games': 100},
      {'season': 2025, 'stage': 'Weeks 13+', 'richer_win': 0.56, 'games': 100},
    ]
  )
  assert 'No November surge' in plots._late_edge_title(base, 2026)
  rising = base.copy()
  rising.loc[
    rising['stage'].isin(['Weeks 9-12', 'Weeks 13+']), 'richer_win'
  ] = 0.75
  assert 'grows' in plots._late_edge_title(rising, 2026)


def test_pythagorean_chart_renders_unbeaten_and_winless_teams(_figures_dir):
  """Points at 0% and 100% render cleanly inside padded bounds."""
  teams = pd.DataFrame(
    {
      'school': ['Unbeaten U', 'Winless U', 'Mid U'],
      'conference': ['Big 12', 'MAC', 'ACC'],
      'pythagorean_pct': [0.85, 0.15, 0.50],
      'win_pct': [1.0, 0.0, 0.50],
      'luck_wins': [1.5, -1.5, 0.0],
    }
  )
  path = plots.pythagorean_chart(teams, 2026)
  assert path is not None and (_figures_dir / 'pythagorean_2026.png').exists()


def test_postseason_and_coaching_carousel_charts_render(_figures_dir):
  """Both new postseason and coaching-carousel charts write non-empty PNGs."""
  context = pd.DataFrame(
    {
      'context': ['Non-conf FBS', 'CFP Playoff', 'Non-playoff bowls'],
      'rate': [0.75, 0.64, 0.52],
      'games': [600, 25, 100],
    }
  )
  wall = pd.DataFrame(
    {
      'school': ['Rich 1', 'Rich 2', 'Mid 1', 'Small 1', 'Small 2'],
      'football_expenses': [80e6, 70e6, 40e6, 15e6, 10e6],
      'wins': [11, 8, 11, 10, 10],
      'cfp_rank': [1, 18, 7, float('nan'), float('nan')],
      'in_top12': [True, False, True, False, False],
      'in_top25': [True, True, True, False, False],
    }
  )
  p1 = plots.postseason_money_edge_chart(context, wall, 2026)
  assert (
    p1 is not None and (_figures_dir / 'postseason_money_edge.png').exists()
  )
  assert (
    plots.postseason_money_edge_chart(pd.DataFrame(), pd.DataFrame(), 2026)
    is None
  )

  frame = pd.DataFrame(
    {
      'school': [f'School {i}' for i in range(8)],
      'head_coach_pay': [12e6, 10e6, 8e6, 6e6, 3e6, 1.5e6, 1.0e6, 0.7e6],
      'point_margin_per_game': [20.0, -2.0, 12.0, -5.0, 4.0, 15.0, -8.0, -12.0],
    }
  )
  changes = pd.DataFrame(
    {
      'espn_school': ['School 1', 'School 3', 'School 5'],
      'departure_type': ['fired', 'fired', 'poached'],
    }
  )
  p2 = plots.coaching_carousel_chart(frame, changes, 2026)
  assert (
    p2 is not None and (_figures_dir / 'coaching_carousel_2026.png').exists()
  )
  assert plots.coaching_carousel_chart(frame.head(2), changes, 2026) is None


def test_cfp_bracket_chart_and_autobid_wall_render(_figures_dir):
  """CFP bracket figure and auto-bid wall scatter render cleanly."""
  field = pd.DataFrame(
    [
      {
        'seed': 1,
        'school': 'Seed 1',
        'record': '12-1',
        'football_expenses': 71.1e6,
        'budget_rank': 11.0,
        'role': 'First-round bye',
        'is_autobid': False,
      },
      {
        'seed': 5,
        'school': 'Seed 5',
        'record': '10-3',
        'football_expenses': 70.4e6,
        'budget_rank': 13.0,
        'role': 'First-round host',
        'is_autobid': False,
      },
      {
        'seed': 8,
        'school': 'Seed 8',
        'record': '10-2',
        'football_expenses': 44.6e6,
        'budget_rank': 39.0,
        'role': 'First-round host',
        'is_autobid': False,
      },
      {
        'seed': 9,
        'school': 'Seed 9',
        'record': '11-2',
        'football_expenses': 50.2e6,
        'budget_rank': 29.0,
        'role': 'First-round visitor',
        'is_autobid': False,
      },
      {
        'seed': 12,
        'school': 'AutoBid 12',
        'record': '11-2',
        'football_expenses': 25.8e6,
        'budget_rank': 70.0,
        'role': 'First-round visitor',
        'is_autobid': True,
      },
    ]
  )
  r1 = pd.DataFrame(
    [
      {
        'higher_seed': 5,
        'higher_team': 'Seed 5',
        'higher_spend': 70.4e6,
        'lower_seed': 12,
        'lower_team': 'AutoBid 12',
        'lower_spend': 25.8e6,
        'budget_ratio': 2.73,
      },
      {
        'higher_seed': 8,
        'higher_team': 'Seed 8',
        'higher_spend': 44.6e6,
        'lower_seed': 9,
        'lower_team': 'Seed 9',
        'lower_spend': 50.2e6,
        'budget_ratio': 1.13,
      },
    ]
  )
  hist = pd.DataFrame(
    {
      'season': [2025, 2026],
      'bracket_n': [12, 12],
      'bracket_median': [61.3e6, 50.6e6],
    }
  )
  summary = {
    'q80': 50.4e6,
    'bracket_median': 50.6e6,
    'bracket_top_fifth': 6,
    'bracket_n': 12,
  }
  path = plots.cfp_bracket_chart(field, r1, hist, summary, 2026)
  assert path is not None and (_figures_dir / 'cfp_bracket_2026.png').exists()
  assert (
    plots.cfp_bracket_chart(pd.DataFrame(), r1, hist, summary, 2026) is None
  )

  wall = pd.DataFrame(
    {
      'school': ['Seed 1', 'AutoBid 12', 'Displaced 12', 'Unranked G6'],
      'football_expenses': [71e6, 25.8e6, 74e6, 15e6],
      'wins': [12, 11, 9, 11],
      'cfp_rank': [1, float('nan'), 12, float('nan')],
      'in_top12': [True, False, True, False],
      'in_top25': [True, False, True, False],
      'in_bracket': [True, True, False, False],
      'is_autobid': [False, True, False, False],
      'is_displaced': [False, False, True, False],
    }
  )
  wpath = plots.postseason_money_edge_chart(None, wall, 2026, includes_ccg=True)
  assert (
    wpath is not None and (_figures_dir / 'postseason_money_edge.png').exists()
  )


def test_forecast_surprises_and_bowl_parity_charts_render(_figures_dir):
  """Preseason forecast scatter and CFP-round/bowl-parity figure render."""
  forecast = pd.DataFrame(
    {
      'school': [f'Team {i}' for i in range(12)],
      'expected': [-8, -5, -2, 0, 2, 4, 6, 8, 10, 12, 14, 16],
      'fbs_margin': [-18, 12, -10, 8, 22, -12, 15, 25, 4, 18, -5, 26],
      'surprise': [-10, 17, -8, 8, 20, -16, 9, 17, -6, 6, -19, 10],
      'football_expenses': [
        15e6,
        20e6,
        50e6,
        35e6,
        40e6,
        80e6,
        55e6,
        70e6,
        60e6,
        65e6,
        75e6,
        90e6,
      ],
    }
  )
  changes = pd.DataFrame(
    {
      'espn_school': ['Team 5', 'Team 10'],
      'departure_type': ['fired', 'fired'],
    }
  )
  fp = plots.forecast_surprises_chart(
    forecast, {'Team 4', 'Team 7', 'Team 11'}, changes, 2026
  )
  assert (
    fp is not None and (_figures_dir / 'forecast_surprises_2026.png').exists()
  )
  assert (
    plots.forecast_surprises_chart(forecast.head(3), set(), None, 2026) is None
  )

  rounds = pd.DataFrame(
    [
      {
        'round': 'First Round',
        'games': 8,
        'richer_wins': 7,
        'richer_rate': 0.875,
        'median_ratio': 1.61,
      },
      {
        'round': 'National Championship',
        'games': 3,
        'richer_wins': 0,
        'richer_rate': 0.0,
        'median_ratio': 1.05,
      },
    ]
  )
  ratios = pd.DataFrame(
    [
      {'setting': 'Non-conf FBS', 'ratio': 2.5},
      {'setting': 'Non-conf FBS', 'ratio': 1.8},
      {'setting': 'CFP First Round', 'ratio': 2.7},
      {'setting': 'CFP First Round', 'ratio': 1.2},
      {'setting': 'Non-playoff bowls', 'ratio': 1.3},
      {'setting': 'Non-playoff bowls', 'ratio': 1.4},
      {'setting': 'Conference play', 'ratio': 1.2},
      {'setting': 'Conference play', 'ratio': 1.1},
    ]
  )
  pp = plots.cfp_rounds_and_bowl_parity_chart(rounds, ratios, 2026)
  assert (
    pp is not None
    and (_figures_dir / 'cfp_rounds_and_bowl_parity.png').exists()
  )
  assert (
    plots.cfp_rounds_and_bowl_parity_chart(pd.DataFrame(), pd.DataFrame(), 2026)
    is None
  )


def test_dimension_synthesis_charts_render(_figures_dir):
  """NFL Draft, university scale and variance synthesis charts write PNGs."""
  team_tbl = pd.DataFrame(
    {
      'school': [f'Team {i}' for i in range(14)],
      'football_expenses': [10e6 + i * 6e6 for i in range(14)],
      'picks_3yr': [0, 1, 2, 1, 3, 4, 2, 5, 6, 8, 12, 14, 18, 22],
      'draft_resid': [(-1) ** i * 0.4 for i in range(14)],
      'point_margin_per_game': [float(i - 6) * 2.5 for i in range(14)],
    }
  )
  reload_df = pd.DataFrame(
    {
      'is_top_fifth': [True, True, True, False, False, False],
      'margin_delta': [-1.0, 2.0, -3.0, -8.0, -11.0, -6.0],
    }
  )
  p1 = plots.nfl_draft_vs_money_chart(
    team_tbl, reload_df, {'r_spend_draft_3yr': 0.76, 'reload_p': 0.07}, 2026
  )
  assert p1 is not None and (_figures_dir / 'nfl_draft_vs_money.png').exists()

  panel = pd.DataFrame(
    {
      'season': [2026] * 14,
      'school': [f'Team {i}' for i in range(14)],
      'conference': ['SEC'] * 8 + ['MAC'] * 6,
      'sector': (
        ['Public, 4-year or above'] * 10
        + ['Private nonprofit, 4-year or above'] * 4
      ),
      'undergrad_enrollment': [
        35_000,
        28_000,
        42_000,
        22_000,
        30_000,
        18_000,
        24_000,
        16_000,
        12_000,
        20_000,
        8_500,
        6_000,
        9_500,
        7_200,
      ],
      'football_expenses': [12e6 + i * 6e6 for i in range(14)],
      'football_net': [25e6 if i < 6 else 0.0 for i in range(14)],
    }
  )
  p2 = plots.university_dimensions_chart(
    panel, pd.DataFrame(), {'Team 10', 'Team 11'}, 2026
  )
  assert (
    p2 is not None and (_figures_dir / 'university_dimensions.png').exists()
  )

  factors = pd.DataFrame(
    [
      {
        'dimension': 'Football budget (log $)',
        'stage': 'preseason',
        'solo_r2': 0.21,
        'delta_over_budget_tier': 0.0,
      },
      {
        'dimension': 'Prior-season margin',
        'stage': 'preseason',
        'solo_r2': 0.30,
        'delta_over_budget_tier': 0.12,
      },
      {
        'dimension': 'QB passer rating (in-season)',
        'stage': 'in_season',
        'solo_r2': 0.56,
        'delta_over_budget_tier': 0.36,
      },
    ]
  )
  betas = pd.DataFrame(
    [
      {
        'model': 'preseason',
        'feature': 'log_spend',
        'label': 'Football budget',
        'beta': 0.55,
        'ci95': 0.25,
      },
      {
        'model': 'preseason',
        'feature': 'prior_margin',
        'label': 'Prior margin',
        'beta': 0.41,
        'ci95': 0.12,
      },
      {
        'model': 'full_season',
        'feature': 'log_spend',
        'label': 'Football budget',
        'beta': 0.23,
        'ci95': 0.18,
      },
      {
        'model': 'full_season',
        'feature': 'prior_margin',
        'label': 'Prior margin',
        'beta': 0.26,
        'ci95': 0.08,
      },
      {
        'model': 'full_season',
        'feature': 'passer_rating',
        'label': 'QB passer rating',
        'beta': 0.51,
        'ci95': 0.07,
      },
    ]
  )
  p3 = plots.what_explains_winning_chart(
    factors,
    betas,
    {
      'n': 260,
      'first_season': 2024,
      'last_season': 2025,
      'preseason_r2': 0.367,
      'full_r2': 0.742,
      'unexplained_r2': 0.258,
    },
    2026,
  )
  assert (
    p3 is not None and (_figures_dir / 'what_explains_winning.png').exists()
  )
