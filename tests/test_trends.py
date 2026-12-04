"""Tests for the in-season same-week trend analysis."""

from __future__ import annotations

import pandas as pd
import pytest

from cfbmoney import trends


def _panel() -> pd.DataFrame:
  """Two seasons, four FBS teams, two per conference."""
  rows = []
  for season in (2025, 2026):
    for school, conf, money, prior in (
      ('Rich A', 'A', 80e6, 10.0),
      ('Poor A', 'A', 20e6, -10.0),
      ('Rich B', 'B', 60e6, 5.0),
      ('Poor B', 'B', 10e6, -5.0),
    ):
      rows.append(
        {
          'season': season,
          'school': school,
          'conference': conf,
          'football_expenses': money,
          'point_margin_per_game': prior,
        }
      )
  return pd.DataFrame(rows)


def _game(season, week, home, away, home_pts, away_pts, conf):
  """Returns the two long rows for one game."""
  base = {
    'season': season,
    'week': week,
    'completed': True,
    'conference_game': False,
  }
  return [
    {
      **base,
      'school': home,
      'conference': conf[home],
      'opponent': away,
      'points_for': home_pts,
      'points_against': away_pts,
    },
    {
      **base,
      'school': away,
      'conference': conf[away],
      'opponent': home,
      'points_for': away_pts,
      'points_against': home_pts,
    },
  ]


CONF = {'Rich A': 'A', 'Poor A': 'A', 'Rich B': 'B', 'Poor B': 'B'}


def _games(season: int, upset: bool) -> pd.DataFrame:
  """Week 1 non-conference, week 2 conference; optional upset."""
  rows = []
  rows += _game(season, 1, 'Rich A', 'Poor B', 40, 10, CONF)
  if upset:
    rows += _game(season, 1, 'Rich B', 'Poor A', 10, 20, CONF)
  else:
    rows += _game(season, 1, 'Rich B', 'Poor A', 30, 20, CONF)
  rows += _game(season, 2, 'Rich A', 'Poor A', 35, 14, CONF)
  rows += _game(season, 2, 'Rich B', 'Poor B', 21, 17, CONF)
  return pd.DataFrame(rows)


def test_upsets_count_poorer_side_wins_only():
  """Only wins by a team with half the budget or less are upsets."""
  games = {2025: _games(2025, upset=True), 2026: _games(2026, upset=False)}
  summary, details = trends.upsets(_panel(), games, week=2)
  by_season = summary.set_index('season')
  # Mismatches: Rich A-Poor B (8x), Rich B-Poor A (3x), Rich A-Poor A (4x),
  # Rich B-Poor B (6x).
  assert by_season.loc[2025, 'mismatches'] == 4
  assert by_season.loc[2025, 'upsets'] == 1
  assert by_season.loc[2026, 'upsets'] == 0
  assert details.iloc[0]['winner'] == 'Poor A'
  assert details.iloc[0]['ratio'] == pytest.approx(3.0)


def test_upsets_respect_the_week_cutoff():
  """Games after the cutoff week are ignored."""
  games = {2025: _games(2025, upset=False)}
  summary, _ = trends.upsets(_panel(), games, week=1)
  assert summary.iloc[0]['mismatches'] == 2


def test_margin_to_date_excludes_later_weeks():
  """Margin to date averages only games through the cutoff."""
  frame = trends.margin_to_date({2025: _games(2025, upset=False)}, week=1)
  rich_a = frame[frame['school'] == 'Rich A'].iloc[0]
  assert rich_a['fbs_margin'] == pytest.approx(30.0)
  assert rich_a['fbs_games'] == 1


def test_same_week_comparison_and_projection_inputs():
  """Each season is read at the same week, with finals for past years."""
  weekly = pd.DataFrame(
    {
      'season': [2025, 2025, 2025, 2026, 2026],
      'week': [1, 2, 3, 1, 2],
      'r_margin': [0.4, 0.6, 0.45, 0.5, 0.55],
      'conf_share': [0.1, 0.3, 0.6, 0.1, 0.3],
      'richer_win_conf': [0.5, 0.6, 0.62, 0.7, 0.65],
      'conf_games': [2, 10, 30, 3, 12],
    }
  )
  table = trends.same_week_comparison(weekly, 2026, 2).set_index('season')
  assert table.loc[2025, 'r_at_week'] == pytest.approx(0.6)
  assert table.loc[2025, 'r_final'] == pytest.approx(0.45)
  assert pd.isna(table.loc[2026, 'r_final'])


