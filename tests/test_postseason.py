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


def test_championship_weekend_completed_tracks_results_and_pooled_rate():
  """Completed title games populate winner, score, richer_won and pooled rate."""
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
  g24, g25, g26 = [], [], []
  for i in range(0, len(schools), 2):
    g24 += _pair_game(2024, 1, schools[i], schools[i + 1], 28, 14, confs)
    g25 += _pair_game(2025, 1, schools[i], schools[i + 1], 28, 14, confs)
    g26 += _pair_game(2026, 1, schools[i], schools[i + 1], 28, 14, confs)
  # 3 CCGs per past season (6/16 = 37.5% < 40%): 5 richer wins of 6
  for pair, rw in (
    (('Power A', 'Power E'), True),
    (('Power B', 'Power F'), True),
    (('Power C', 'Power G'), True),
  ):
    pa, pb = (30, 10) if rw else (10, 30)
    g24 += _pair_game(2024, 2, pair[0], pair[1], pa, pb, confs)
  for pair, rw in (
    (('Power D', 'Power H'), True),
    (('Small A', 'Small B'), True),
    (('Small C', 'Small D'), False),
  ):
    pa, pb = (30, 10) if rw else (10, 30)
    g25 += _pair_game(2025, 2, pair[0], pair[1], pa, pb, confs)
  # 2026: 2 completed CCGs — 1 richer win, 1 one-score upset by poorer team
  g26 += _pair_game(2026, 2, 'Power A', 'Power E', 34, 17, confs)
  g26 += _pair_game(2026, 2, 'Power C', 'Power G', 31, 34, confs)
  ranks = {
    2026: pd.DataFrame(
      {
        'cfp_rank': [1, 3, 6, 7],
        'school': ['Power A', 'Power E', 'Power C', 'Power G'],
      }
    )
  }
  matchups, hist = postseason.championship_weekend(
    panel,
    {2024: pd.DataFrame(g24), 2025: pd.DataFrame(g25), 2026: pd.DataFrame(g26)},
    ranks,
    2026,
  )
  assert len(matchups) == 2
  assert bool(matchups['completed'].all())
  assert hist['current_games'] == 2.0
  assert hist['current_wins'] == 1.0
  assert hist['current_one_score'] == 1.0
  assert hist['pooled_games'] == 8.0
  assert hist['pooled_wins'] == 6.0
  acc_row = matchups[matchups['conference'] == 'ACC'].iloc[0]
  assert acc_row['winner'] == 'Power G'
  assert acc_row['score'] == '34-31'
  assert bool(acc_row['richer_won']) is False


def test_cfp_budget_wall_cuts_games_at_poll_week_and_tags_autobids():
  """Final poll (week = reg_end + 2) counts championship games and tags auto-bid."""
  panel = _synthetic_panel()
  confs = (
    panel[panel['season'] == 2026].set_index('school')['conference'].to_dict()
  )
  rows = []
  # 8-week regular season + week 9 CCG for Small A (wins 9th game!)
  for wk in range(1, 9):
    for team in confs:
      won = team.startswith('Power') or team in (
        'Small A',
        'Small B',
        'Small C',
      )
      rows.append(
        {
          'season': 2026,
          'week': wk,
          'completed': True,
          'school': team,
          'conference': confs[team],
          'opponent': 'Small H' if team != 'Small H' else 'Small G',
          'points_for': 35.0 if won else 10.0,
          'points_against': 14.0 if won else 28.0,
        }
      )
  rows += _pair_game(2026, 9, 'Small A', 'Small B', 28, 17, confs)
  # Final Selection Sunday poll is week 10 (reg_end + 2): Small A unranked
  ranks = {
    2026: pd.DataFrame(
      {
        'season': 2026,
        'week': 10,
        'cfp_rank': list(range(1, 9)),
        'school': [f'Power {c}' for c in 'ABCDEFGH'],
      }
    )
  }
  summary, _, _, plot_df = postseason.cfp_budget_wall(
    panel,
    {2026: pd.DataFrame(rows)},
    ranks,
    2026,
    bracket_teams={'Power A', 'Power B', 'Small A'},
  )
  assert summary['includes_ccg'] == 1.0
  small_a = plot_df[plot_df['school'] == 'Small A'].iloc[0]
  assert small_a['wins'] == 9
  assert bool(small_a['is_autobid']) is True
  power_c = plot_df[plot_df['school'] == 'Power C'].iloc[0]
  assert bool(power_c['is_displaced']) is True


