"""Synthetic unit tests for postseason, CFP, bowl and carousel analysis."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cfbmoney import postseason


def _synthetic_panel() -> pd.DataFrame:
  """Two seasons of 16 mock programs spanning Power 4 and Group of Six."""
  specs = [
    ('Power A', 'SEC', 90e6),
    ('Power B', 'Big Ten', 80e6),
    ('Power C', 'ACC', 70e6),
    ('Power D', 'Big 12', 60e6),
    ('Power E', 'SEC', 55e6),
    ('Power F', 'Big Ten', 50e6),
    ('Power G', 'ACC', 45e6),
    ('Power H', 'Big 12', 40e6),
    ('Small A', 'MAC', 18e6),
    ('Small B', 'MAC', 16e6),
    ('Small C', 'Sun Belt', 14e6),
    ('Small D', 'Sun Belt', 12e6),
    ('Small E', 'Mountain West', 11e6),
    ('Small F', 'Mountain West', 10e6),
    ('Small G', 'Conference USA', 9e6),
    ('Small H', 'Conference USA', 8e6),
  ]
  rows = []
  for season in (2025, 2026):
    for school, conf, spend in specs:
      rows.append(
        {
          'season': season,
          'school': school,
          'conference': conf,
          'football_expenses': spend,
          'point_margin_per_game': 5.0 if 'Power' in school else -2.0,
        }
      )
  return pd.DataFrame(rows)


def _pair_game(
  season: int,
  week: int,
  a: str,
  b: str,
  pa: float,
  pb: float,
  confs: dict[str, str],
  completed: bool = True,
) -> list[dict[str, object]]:
  """Builds the two team-game rows for one matchup."""
  base = {'season': season, 'week': week, 'completed': completed}
  return [
    {
      **base,
      'school': a,
      'conference': confs[a],
      'opponent': b,
      'points_for': pa if completed else np.nan,
      'points_against': pb if completed else np.nan,
    },
    {
      **base,
      'school': b,
      'conference': confs[b],
      'opponent': a,
      'points_for': pb if completed else np.nan,
      'points_against': pa if completed else np.nan,
    },
  ]


def test_cfp_budget_profile_counts_top_fifth_and_g6():
  """Profile reports Top 12 median, top-fifth count, cheapest team and G6."""
  panel = _synthetic_panel()
  ranks = {
    2025: pd.DataFrame(
      {
        'season': 2025,
        'week': 15,
        'cfp_rank': [1, 2, 3, 4],
        'school': ['Power A', 'Power B', 'Power C', 'Small A'],
      }
    ),
    2026: pd.DataFrame(
      {
        'season': 2026,
        'week': 14,
        'cfp_rank': [1, 2, 3, 4],
        'school': ['Power A', 'Power D', 'Power G', 'Power H'],
      }
    ),
  }
  out = postseason.cfp_budget_profile(panel, ranks).set_index('season')
  assert out.loc[2025, 'g6_in_top25'] == 1
  assert out.loc[2025, 'cheapest_top12'] == 'Small A'
  assert out.loc[2026, 'g6_in_top25'] == 0
  assert out.loc[2026, 'cheapest_top12'] == 'Power H'
  assert out.loc[2026, 'top12_median'] == pytest.approx(52.5e6)


def test_cfp_budget_wall_separates_ranked_from_unranked():
  """Ranked contenders spend clearly more than unranked ones with similar wins."""
  panel = _synthetic_panel()
  confs = (
    panel[panel['season'] == 2026].set_index('school')['conference'].to_dict()
  )
  # Build 12-game regular season for 2026: Power A-F go 10-2, Power G-H go 8-4,
  # Small A-D go 10-2, Small E-H go 2-10.
  rows = []
  winners_10 = [
    'Power A',
    'Power B',
    'Power C',
    'Power D',
    'Power E',
    'Power F',
    'Small A',
    'Small B',
    'Small C',
    'Small D',
  ]
  for week in range(1, 13):
    for team in confs:
      if team in winners_10:
        won = week <= 10
      elif team in ('Power G', 'Power H'):
        won = week <= 8
      else:
        won = week <= 2
      rows.append(
        {
          'season': 2026,
          'week': week,
          'completed': True,
          'school': team,
          'conference': confs[team],
          'opponent': 'Small H' if team != 'Small H' else 'Small G',
          'points_for': 35.0 if won else 14.0,
          'points_against': 14.0 if won else 28.0,
        }
      )
  games = {2026: pd.DataFrame(rows)}
  # Rank all 8 Power teams (including 8-4 Power G & H) and zero Small teams.
  ranks = {
    2026: pd.DataFrame(
      {
        'season': 2026,
        'week': 13,
        'cfp_rank': list(range(1, 9)),
        'school': [
          'Power A',
          'Power B',
          'Power C',
          'Power D',
          'Power E',
          'Power F',
          'Power G',
          'Power H',
        ],
      }
    )
  }
  summary, unranked, four_loss, plot_frame = postseason.cfp_budget_wall(
    panel, games, ranks, 2026
  )
  assert summary['ranked_median'] > summary['unranked_median']
  assert summary['mw_p'] < 0.05
  assert len(unranked) == 4
  assert set(four_loss['school']) == {'Power G', 'Power H'}
  assert len(plot_frame) == 12


def test_championship_weekend_tracks_history_and_current_matchups():
  """Computes past CCG richer win rate and current title-game ratios."""
  panel = pd.concat(
    [
      _synthetic_panel(),
      _synthetic_panel().query('season == 2025').assign(season=2024),
    ],
    ignore_index=True,
  )
  confs = (
    panel[panel['season'] == 2026].set_index('school')['conference'].to_dict()
  )
  schools = list(confs)
  games_by_season = {}
  # Regular season = week 1 (all 16 active); week 2 = 3 CCGs (6/16 = 37.5% < 40%).
  for yr, results in (
    (
      2024,
      [
        (('Power A', 'Power E'), True),
        (('Power B', 'Power F'), True),
        (('Small A', 'Small B'), True),
      ],
    ),
    (
      2025,
      [
        (('Power C', 'Power G'), True),
        (('Power D', 'Power H'), True),
        (('Small C', 'Small D'), False),
      ],
    ),
  ):
    rows = []
    for i in range(0, len(schools), 2):
      rows += _pair_game(yr, 1, schools[i], schools[i + 1], 28, 14, confs)
    for pair, rich_won in results:
      pa, pb = (30, 10) if rich_won else (10, 30)
      rows += _pair_game(yr, 2, pair[0], pair[1], pa, pb, confs)
    games_by_season[yr] = pd.DataFrame(rows)

  g26_rows = []
  for i in range(0, len(schools), 2):
    g26_rows += _pair_game(2026, 1, schools[i], schools[i + 1], 28, 14, confs)
  g26_rows += _pair_game(
    2026, 2, 'Power E', 'Power A', 0, 0, confs, completed=False
  )
  games_by_season[2026] = pd.DataFrame(g26_rows)
  ranks = {
    2026: pd.DataFrame({'cfp_rank': [1, 5], 'school': ['Power A', 'Power E']})
  }
  matchups, hist = postseason.championship_weekend(
    panel, games_by_season, ranks, 2026
  )
  assert hist['past_games'] == 6.0
  assert hist['past_wins'] == 5.0
  assert matchups.iloc[0]['richer_team'] == 'Power A'
  assert matchups.iloc[0]['budget_ratio'] == pytest.approx(90e6 / 55e6)


def test_postseason_money_edge_splits_bowls_and_cfp():
  """Splits bowls from CFP rounds and builds the 5-context rate table."""
  panel = _synthetic_panel()
  post = {
    2025: pd.DataFrame(
      [
        {
          'season': 2025,
          'is_cfp': False,
          'winner': 'Power A',
          'loser': 'Power E',
          'margin': 10.0,
        },
        {
          'season': 2025,
          'is_cfp': False,
          'winner': 'Small B',
          'loser': 'Small A',
          'margin': 7.0,
        },
        {
          'season': 2025,
          'is_cfp': True,
          'winner': 'Power A',
          'loser': 'Small A',
          'margin': 21.0,
        },
      ]
    )
  }
  split = pd.DataFrame(
    {
      'season': [2025],
      'nonconf_fbs_games': [100],
      'nonconf_fbs_richer_win': [0.75],
      'conference_games': [200],
      'conference_richer_win': [0.60],
    }
  )
  by_season, summary, context = postseason.postseason_money_edge(
    panel, post, split, {'past_rate': 0.67, 'past_games': 27.0}, season=2026
  )
  assert len(by_season) == 1
  assert summary['bowl_rate'] == pytest.approx(0.5)
  assert summary['cfp_rate'] == pytest.approx(1.0)
  assert summary['cfp_mismatch_wins'] == 1.0
  assert len(context) == 5


def test_bowl_extremes_caps_fcs_wins_and_finds_budget_extremes():
  """Teams with two FCS wins out of six total wins are not bowl eligible."""
  merged = pd.DataFrame(
    {
      'school': ['Rich Miss', 'Two FCS', 'Cheap In', 'Pending Five'],
      'conference': ['SEC', 'MAC', 'Sun Belt', 'American'],
      'football_expenses': [80e6, 15e6, 9e6, np.nan],
      'wins': [5, 6, 6, 5],
      'losses': [7, 6, 6, 6],
      'point_margin_per_game': [-2.0, 1.0, 4.0, 0.0],
    }
  )
  rows = []
  # Rich Miss: 5 FBS wins
  for wk in range(1, 6):
    rows.append(
      {
        'week': wk,
        'completed': True,
        'school': 'Rich Miss',
        'conference': 'SEC',
        'opponent': 'Cheap In',
        'points_for': 28.0,
        'points_against': 14.0,
      }
    )
  # Two FCS: 4 FBS wins + 2 FCS wins = 6 raw, 5 countable (ineligible!)
  for wk in range(1, 5):
    rows.append(
      {
        'week': wk,
        'completed': True,
        'school': 'Two FCS',
        'conference': 'MAC',
        'opponent': 'Rich Miss',
        'points_for': 28.0,
        'points_against': 14.0,
      }
    )
  for wk in (5, 6):
    rows.append(
      {
        'week': wk,
        'completed': True,
        'school': 'Two FCS',
        'conference': 'MAC',
        'opponent': f'FCS Squad {wk}',
        'points_for': 40.0,
        'points_against': 7.0,
      }
    )
  # Cheap In: 6 FBS wins (eligible!)
  for wk in range(1, 7):
    rows.append(
      {
        'week': wk,
        'completed': True,
        'school': 'Cheap In',
        'conference': 'Sun Belt',
        'opponent': 'Rich Miss',
        'points_for': 24.0,
        'points_against': 17.0,
      }
    )
  # Pending Five: 5 wins + 1 scheduled week-8 game (past regular week 6)
  for wk in range(1, 6):
    rows.append(
      {
        'week': wk,
        'completed': True,
        'school': 'Pending Five',
        'conference': 'American',
        'opponent': 'Rich Miss',
        'points_for': 24.0,
        'points_against': 21.0,
      }
    )
  rows.append(
    {
      'week': 8,
      'completed': False,
      'school': 'Pending Five',
      'conference': 'American',
      'opponent': 'Rich Miss',
      'points_for': np.nan,
      'points_against': np.nan,
    }
  )
  rich_out, cheap_in, counts = postseason.bowl_extremes(
    merged, pd.DataFrame(rows), top_n=2
  )
  assert counts['eligible_all'] == 1
  assert counts['ineligible_two_fcs'] == 1
  assert counts['pending_five'] == 1
  assert rich_out.iloc[0]['school'] == 'Rich Miss'
  assert cheap_in.iloc[0]['school'] == 'Cheap In'


def test_rivalry_week_upsets_and_coaching_carousel_analysis():
  """Identifies ranked upsets and tests fired coaches against retained ones."""
  panel = _synthetic_panel()
  confs = (
    panel[panel['season'] == 2026].set_index('school')['conference'].to_dict()
  )
  g_w13 = pd.DataFrame(
    _pair_game(2026, 13, 'Power E', 'Power A', 30, 23, confs)
    + _pair_game(2026, 13, 'Power B', 'Power F', 42, 7, confs)
  )
  prev = pd.DataFrame({'cfp_rank': [1, 2], 'school': ['Power A', 'Power B']})
  ups = postseason.rivalry_week_upsets(g_w13, panel, prev, 2026, 13)
  assert len(ups) == 1
  assert ups.iloc[0]['winner'] == 'Power E'
  assert ups.iloc[0]['loser'] == 'Power A'

  merged = panel[panel['season'] == 2026].copy()
  merged['wins'] = [11, 10, 5, 4, 9, 8, 5, 4, 10, 9, 3, 2, 10, 8, 2, 1]
  merged['losses'] = 12 - merged['wins']
  merged['win_pct'] = merged['wins'] / 12.0
  forecast = pd.DataFrame(
    {
      'school': merged['school'],
      'surprise': [
        10,
        8,
        -12,
        -10,
        5,
        4,
        -8,
        -9,
        15,
        6,
        -11,
        -14,
        12,
        3,
        -9,
        -15,
      ],
    }
  )
  residuals = pd.DataFrame(
    {
      'season': 2026,
      'school': merged['school'],
      'residual': [8, 6, -10, -9, 4, 3, -7, -8, 14, 5, -9, -12, 11, 2, -8, -13],
    }
  )
  changes = pd.DataFrame(
    [
      {
        'school': 'Power C',
        'espn_school': 'Power C',
        'outgoing_coach': 'Coach C',
        'departure_type': 'fired',
        'buyout_usd': 50e6,
        'incoming_coach': 'New C',
        'previous_role': 'DC',
      },
      {
        'school': 'Power D',
        'espn_school': 'Power D',
        'outgoing_coach': 'Coach D',
        'departure_type': 'fired',
        'buyout_usd': 20e6,
        'incoming_coach': 'New D',
        'previous_role': 'HC',
      },
      {
        'school': 'Small G',
        'espn_school': 'Small G',
        'outgoing_coach': 'Coach G',
        'departure_type': 'fired',
        'buyout_usd': np.nan,
        'incoming_coach': '',
        'previous_role': '',
      },
      {
        'school': 'Small H',
        'espn_school': 'Small H',
        'outgoing_coach': 'Coach H',
        'departure_type': 'resigned',
        'buyout_usd': np.nan,
        'incoming_coach': '',
        'previous_role': '',
      },
      {
        'school': 'Small A',
        'espn_school': 'Small A',
        'outgoing_coach': 'Coach A',
        'departure_type': 'poached',
        'buyout_usd': np.nan,
        'incoming_coach': '',
        'previous_role': 'Hired by Power D',
      },
    ]
  )
  table, summary = postseason.coaching_carousel_analysis(
    merged, changes, forecast, residuals, 2026
  )
  assert len(table) == 5
  assert summary['dismissed_n'] == 4.0
  assert summary['poached_n'] == 1.0
  assert summary['p4_buyout_total'] == pytest.approx(70e6)
  assert summary['forecast_dismissed_med'] < summary['forecast_retained_med']
  assert summary['forecast_p'] < 0.05