def test_upset_rate_test_flags_large_drops():
  """A big drop against a large pooled baseline is significant."""
  summary = pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'mismatches': [100, 100, 100],
      'upsets': [15, 15, 2],
      'upset_rate': [0.15, 0.15, 0.02],
    }
  )
  result = trends.upset_rate_test(summary, 2026)
  assert result['rate'] == pytest.approx(0.02)
  assert result['past_rate'] == pytest.approx(0.15)
  assert result['p'] < 0.01


def test_contenders_filters_by_losses_and_tracks_survival():
  """Contenders have at most one loss; past contenders are followed up."""
  games = {2025: _games(2025, upset=False), 2026: _games(2026, upset=True)}
  # 2025: Rich A 2-0, Rich B 2-0, Poor A 0-2, Poor B 0-2.
  # 2026: Rich A 2-0, Rich B 1-1, Poor A 1-1, Poor B 0-2.
  summary, details = trends.contenders(
    _panel(), games, season=2026, week=2, min_games=2
  )
  by_season = summary.set_index('season')
  assert by_season.loc[2025, 'contenders'] == 2
  assert by_season.loc[2025, 'survived'] == 2
  assert by_season.loc[2025, 'poorest_contender'] == 'Rich B'
  assert by_season.loc[2026, 'contenders'] == 3
  assert pd.isna(by_season.loc[2026, 'survived'])
  # Only Rich A ($80M) sits in the richest fifth of four budgets.
  assert by_season.loc[2026, 'from_top_fifth'] == 1
  assert list(details['school']) == ['Rich A', 'Rich B', 'Poor A']
  assert details.iloc[0]['budget_rank'] == 1
  assert details.iloc[0]['losses'] == 0


def test_contenders_respect_min_games():
  """Teams that have not played enough are left out entirely."""
  games = {2026: _games(2026, upset=False)}
  summary, details = trends.contenders(
    _panel(), games, season=2026, week=1, min_games=2
  )
  assert summary.empty
  assert details.empty


def test_projection_track_replays_each_week():
  """Each week's projection uses that week's past fade ratio."""
  weekly = pd.DataFrame(
    {
      'season': [2025, 2025, 2025, 2026, 2026, 2026],
      'week': [1, 2, 3, 1, 2, 3],
      'r_margin': [0.4, 0.6, 0.45, 0.5, 0.55, 0.5],
    }
  )
  track = trends.projection_track(weekly, 2026, first_week=2)
  assert list(track['week']) == [2, 3]
  # Week 2: final/at-week ratio = 0.45/0.6 = 0.75; 0.55 * 0.75.
  assert track.iloc[0]['projected_final'] == pytest.approx(0.4125)
  # Week 3: ratio = 1.0.
  assert track.iloc[1]['projected_final'] == pytest.approx(0.5)


def test_late_season_edge_buckets_conference_games_by_stage():
  """Only conference games count and stages are not cumulative."""
  games = {2025: _games(2025, upset=False)}
  edge = trends.late_season_edge(_panel(), games)
  # Week 2 holds the two conference games (both won by the richer side).
  assert list(edge['stage']) == ['Weeks 1-4']
  assert edge.iloc[0]['games'] == 2
  assert edge.iloc[0]['richer_win'] == pytest.approx(1.0)


def test_contender_dropouts_lists_teams_that_lost_contender_status():
  """A team that falls past one loss between weeks is reported."""
  games = {2026: _games(2026, upset=True)}
  # Week 1: Rich B lost to Poor A (1 loss); week 2: Rich B beat Poor B, so
  # nobody drops.  Add a week-3 loss for Rich A to force a dropout.
  extra = pd.DataFrame(_game(2026, 3, 'Rich A', 'Poor B', 10, 20, CONF))
  games[2026] = pd.concat([games[2026], extra], ignore_index=True)
  # Rich A is 2-1 at week 3 (still a contender); give it a second loss.
  extra2 = pd.DataFrame(_game(2026, 3, 'Rich A', 'Poor A', 7, 21, CONF))
  games[2026] = pd.concat([games[2026], extra2], ignore_index=True)
  dropped = trends.contender_dropouts(
    _panel(), games, 2026, week=3, min_games=2
  )
  assert list(dropped['school']) == ['Rich A']
  assert dropped.iloc[0]['record'] == '2-2'