def test_postseason_money_edge_round_breakdown_and_bowl_mismatch_collapse():
  """Tests CFP round breakdown, completed-only filtering and 2x bowl Fisher test."""
  panel = _synthetic_panel()
  post_rows = []
  # 6 completed 2x+ non-playoff bowl mismatches where richer wins only 2 of 6
  for i in range(6):
    rich_won = i < 2
    post_rows.append(
      {
        'season': 2025,
        'bowl_name': f'Bowl {i}',
        'is_cfp': False,
        'completed': True,
        'winner': 'Power A' if rich_won else 'Small H',
        'loser': 'Small H' if rich_won else 'Power A',
        'margin': 7.0,
      }
    )
  # 5 completed CFP First Round games (4 richer wins) + 1 Quarterfinal
  for i in range(5):
    rich_won = i < 4
    post_rows.append(
      {
        'season': 2025,
        'bowl_name': 'College Football Playoff First Round Game',
        'cfp_round': 'First Round',
        'is_cfp': True,
        'completed': True,
        'winner': 'Power A' if rich_won else 'Small A',
        'loser': 'Small A' if rich_won else 'Power A',
        'margin': 18.0,
      }
    )
  post_rows.append(
    {
      'season': 2025,
      'bowl_name': 'CFP Quarterfinal at Peach Bowl',
      'cfp_round': 'Quarterfinal',
      'is_cfp': True,
      'completed': True,
      'winner': 'Power B',
      'loser': 'Power A',
      'margin': 6.0,
    }
  )
  # Scheduled 2026 game must be ignored by historical stats
  post_2026 = pd.DataFrame(
    [
      {
        'season': 2026,
        'bowl_name': 'Future Bowl',
        'is_cfp': False,
        'completed': False,
        'team_a': 'Power A',
        'team_b': 'Small A',
        'winner': '',
        'loser': '',
        'margin': np.nan,
      }
    ]
  )
  split = pd.DataFrame(
    {
      'season': [2025],
      'nonconf_fbs_games': [100],
      'nonconf_fbs_richer_win': [0.75],
      'conference_games': [200],
      'conference_richer_win': [0.60],
    }
  )
  reg_mis = pd.DataFrame(
    {
      'season': [2025],
      'mismatches': [200],
      'upsets': [30],
      'upset_rate': [0.15],
    }
  )
  post_map = {2025: pd.DataFrame(post_rows), 2026: post_2026}
  by_s, summary, context = postseason.postseason_money_edge(
    panel, post_map, split, season=2026, reg_mismatch_summary=reg_mis
  )
  assert list(by_s['season']) == [2025]
  assert summary['bowl_mismatch_games'] == 6.0
  assert summary['bowl_mismatch_wins'] == 2.0
  assert summary['bowl_vs_reg_mismatch_p'] < 0.05
  assert summary['cfp_first_round_games'] == 5.0
  assert 'Bowls (2x+ gap)' in set(context['context'])
  assert 'CFP First Round' in set(context['context'])

  rounds = postseason.cfp_round_breakdown(panel, post_map).set_index('round')
  assert rounds.loc['First Round', 'games'] == 5
  assert rounds.loc['First Round', 'richer_wins'] == 4
  assert rounds.loc['Quarterfinal', 'richer_wins'] == 0