def test_tier_eligibility_uses_same_week_records():
  """Shares are computed per budget fifth with the week cut-off applied."""
  games = {
    2025: _games(2025, upset=False),
    2026: _games(2026, upset=False),
  }
  table = trends.tier_eligibility(_panel(), games, 2026, week=2, wins=2)
  by_tier = table.set_index('tier')
  # Four teams rank into fifths 2-5; only the two rich teams (tiers 4
  # and 5) reach two wins.
  assert by_tier.loc[2, 'completed'] == pytest.approx(0.0)
  assert by_tier.loc[5, 'completed'] == pytest.approx(1.0)
  assert by_tier.loc[5, 'current'] == pytest.approx(1.0)
  assert pd.isna(by_tier.loc[1, 'completed'])


def test_week_cut_handles_int_mapping_and_none():
  """Week cuts accept a single week, a per-season map, or no cut."""
  assert trends.week_cut(None, 2026) is None
  assert trends.week_cut(10, 2026) == 10
  assert trends.week_cut({2025: 13, 2026: 12}, 2025) == 13
  assert trends.week_cut({2026: 12}, 2024) == 0


def test_regular_season_weeks_and_matched_weeks_align_on_games_played():
  """A season with an extra bye week is matched one week later."""
  # 2026 plays in weeks 1-2 (regular length 2).  2025 takes a bye in week 2
  # and plays weeks 1 and 3 (regular length 3), plus a championship in week 4
  # with only 2 of 6 teams (< 40% share).
  six_conf = {f'Team {i}': 'A' for i in range(6)}

  def _round(season: int, week: int, pairs: list[tuple[str, str]]):
    rows = []
    for home, away in pairs:
      rows += _game(season, week, home, away, 28, 14, six_conf)
    return rows

  full = [('Team 0', 'Team 1'), ('Team 2', 'Team 3'), ('Team 4', 'Team 5')]
  g2025 = pd.DataFrame(
    _round(2025, 1, full)
    + _round(2025, 3, full)
    + _round(2025, 4, [('Team 0', 'Team 2')])
  )
  g2026 = pd.DataFrame(
    _round(2026, 1, full)
    + _round(2026, 2, full)
    + _round(2026, 3, [('Team 0', 'Team 2')])
  )
  assert trends.regular_season_weeks(g2025) == 3
  assert trends.regular_season_weeks(g2026) == 2

  clock_2025 = trends.season_clock(g2025)
  assert clock_2025.loc[1] == pytest.approx(1.0)
  assert clock_2025.loc[3] == pytest.approx(2.0)

  games = {2025: g2025, 2026: g2026}
  assert trends.matched_weeks(games, 2026, 2) == {2025: 3, 2026: 2}
  # Past the regular season, championship week lines up with championship week.
  assert trends.matched_weeks(games, 2026, 3) == {2025: 4, 2026: 3}


def test_projected_final_r_and_conf_rate_test():
  """Fade projection applies past ratios; conf rate test uses Fisher exact."""
  comparison = pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'r_at_week': [0.50, 0.50, 0.40],
      'r_final': [0.45, 0.45, float('nan')],
      'richer_win_conf_at_week': [0.64, 0.64, 0.45],
      'conf_games_at_week': [200, 200, 200],
    }
  )
  assert trends.projected_final_r(comparison, 2026) == pytest.approx(0.36)
  test = trends.conf_rate_test(comparison, 2026)
  assert test['rate'] == pytest.approx(0.45)
  assert test['past_rate'] == pytest.approx(0.64)
  assert test['p'] < 0.01

  tiny = comparison.assign(conf_games_at_week=[5, 5, 5])
  assert trends.conf_rate_test(tiny, 2026) == {}


def test_contender_share_test_and_dropouts_since_week():
  """Contender share uses Fisher exact; dropouts honor since_week."""
  summary = pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'contenders': [20, 20, 12],
      'from_top_fifth': [14, 14, 1],
    }
  )
  test = trends.contender_share_test(summary, 2026)
  assert test['rate'] == pytest.approx(1 / 12)
  assert test['past_rate'] == pytest.approx(28 / 40)
  assert test['p'] < 0.01

  games = {2026: _games(2026, upset=True)}
  extra1 = pd.DataFrame(_game(2026, 3, 'Rich A', 'Poor B', 10, 20, CONF))
  extra2 = pd.DataFrame(_game(2026, 4, 'Rich A', 'Poor A', 7, 21, CONF))
  games[2026] = pd.concat([games[2026], extra1, extra2], ignore_index=True)
  dropped = trends.contender_dropouts(
    _panel(), games, 2026, week=4, since_week=2, min_games=2
  )
  assert list(dropped['school']) == ['Rich A']
  assert 'margin_before' in dropped.columns
  assert dropped.iloc[0]['record'] == '2-2'