def test_cfp_bracket_analysis_and_bowl_selection_audit():
  """Bracket analysis captures auto-bid swap; bowl audit catches absent teams."""
  panel = _synthetic_panel()
  merged = panel[panel['season'] == 2026].copy()
  merged['wins'] = [12, 11, 11, 10, 10, 10, 10, 9, 11, 8, 7, 6, 3, 2, 2, 1]
  merged['losses'] = 12 - merged['wins']
  # Poll Top 12 includes all 8 Power + Small B/C/D/E (Small A unranked!)
  ranks = {
    2026: pd.DataFrame(
      {
        'season': 2026,
        'week': 15,
        'cfp_rank': list(range(1, 13)),
        'school': [
          'Power A',
          'Power B',
          'Power C',
          'Power D',
          'Power E',
          'Power F',
          'Power G',
          'Power H',
          'Small B',
          'Small C',
          'Small D',
          'Small E',
        ],
      }
    )
  }
  # Bracket has 4 byes (#1-#4) + 4 first-round games (Small A is #12 auto-bid
  # displacing Small E!) + 1 scheduled bowl (Small C vs Small D; Power H & Small B absent)
  post_26 = pd.DataFrame(
    [
      {
        'season': 2026,
        'date': '2026-12-31',
        'bowl_name': 'CFP Quarterfinal 1',
        'is_cfp': True,
        'cfp_round': 'Quarterfinal',
        'completed': False,
        'team_a': 'Power A',
        'team_b': 'TBD',
        'seed_a': 1.0,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-31',
        'bowl_name': 'CFP Quarterfinal 2',
        'is_cfp': True,
        'cfp_round': 'Quarterfinal',
        'completed': False,
        'team_a': 'Power B',
        'team_b': 'TBD',
        'seed_a': 2.0,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2027-01-01',
        'bowl_name': 'CFP Quarterfinal 3',
        'is_cfp': True,
        'cfp_round': 'Quarterfinal',
        'completed': False,
        'team_a': 'Power C',
        'team_b': 'TBD',
        'seed_a': 3.0,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2027-01-01',
        'bowl_name': 'CFP Quarterfinal 4',
        'is_cfp': True,
        'cfp_round': 'Quarterfinal',
        'completed': False,
        'team_a': 'Power D',
        'team_b': 'TBD',
        'seed_a': 4.0,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-19',
        'bowl_name': 'CFP First Round Game',
        'is_cfp': True,
        'cfp_round': 'First Round',
        'completed': False,
        'team_a': 'Power E',
        'team_b': 'Small A',
        'seed_a': 5.0,
        'seed_b': 12.0,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-19',
        'bowl_name': 'CFP First Round Game',
        'is_cfp': True,
        'cfp_round': 'First Round',
        'completed': False,
        'team_a': 'Power F',
        'team_b': 'Small D',
        'seed_a': 6.0,
        'seed_b': 11.0,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-19',
        'bowl_name': 'CFP First Round Game',
        'is_cfp': True,
        'cfp_round': 'First Round',
        'completed': False,
        'team_a': 'Power G',
        'team_b': 'Small C',
        'seed_a': 7.0,
        'seed_b': 10.0,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-20',
        'bowl_name': 'CFP First Round Game',
        'is_cfp': True,
        'cfp_round': 'First Round',
        'completed': False,
        'team_a': 'Small B',
        'team_b': 'Power H',
        'seed_a': 8.0,
        'seed_b': 9.0,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
      {
        'season': 2026,
        'date': '2026-12-22',
        'bowl_name': 'Test Bowl',
        'is_cfp': False,
        'cfp_round': '',
        'completed': False,
        'team_a': 'Small E',
        'team_b': 'Small F',
        'seed_a': np.nan,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
    ]
  )
  hist, field, r1, summary = postseason.cfp_bracket_analysis(
    panel, merged, ranks, {2026: post_26}, 2026
  )
  assert len(field) == 12
  assert len(r1) == 4
  assert summary['autobid_schools'] == ['Small A']
  assert summary['displaced_schools'] == ['Small E']
  assert hist.iloc[0]['autobid_in'] == 'Small A'
  # Seed #8 Small B ($16M) vs #9 Power H ($40M) -> visitor richer!
  m89 = r1[r1['higher_seed'] == 8].iloc[0]
  assert bool(m89['higher_is_richer']) is False

  # Build synthetic game log giving Small G 6 FBS wins (eligible, absent from post_26)
  confs = merged.set_index('school')['conference'].to_dict()
  g_rows = []
  for wk in range(1, 7):
    g_rows += _pair_game(2026, wk, 'Small G', 'Small H', 28, 14, confs)
  left_out, mismatches, slate = postseason.bowl_selection_audit(
    merged, pd.DataFrame(g_rows), post_26, ranks[2026]
  )
  assert list(left_out['school']) == ['Small G']
  assert len(mismatches) == 1
  assert slate['bowl_games'] == 1.0
  assert slate['cfp_teams'] == 12.0

  ratios = postseason.matchup_budget_ratios(
    panel, pd.DataFrame(g_rows), post_26, 2026
  )
  assert set(ratios['setting']) == {
    'Conference play',
    'CFP First Round',
    'Non-playoff bowls',
  }
  assert len(ratios[ratios['setting'] == 'CFP First Round']) == 4
  assert len(ratios[ratios['setting'] == 'Non-playoff bowls']) == 1


def test_live_postseason_tracker_records_cfp_bowls_and_disruptions():
  panel = _synthetic_panel()
  post = pd.DataFrame(
    [
      {
        'season': 2026,
        'date': '2026-12-19',
        'bowl_name': 'College Football Playoff First Round Game',
        'is_cfp': True,
        'cfp_round': 'First Round',
        'completed': True,
        'team_a': 'Power A',
        'team_b': 'Small A',
        'seed_a': 5.0,
        'seed_b': 12.0,
        'score_a': 44.0,
        'score_b': 18.0,
        'winner': 'Power A',
        'loser': 'Small A',
      },
      {
        'season': 2026,
        'date': '2026-12-18',
        'bowl_name': 'Test Bowl',
        'is_cfp': False,
        'cfp_round': '',
        'completed': True,
        'team_a': 'Power B',
        'team_b': 'Small B',
        'seed_a': np.nan,
        'seed_b': np.nan,
        'score_a': 35.0,
        'score_b': 20.0,
        'winner': 'Power B',
        'loser': 'Small B',
      },
      {
        'season': 2026,
        'date': '2027-01-01',
        'bowl_name': 'College Football Playoff Quarterfinal at the Rose Bowl',
        'is_cfp': True,
        'cfp_round': 'Quarterfinal',
        'completed': False,
        'team_a': 'Power D',
        'team_b': 'TBD',
        'seed_a': 4.0,
        'seed_b': np.nan,
        'score_a': np.nan,
        'score_b': np.nan,
        'winner': '',
        'loser': '',
      },
    ]
  )
  changes = pd.DataFrame(
    [{'espn_school': 'Power D', 'departure_type': 'poached'}]
  )
  drama = pd.DataFrame([{'espn_school': 'Power D', 'category': 'coaching_cfp'}])
  bowls, qf, summary = postseason.live_postseason_tracker(
    panel, post, changes, drama, 2026
  )
  assert len(bowls) == 1
  assert len(qf) == 1
  assert qf.iloc[0]['team_b'] == 'Power A'
  assert 'interim CFP coach' in qf.iloc[0]['note']
  assert summary['cfp_played'] == 1
  assert summary['cfp_mismatch_wins'] == 1
  assert summary['bowls_richer_wins'] == 1


def test_eastern_date_handles_utc_midnight_rollover():
  assert postseason._eastern_date('2026-12-31T00:30Z') == '2026-12-30'
  assert postseason._eastern_date('2027-01-02T01:00Z') == '2027-01-01'
  assert postseason._eastern_date('2026-12-19') == '2026-12-19'