def test_late_edge_test_pools_early_and_late_games():
  """Late stages are pooled and compared with early stages via Fisher exact."""
  rows = [
    {'season': 2025, 'stage': 'Weeks 1-4', 'richer_win': 0.50, 'games': 100},
    {'season': 2025, 'stage': 'Weeks 5-8', 'richer_win': 0.50, 'games': 100},
    {'season': 2025, 'stage': 'Weeks 9-12', 'richer_win': 0.70, 'games': 100},
    {'season': 2025, 'stage': 'Weeks 13+', 'richer_win': 0.70, 'games': 100},
  ]
  rising = trends.late_edge_test(pd.DataFrame(rows))
  assert rising['gap'] == pytest.approx(0.20)
  assert rising['p'] < 0.01

  flat = pd.DataFrame(rows).assign(richer_win=0.60)
  assert trends.late_edge_test(flat)['p'] > 0.5

  tiny = pd.DataFrame(rows).assign(games=5)
  assert trends.late_edge_test(tiny) == {}


def test_eligibility_race_counts_short_teams_and_conversion():
  """Teams one win short with a game left are counted and tracked to final."""
  g2025 = pd.concat(
    [
      _games(2025, upset=True),
      pd.DataFrame(_game(2025, 3, 'Poor A', 'Poor B', 28, 10, CONF)),
      pd.DataFrame(_game(2025, 3, 'Rich A', 'Rich B', 28, 10, CONF)),
    ],
    ignore_index=True,
  )
  # At week 2 of 2025 (wins=2): Rich A (2-0) eligible; Rich B (1-1) and
  # Poor A (1-1) are 1 win short with week 3 left.  In week 3 Poor A wins
  # (reaches 2) and Rich B loses (stays at 1) -> 50% conversion.
  sched = pd.DataFrame(_game(2026, 3, 'Poor A', 'Poor B', 0, 0, CONF)).assign(
    completed=False, points_for=float('nan'), points_against=float('nan')
  )
  g2026 = pd.concat([_games(2026, upset=True), sched], ignore_index=True)
  games = {2025: g2025, 2026: g2026}
  race = trends.eligibility_race(_panel(), games, 2026, week=2, wins=2)
  assert race['eligible_now'] == 1.0
  assert race['short_now'] == 1.0  # Only Poor A has an unplayed week-3 game.
  assert race['past_short'] == 2.0
  assert race['past_rate'] == pytest.approx(0.5)

  table = trends.tier_eligibility(_panel(), games, 2026, week=2, wins=2)
  assert {'completed_final', 'eligible_now', 'short_now', 'p'} <= set(
    table.columns
  )


def test_scorecard_replays_multiple_weeks():
  """Scorecard emits one row per claim per requested week."""
  weekly = pd.DataFrame(
    {
      'season': [2025, 2025, 2026, 2026],
      'week': [1, 2, 1, 2],
      'teams': [40, 40, 40, 40],
      'r_margin': [0.55, 0.45, 0.50, 0.44],
      'conf_share': [0.2, 0.5, 0.2, 0.5],
      'richer_win_conf': [0.60, 0.62, 0.55, 0.58],
      'conf_games': [30, 60, 30, 60],
      'games_per_team': [1.0, 2.0, 1.0, 2.0],
      'regular_season': [True, True, True, True],
    }
  )
  games = {2025: _games(2025, upset=True), 2026: _games(2026, upset=False)}
  card = trends.scorecard(_panel(), games, weekly, 2026, [1, 2])
  assert set(card['week']) == {1, 2}
  assert {'money_r', 'projected_r', 'conf_rate', 'upset_rate'} <= set(
    card['claim']
  )


def test_countable_bowl_wins_caps_fcs_victories():
  """At most one FCS win counts toward NCAA bowl eligibility."""
  rows = (
    [
      {
        'school': 'Team Six',
        'conference': 'MAC',
        'opponent': 'Other FBS',
        'week': wk,
        'completed': True,
        'points_for': 24.0,
        'points_against': 14.0,
      }
      for wk in range(1, 5)
    ]
    + [
      {
        'school': 'Team Six',
        'conference': 'MAC',
        'opponent': f'FCS {wk}',
        'week': wk,
        'completed': True,
        'points_for': 40.0,
        'points_against': 3.0,
      }
      for wk in (5, 6)
    ]
    + [
      {
        'school': 'Other FBS',
        'conference': 'MAC',
        'opponent': 'Team Six',
        'week': 1,
        'completed': True,
        'points_for': 14.0,
        'points_against': 24.0,
      }
    ]
  )
  played = trends.played_games(pd.DataFrame(rows))
  counts = trends.countable_bowl_wins(played)
  assert counts['Team Six'] == 5
