"""Tests for the markdown report renderer."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cfbmoney import report


@pytest.fixture
def merged() -> pd.DataFrame:
  """Builds a minimal analysis table.

  Returns:
    pd.DataFrame: Synthetic merged frame.
  """
  return pd.DataFrame(
    {
      'school': ['Rich U', 'Poor U'],
      'conference': ['SEC', 'MAC'],
      'football_revenue': [1.5e8, 1.2e7],
      'football_expenses': [9.0e7, 9.0e6],
      'dept_total_revenue': [2.5e8, 4.0e7],
      'wins': [3, 0],
      'losses': [0, 3],
      'win_pct': [1.0, 0.0],
      'points_per_game': [45.0, 12.0],
      'point_margin_per_game': [25.0, -20.0],
      'games_played': [3, 3],
      'money_report_year': [2025, 2025],
    }
  )


def test_report_has_a_title_and_sample_size_warning(merged):
  """An in-progress season must be flagged loudly at the top."""
  text = report.build_report(
    merged, pd.DataFrame(), None, pd.DataFrame(), 2026, 3
  )
  assert text.startswith('# Money vs winning')
  assert '[!WARNING]' in text
  assert 'week 3' in text


def test_report_notes_the_finance_lag(merged):
  """Readers must be told the money is two years older than the games."""
  text = report.build_report(
    merged, pd.DataFrame(), None, pd.DataFrame(), 2026, 3
  )
  assert '[!NOTE]' in text
  assert '2025 filings' in text or 'report year' in text.lower()


def test_realignment_section_marks_unfiled_money():
  """Movers without a post-move filing say so instead of showing 0%."""
  changes = pd.DataFrame(
    {
      'school': ['Mover', 'Recent Mover'],
      'move': ['Pac-12 to Big Ten', 'Mountain West to Pac-12'],
      'move_season': [2024, 2026],
      'tier_change': ['lateral', 'lateral'],
      'football_revenue_pct_change': [12.5, np.nan],
      'point_margin_per_game_change': [3.0, -1.0],
    }
  )
  lines = report._realignment_section(changes, pd.DataFrame())
  text = '\n'.join(lines)
  assert '+12.5%' in text
  assert 'not yet filed' in text
  assert '2 schools changed conference' in text


def test_realignment_section_contrasts_leavers_and_stayers():
  """The headline Pac-12 comparison is spelled out for the reader."""
  changes = pd.DataFrame(
    {
      'school': ['Leaver', 'Stayer'],
      'move': ['Pac-12 to Big Ten', 'Pac-12 (stayed)'],
      'move_season': [2024, 2024],
      'tier_change': ['lateral', 'stranded'],
      'football_revenue_pct_change': [20.0, -30.0],
      'point_margin_per_game_change': [1.0, -2.0],
    }
  )
  diaspora = changes.copy()
  diaspora['role'] = ['left', 'stayed']
  diaspora['football_revenue_before'] = [1.0e8, 5.0e7]
  diaspora['football_revenue_after'] = [1.2e8, 3.5e7]
  text = '\n'.join(report._realignment_section(changes, diaspora))
  assert '+20.0%' in text
  assert '-30.0%' in text
  assert 'stayed behind' in text


def test_empty_realignment_degrades_gracefully():
  """No detected moves is a valid state, not a crash."""
  lines = report._realignment_section(pd.DataFrame(), pd.DataFrame())
  assert 'No conference changes' in '\n'.join(lines)


def test_figures_are_embedded_with_relative_paths(merged):
  """GitHub needs paths relative to the markdown file, not absolute."""
  text = report.build_report(
    merged,
    pd.DataFrame(),
    None,
    pd.DataFrame(),
    2026,
    3,
    figures=['/abs/path/reports/figures/chart.png'],
    figure_prefix='figures/',
  )
  assert '](figures/chart.png)' in text
  assert '/abs/path' not in text


def test_markdown_tables_are_well_formed(merged):
  """Every table row must have the same column count as its header."""
  text = report.build_report(
    merged, pd.DataFrame(), None, pd.DataFrame(), 2026, 3
  )
  header_columns = None
  for line in text.splitlines():
    stripped = line.strip()
    if not stripped.startswith('|'):
      header_columns = None
      continue
    count = stripped.count('|')
    if header_columns is None:
      header_columns = count
    else:
      assert count == header_columns, f'ragged table row: {stripped}'


def test_nil_revshare_section_renders_cap_and_disclaimer(merged):
  """NIL section documents the House cap and undisclosed school splits."""
  lines = report._nil_revshare_section(merged, pd.DataFrame())
  text = '\n'.join(lines)
  assert 'House v. NCAA' in text
  assert 'Revenue-share cap' in text
  assert 'not disclosed' in text


def test_realignment_section_includes_financial_mechanics():
  """Realignment section includes settlement, media deals, and travel costs."""
  changes = pd.DataFrame(
    {
      'school': ['Oregon'],
      'move': ['Pac-12 to Big Ten'],
      'move_season': [2024],
      'football_revenue_pct_change': [9.5],
      'point_margin_per_game_change': [-13.2],
    }
  )
  diaspora = pd.DataFrame(
    {
      'school': ['Oregon', 'Washington State'],
      'role': ['left', 'stayed'],
      'football_revenue_before': [1.09e8, 5.7e7],
      'football_revenue_after': [1.19e8, 3.8e7],
      'football_revenue_pct_change': [9.5, -31.9],
      'point_margin_per_game_change': [-13.2, -7.1],
    }
  )
  lines = report._realignment_section(changes, diaspora)
  text = '\n'.join(lines)
  assert 'WSU/OSU Settlement' in text
  assert '$65M Withheld' in text
  assert 'B1G Media Deal' in text
  assert 'Increased Travel Costs' in text
  assert 'research_notes_2026.md' not in text


def test_key_findings_are_computed_from_inputs():
  """Findings quote the numbers they are given, not canned text."""
  split = pd.DataFrame(
    {
      'season': [2025, 2026],
      'nonconf_fbs_richer_win': [0.75, 0.8],
      'conference_richer_win': [0.6, 0.55],
    }
  )
  lines = report._key_findings(
    pd.DataFrame(),
    pd.DataFrame(),
    split,
    {'r_within': 0.31},
    None,
    None,
    None,
    2026,
  )
  text = '\n'.join(lines)
  assert '## Summary' in text
  assert '75.0%' in text
  assert '60.0%' in text
  assert '+0.31' in text


def test_key_findings_empty_without_inputs():
  """No inputs means no findings section rather than filler."""
  assert (
    report._key_findings(
      pd.DataFrame(), pd.DataFrame(), None, None, None, None, None, 2026
    )
    == []
  )


def test_correlation_matrix_has_one_row_per_metric():
  """The compact matrix collapses metric/outcome pairs into rows."""
  correlations = pd.DataFrame(
    {
      'money_metric': ['football_expenses'] * 2 + ['football_revenue'] * 2,
      'performance_metric': ['point_margin_per_game', 'win_pct'] * 2,
      'n': [100] * 4,
      'pearson_r': [0.6, 0.5, 0.55, 0.45],
      'pearson_p': [0.0001] * 4,
    }
  )
  text = '\n'.join(report._correlation_matrix(correlations))
  assert text.count('| Football expenses |') == 1
  assert text.count('| Football revenue |') == 1
  assert '+0.60***' in text


def test_figures_are_inlined_and_leftovers_kept(merged):
  """Known figures sit in their section; unknown ones are not dropped."""
  text = report.build_report(
    merged,
    pd.DataFrame(),
    None,
    pd.DataFrame(),
    2026,
    3,
    figures=['/x/revenue_vs_spending_2026.png', '/x/mystery.png'],
    figure_prefix='figures/',
    revenue_spending_overlap=0.9,
  )
  spending = text.index('## Spending versus revenue')
  assert text.index('revenue_vs_spending_2026.png') > spending
  assert '## Other figures' in text
  assert 'figures/mystery.png' in text


def test_report_is_organised_into_numbered_parts(merged):
  """Parts get a contents entry and sections are nested beneath them."""
  markers = pd.DataFrame(
    {
      'stat': ['passer_rating'],
      'label': ['Passer rating (offense)'],
      'n': [300],
      'r_margin': [0.7],
      'r_money': [0.3],
    }
  )
  text = report.build_report(
    merged,
    pd.DataFrame(),
    None,
    pd.DataFrame(),
    2026,
    3,
    revenue_spending_overlap=0.9,
    drivers={'markers': markers},
  )
  assert '## Contents' in text
  assert '(#2-what-separates-good-teams-from-bad)' in text
  assert '## 2. What separates good teams from bad' in text
  assert '### On-field markers of a good team' in text
  assert '**Quarterback play is the clearest on-field marker.**' in text
  assert text.index('## Summary') < text.index('## Contents')


def test_slug_matches_github_anchors():
  """Anchors drop punctuation and hyphenate spaces."""
  assert report._slug('1. Does money buy wins?') == '1-does-money-buy-wins'
  assert (
    report._slug('4. Roster economics: NIL and revenue sharing')
    == '4-roster-economics-nil-and-revenue-sharing'
  )


def test_evidence_grades_and_p_number_precision():
  """Evidence grades follow config cut-offs; p-values never round onto them."""
  assert report._evidence(0.005) == 'clear'
  assert report._evidence(0.05) == 'suggestive'
  assert report._evidence(0.15) == 'noise'
  assert report._evidence(None) == 'noise'
  assert report._p_number(0.097) == '0.097'
  assert report._p_number(0.25) == '0.25'
  assert report._fmt_p(0.002) == '<0.01'
  assert report._p_text(0.002) == 'p < 0.01'
  assert 'p = <' not in report._p_text(0.0001)


def test_projection_track_lines_report_stability():
  """A tight track says it held; a loose one says it moved."""
  steady = pd.DataFrame(
    {
      'week': [4, 5, 6],
      'r_at_week': [0.6, 0.55, 0.5],
      'projected_final': [0.42, 0.40, 0.41],
    }
  )
  text = '\n'.join(report._projection_track_lines(steady, 2026))
  assert '| Week | 4 | 5 | 6 |' in text
  assert '**The projection has held.**' in text
  loose = steady.assign(projected_final=[0.50, 0.40, 0.30])
  assert 'has moved' in '\n'.join(report._projection_track_lines(loose, 2026))
  assert report._projection_track_lines(steady.head(2), 2026) == []


def _edge(late_rate: float) -> pd.DataFrame:
  rows = []
  for season in (2024, 2025):
    for stage, rate in (
      ('Weeks 1-4', 0.60),
      ('Weeks 5-8', 0.60),
      ('Weeks 9-12', late_rate),
      ('Weeks 13+', late_rate),
    ):
      rows.append(
        {'season': season, 'stage': stage, 'richer_win': rate, 'games': 100}
      )
  rows.append(
    {'season': 2026, 'stage': 'Weeks 1-4', 'richer_win': 0.55, 'games': 40}
  )
  return pd.DataFrame(rows)


def test_late_edge_lines_verdict_follows_the_test():
  """Flat, rising and falling late-season rates get computed verdicts."""
  flat = '\n'.join(report._late_edge_lines(_edge(0.61), 2026))
  assert '| 2026 (in progress) | 55.0% (40) | - | - | - |' in flat
  assert '**No November surge.**' in flat
  assert '**Yes.**' in '\n'.join(report._late_edge_lines(_edge(0.75), 2026))
  assert '**No, the reverse.**' in '\n'.join(
    report._late_edge_lines(_edge(0.45), 2026)
  )


def test_eligibility_lines_quote_the_table_and_race():
  """The eligibility table, race bullet and Bonferroni test come from inputs."""
  table = pd.DataFrame(
    {
      'tier': [1, 2, 3, 4, 5],
      'completed': [0.40, 0.42, 0.46, 0.62, 0.80],
      'completed_final': [0.50, 0.52, 0.54, 0.67, 0.82],
      'current': [0.30, 0.63, 0.63, 0.67, 0.81],
      'eligible_now': [8, 17, 17, 18, 22],
      'short_now': [4, 2, 3, 4, 2],
      'teams_now': [27, 27, 27, 27, 27],
      'teams': [80, 78, 79, 78, 79],
      'p': [0.35, 0.08, 0.12, 0.80, 1.0],
    }
  )
  race = {
    'eligible_now': 82.0,
    'short_now': 15.0,
    'teams_now': 135.0,
    'past_short': 60.0,
    'past_rate': 0.417,
  }
  text = '\n'.join(
    report._eligibility_lines(table, 2026, 12, race=race, games=11.0)
  )
  assert 'after 11 games' in text
  assert '| 5 (richest) | 80.0% | 82.0% | 81.0% (22 of 27) | 2 |' in text
  assert '82 of 135 teams are eligible and 15 are one win short' in text
  assert '41.7%' in text
  assert '**No fifth is clearly off its usual share.**' in text
  # With a strong p in tier 2, Bonferroni clears the suggestive bar.
  strong = '\n'.join(
    report._eligibility_lines(
      table.assign(p=[0.5, 0.001, 0.5, 0.5, 0.5]), 2026, 12
    )
  )
  assert '**The second fifth is ahead of its usual share**' in strong
  assert report._eligibility_lines(None, 2026, 12) == []


def test_dropout_lines_list_each_team():
  """Dropouts are named with their new record and old margin."""
  dropouts = pd.DataFrame(
    {
      'school': ['Team Alpha', 'Team Beta'],
      'conference': ['Conf A', 'Conf B'],
      'football_expenses': [4.3e7, 1.8e7],
      'margin_before': [8.1, 7.5],
      'record': ['7-2', '7-2'],
    }
  )
  text = '\n'.join(report._dropout_lines(dropouts, 9))
  assert '**Dropped out since week 9:**' in text
  assert 'Team Alpha (7-2, was +8.1/g)' in text
  assert report._dropout_lines(pd.DataFrame(), 9) == []


def _contender_summary(now_top: int = 1, now_total: int = 12) -> pd.DataFrame:
  """Two completed seasons and one in progress."""
  return pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'teams': [130, 130, 130],
      'contenders': [20, 20, now_total],
      'from_top_fifth': [14, 14, now_top],
      'median_budget_contenders': [5e7, 5e7, 4e7],
      'median_budget_others': [2e7, 2e7, 2e7],
      'poorest_contender': ['Small A', 'Small B', 'Small C'],
      'poorest_budget': [1.2e7, 1.1e7, 1.5e7],
      'survived': [15, 17, np.nan],
    }
  )


def test_contender_section_quotes_the_data_and_hides_tautology():
  """The table, Fisher verdict and survival toggle follow the inputs."""
  details = pd.DataFrame(
    {
      'school': ['Rich U', 'Small C'],
      'conference': ['Conf A', 'Conf B'],
      'football_expenses': [8.8e7, 1.5e7],
      'budget_rank': [3, 96],
      'wins': [8, 7],
      'losses': [0, 1],
      'point_margin_per_game': [29.9, 23.1],
    }
  )
  text = '\n'.join(
    report._contender_lines(_contender_summary(), details, 2026, 9)
  )
  assert '## Who is still in the playoff picture' in text
  assert (
    '| 2025 | 20 | 14 | $50.0M | $20.0M | Small B ($11.0M) | 17 of 20 |' in text
  )
  assert '**The 2026 field is cheaper than usual:**' in text
  assert '1 of 12 contenders (8.3%)' in text
  assert 'against 70.0%' in text
  assert '80.0% of same-point contenders' in text
  assert '| Small C | Conf B | $15.0M | 96 | 7-1 | +23.1 |' in text

  # With one week left, survival is dropped as a tautology.
  late = '\n'.join(
    report._contender_lines(
      _contender_summary(now_top=5, now_total=8),
      details,
      2026,
      12,
      weeks_left=1,
    )
  )
  assert 'Finished <= 2 losses' not in late
  assert 'not clearly richer or cheaper than usual' in late


def test_contender_section_absent_without_data():
  """No summary means no section rather than an empty table."""
  assert report._contender_lines(None, None, 2026, 9) == []
  assert report._contender_lines(pd.DataFrame(), None, 2026, 9) == []


def test_key_findings_include_contender_bullet():
  """The summary carries a contender verdict computed from the Fisher test."""
  lines = report._key_findings(
    pd.DataFrame(),
    pd.DataFrame(),
    None,
    None,
    None,
    None,
    None,
    2026,
    trends={'contender_summary': _contender_summary()},
  )
  text = '\n'.join(lines)
  assert '**The playoff field is cheaper than usual.**' in text
  assert '1 of 12 teams' in text
  assert 'Small C ($15.0M) is the cheapest.' in text


def _movers(gaps: list[float]) -> pd.DataFrame:
  """Realignment travel rows with a chosen road-gap profile."""
  n = len(gaps)
  return pd.DataFrame(
    {
      'school': [f'S{i}' for i in range(n)],
      'move': ['Conf A to Conf B'] * n,
      'tz_shift_change': [1.5] * n,
      'mean_tz_shift_before': [0.3] * n,
      'mean_tz_shift_after': [1.8] * n,
      'away_margin_change': [g - 1.0 for g in gaps],
      'home_margin_change': [-1.0] * n,
      'travel_gap_change': gaps,
    }
  )


def test_travel_verdict_follows_the_p_value():
  """A consistent road gap is clear; a noisy one is within noise."""
  by_shift = pd.DataFrame(
    {
      'label': ['same zone'],
      'shift': [0],
      'games': [100],
      'mean_margin': [-2.0],
      'win_rate': [0.45],
    }
  )
  strong = '\n'.join(
    report._travel_section(by_shift, None, _movers([-7.0] * 6 + [-6.0] * 6))
  )
  weak = '\n'.join(
    report._travel_section(by_shift, None, _movers([-20.0, 5.0, 8.0, -9.0]))
  )
  assert '**A road tax:**' in strong
  assert 'clear' in strong
  assert '**No clear road tax:**' in weak
  assert 'within noise' in weak


def test_alignment_note_only_appears_when_weeks_differ():
  """Matched weeks that differ trigger the games-played note; identical ones stay silent."""
  aligned = pd.DataFrame(
    {'season': [2023, 2024, 2025, 2026], 'week': [12, 13, 13, 12]}
  )
  note = '\n'.join(report._alignment_note(aligned, 2026))
  assert '[!NOTE]' in note
  assert 'Week 12 of 2026 is read against week 12 of 2023' in note
  assert 'week 13 of 2024 and 2025' in note

  same = pd.DataFrame({'season': [2024, 2025, 2026], 'week': [5, 5, 5]})
  assert report._alignment_note(same, 2026) == []


def test_scorecard_and_since_lines_quote_inputs_and_verdicts():
  """Scorecard renders week-to-week comparison and computes status verbs."""
  card = pd.DataFrame(
    [
      {
        'week': 10,
        'claim': 'money_r',
        'value': 0.45,
        'baseline': 0.47,
        'low': 0.43,
        'high': 0.50,
        'p': np.nan,
        'n': np.nan,
      },
      {
        'week': 12,
        'claim': 'money_r',
        'value': 0.42,
        'baseline': 0.47,
        'low': 0.43,
        'high': 0.50,
        'p': np.nan,
        'n': np.nan,
      },
      {
        'week': 10,
        'claim': 'projected_r',
        'value': 0.42,
        'baseline': np.nan,
        'low': np.nan,
        'high': np.nan,
        'p': np.nan,
        'n': np.nan,
      },
      {
        'week': 12,
        'claim': 'projected_r',
        'value': 0.40,
        'baseline': np.nan,
        'low': np.nan,
        'high': np.nan,
        'p': np.nan,
        'n': np.nan,
      },
      {
        'week': 10,
        'claim': 'conf_rate',
        'value': 0.54,
        'baseline': 0.61,
        'low': np.nan,
        'high': np.nan,
        'p': 0.03,
        'n': 350,
      },
      {
        'week': 12,
        'claim': 'conf_rate',
        'value': 0.57,
        'baseline': 0.61,
        'low': np.nan,
        'high': np.nan,
        'p': 0.097,
        'n': 490,
      },
    ]
  )
  dropouts = pd.DataFrame({'school': ['Team Alpha'], 'margin_before': [10.0]})
  upsets = pd.DataFrame(
    {
      'season': [2026],
      'week': [12],
      'winner': ['Small U'],
      'loser': ['Giant U'],
    }
  )
  text = '\n'.join(
    report._since_lines(
      {
        'week': 12,
        'since_week': 10,
        'scorecard': card,
        'dropouts': dropouts,
        'upsets': upsets,
      },
      2026,
    )
  )
  assert '**Since week 10**' in text
  assert '| Projected final r | +0.42 | +0.40 | held |' in text
  assert 'suggestive, weakening' in text
  assert 'p = 0.097' in text
  assert '1 team left the one-loss group:** Team Alpha.' in text
  assert '1 new upset in a budget mismatch:** Small U over Giant U.' in text


def test_luck_and_home_lines_use_pooled_tests_and_persistence():
  """Luck and home-field sections grade pooled correlations and persistence."""
  luck_summary = pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'n': [130, 130, 130],
      'r_pythagorean': [0.91, 0.90, 0.89],
      'r_luck_money': [-0.20, -0.22, -0.10],
      'p_luck_money': [0.02, 0.01, 0.25],
    }
  )
  luck_teams = pd.DataFrame(
    {
      'school': ['Lucky U', 'Unlucky U'],
      'conference': ['Conf A', 'Conf B'],
      'football_expenses': [2e7, 5e7],
      'wins': [8, 3],
      'losses': [2, 7],
      'pythagorean_pct': [0.5, 0.6],
      'win_pct': [0.8, 0.3],
      'luck_wins': [3.0, -3.0],
    }
  )
  luck_text = '\n'.join(
    report._luck_lines(
      luck_summary,
      luck_teams,
      2026,
      persistence={'r': 0.04, 'p': 0.45, 'n': 400.0},
    )
  )
  assert 'Money buys no luck' in luck_text
  assert '**Luck does not carry over:**' in luck_text
  assert 'n = 400 completed team-seasons' in luck_text

  home = pd.DataFrame(
    {
      'season': [2024, 2025, 2026],
      'home_games': [600, 600, 500],
      'home_win_rate': [0.6, 0.6, 0.6],
      'home_margin': [5.0, 5.5, 5.2],
      'teams': [130, 130, 130],
      'hfa_mean': [9.5, 10.5, 9.7],
      'r_hfa_money': [0.15, -0.15, -0.05],
      'p_hfa_money': [0.08, 0.08, 0.55],
    }
  )
  home_text = '\n'.join(report._home_lines(home, 2026))
  assert 'unrelated to budget' in home_text
  assert 'sign flipping year to year' in home_text


def test_header_caution_adapts_across_the_season(merged):
  """The warning updates through midpoint, final week and regular-season end."""
  early = report.build_report(
    merged, pd.DataFrame(), None, pd.DataFrame(), 2026, 3
  )
  mid = report.build_report(
    merged, pd.DataFrame(), None, pd.DataFrame(), 2026, 9
  )
  final_week = report._header_caution(2026, 12, 13, '2023-25')
  finished = report._header_caution(2026, 13, 13, '2023-25')
  assert 'until November' in early
  assert 'firming up' in mid
  assert 'One regular-season week remains' in final_week
  assert '(2023-25)' in final_week
  assert 'The regular season is complete' in finished


def test_postseason_and_carousel_report_sections_quote_inputs():
  """CFP, bowls-vs-playoffs, rivalry upsets and carousel sections quote data."""
  post = {
    'cfp_profile': pd.DataFrame(
      {
        'season': [2025, 2026],
        'top12_n': [12, 12],
        'top12_top_fifth': [9, 7],
        'top12_median': [66.5e6, 56.1e6],
        'cheapest_top12': ['Mid A', 'Mid B'],
        'cheapest_top12_budget': [39.7e6, 39.4e6],
        'g6_in_top25': [3, 0],
      }
    ),
    'cfp_top12': pd.DataFrame(
      {
        'cfp_rank': [1],
        'school': ['Power A'],
        'conference': ['SEC'],
        'record': ['11-1'],
        'football_expenses': [71.1e6],
        'budget_rank': [11.0],
        'point_margin_per_game': [30.2],
      }
    ),
    'cfp_wall_summary': {
      'ranked_median': 55.9e6,
      'unranked_median': 14.8e6,
      'mw_p': 1e-6,
      'ols_all_t': 11.8,
      'ols_all_p': 1e-6,
      'ols_p4_p': 0.82,
    },
    'cfp_unranked_contenders': pd.DataFrame(
      {
        'school': ['Small A'],
        'wins': [11],
        'losses': [1],
        'football_expenses': [23.0e6],
      }
    ),
    'cfp_ranked_four_loss': pd.DataFrame(
      {'cfp_rank': [15, 20], 'football_expenses': [70.0e6, 90.0e6]}
    ),
    'championship_matchups': pd.DataFrame(
      {
        'conference': ['ACC'],
        'richer_team': ['Big ACC'],
        'richer_rank': [6.0],
        'richer_record': ['11-1'],
        'richer_spend': [88.0e6],
        'poorer_team': ['Small ACC'],
        'poorer_rank': [7.0],
        'poorer_record': ['11-1'],
        'poorer_spend': [39.0e6],
        'budget_ratio': [2.25],
      }
    ),
    'championship_history': {
      'past_wins': 18.0,
      'past_games': 27.0,
      'past_rate': 18 / 27,
    },
    'postseason_by_season': pd.DataFrame(
      {
        'season': [2025],
        'bowl_games': [33],
        'bowl_richer_wins': [17],
        'bowl_richer_rate': [17 / 33],
        'cfp_games': [11],
        'cfp_richer_wins': [6],
        'cfp_richer_rate': [6 / 11],
      }
    ),
    'postseason_summary': {
      'bowl_games': 103.0,
      'bowl_wins': 54.0,
      'bowl_rate': 54 / 103,
      'bowl_p': 0.69,
      'bowl_vs_conf_p': 0.096,
      'cfp_games': 25.0,
      'cfp_wins': 16.0,
      'cfp_rate': 16 / 25,
      'cfp_p': 0.23,
      'cfp_mismatch_games': 3.0,
      'cfp_mismatch_wins': 3.0,
    },
    'carousel_table': pd.DataFrame(
      [
        {
          'school': 'Big U',
          'outgoing_coach': 'Old Coach',
          'departure_type': 'fired',
          'is_power': True,
          'buyout_usd': 51.0e6,
          'wins': 5,
          'losses': 7,
          'forecast_gap': -11.4,
          'incoming_coach': 'New Coach',
          'previous_role': 'DC',
        },
        {
          'school': 'Small U',
          'outgoing_coach': 'Rising Coach',
          'departure_type': 'poached',
          'is_power': False,
          'buyout_usd': np.nan,
          'wins': 10,
          'losses': 2,
          'forecast_gap': 12.0,
          'incoming_coach': '',
          'previous_role': 'Hired by Big U',
        },
      ]
    ),
    'carousel_summary': {
      'dismissed_n': 14.0,
      'p4_dismissed_n': 7.0,
      'g6_dismissed_n': 7.0,
      'poached_n': 3.0,
      'p4_buyout_total': 123.8e6,
      'below_budget_n': 13.0,
      'below_budget_total': 14.0,
      'forecast_dismissed_med': -8.0,
      'forecast_retained_med': 0.1,
      'forecast_p': 0.0008,
      'residual_dismissed_med': -6.4,
      'residual_retained_med': 0.2,
      'residual_p': 0.0009,
    },
  }
  cfp_text = '\n'.join(report._cfp_section(post, 2026, 13))
  assert 'cheapest Top 12 of 2025-26' in cfp_text
  assert '2025-25' not in cfp_text
  assert '$55.9M' in cfp_text
  assert 'Big ACC' in cfp_text

  bowl_text = '\n'.join(report._postseason_edge_lines(post, 2026))
  assert 'coin flip for money' in bowl_text
  assert '52.4%' in bowl_text
  assert '64.0%' in bowl_text

  carousel_text = '\n'.join(report._carousel_lines(post, 2026))
  assert '$123.8M' in carousel_text
  assert 'Old Coach' in carousel_text
  assert 'New Coach' in carousel_text
  assert 'Rising Coach' in carousel_text

  elig = pd.DataFrame(
    {
      'tier': [1, 5],
      'completed': [0.5, 0.8],
      'completed_final': [0.5, 0.8],
      'current': [0.4, 0.8],
      'eligible_now': [10, 22],
      'short_now': [0, 0],
      'teams_now': [27, 27],
      'p': [0.5, 1.0],
    }
  )
  elig_text = '\n'.join(report._eligibility_lines(elig, 2026, 13, games=12.0))
  assert 'one win short' not in elig_text
  assert '| Tier | Completed seasons | 2026 now |' in elig_text


def test_rivalry_upsets_and_capped_lists():
  assert report._join_capped(['A', 'B', 'C', 'D'], 3) == 'A, B, C and 1 more'
  assert report._join_capped(['A', 'B', 'C'], 3) == 'A, B and C'

  upsets_richer = pd.DataFrame(
    [
      {
        'winner': 'Rich A',
        'winner_rank': 15.0,
        'winner_spend': 70e6,
        'loser': 'Mid B',
        'loser_rank': 9.0,
        'loser_spend': 50e6,
        'score': '35-10',
      },
      {
        'winner': 'Mid C',
        'winner_rank': np.nan,
        'winner_spend': 15e6,
        'loser': 'Big D',
        'loser_rank': 6.0,
        'loser_spend': 60e6,
        'score': '24-21',
      },
    ]
  )
  body = '\n'.join(report._rivalry_upsets_lines(upsets_richer, 13))
  assert '1 of 2 ranked upsets crossed the 2x budget mismatch bar' in body
  since = '\n'.join(
    report._since_lines(
      {'week': 13, 'since_week': 12},
      2026,
      postseason={'rivalry_upsets': upsets_richer},
    )
  )
  assert '(1 a 2x budget mismatch)' in since


def test_week_past_regular_season_header_and_final_cfp_sections():
  """Week 14 avoids 'week 14 of 13', renders final bracket, CCG results & bowls."""
  merged = pd.DataFrame(
    {
      'school': ['Team A', 'Team B'],
      'conference': ['SEC', 'ACC'],
      'games_played': [13, 13],
      'wins': [12, 11],
      'losses': [1, 2],
      'win_pct': [12 / 13, 11 / 13],
      'point_margin_per_game': [20.0, 15.0],
      'football_revenue': [120e6, 90e6],
      'football_expenses': [70e6, 40e6],
      'dept_total_revenue': [200e6, 150e6],
      'money_report_year': [2025, 2025],
    }
  )
  comp = pd.DataFrame(
    {
      'season': [2025, 2026],
      'week': [15, 14],
      'games_per_team': [12.1, 12.1],
      'r_at_week': [0.43, 0.41],
      'r_final': [0.43, np.nan],
      'richer_win_conf_at_week': [0.60, 0.58],
      'conf_games_at_week': [500, 560],
      'richer_win_conf_final': [0.60, np.nan],
    }
  )
  post = {
    'cfp_is_final': True,
    'cfp_profile': pd.DataFrame(
      {
        'season': [2024, 2025, 2026],
        'top12_n': [12, 12, 12],
        'top12_top_fifth': [8, 9, 7],
        'top12_median': [65.8e6, 66.5e6, 66.0e6],
        'cheapest_top12': ['Low A', 'Low B', 'Low C'],
        'cheapest_top12_budget': [25.8e6, 39.7e6, 39.4e6],
        'g6_in_top25': [4, 3, 2],
      }
    ),
    'cfp_top12': pd.DataFrame(
      {
        'cfp_rank': [1],
        'school': ['Team A'],
        'conference': ['SEC'],
        'record': ['12-1'],
        'football_expenses': [70e6],
        'budget_rank': [10.0],
        'point_margin_per_game': [20.0],
      }
    ),
    'cfp_unranked_contenders': pd.DataFrame(
      {
        'school': ['Small X'],
        'wins': [11],
        'losses': [2],
        'football_expenses': [15e6],
      }
    ),
    'cfp_ranked_four_loss': pd.DataFrame(
      {'cfp_rank': [20], 'football_expenses': [60e6]}
    ),
    'cfp_bracket_history': pd.DataFrame(
      {
        'season': [2025, 2026],
        'bracket_n': [12, 12],
        'poll_top12_median': [66.5e6, 56.1e6],
        'bracket_median': [61.3e6, 50.6e6],
        'bracket_top_fifth': [8, 6],
        'cheapest_bracket': ['Small Y', 'Small Z'],
        'cheapest_bracket_budget': [16.9e6, 25.8e6],
        'autobid_in': ['Small Y', 'Small Z'],
        'autobid_out': ['Rich Y', 'Rich Z'],
      }
    ),
    'cfp_bracket_field': pd.DataFrame(
      [
        {
          'seed': 1,
          'school': 'Team A',
          'conference': 'SEC',
          'record': '12-1',
          'football_expenses': 70e6,
          'budget_rank': 10.0,
          'point_margin_per_game': 20.0,
          'role': 'First-round bye',
          'is_autobid': False,
        },
        {
          'seed': 12,
          'school': 'Small Z',
          'conference': 'Pac-12',
          'record': '11-2',
          'football_expenses': 25.8e6,
          'budget_rank': 70.0,
          'point_margin_per_game': 12.2,
          'role': 'First-round visitor',
          'is_autobid': True,
        },
      ]
    ),
    'cfp_first_round': pd.DataFrame(
      [
        {
          'higher_seed': 5,
          'higher_team': 'Host A',
          'higher_record': '10-3',
          'higher_spend': 70.4e6,
          'lower_seed': 12,
          'lower_team': 'Small Z',
          'lower_record': '11-2',
          'lower_spend': 25.8e6,
          'richer_team': 'Host A',
          'budget_ratio': 2.73,
          'higher_is_richer': True,
          'completed': False,
          'score': '',
          'winner': '',
        }
      ]
    ),
    'cfp_bracket_summary': {
      'bracket_n': 12,
      'bracket_median': 50.6e6,
      'bracket_top_fifth': 6,
      'bye_median': 56.3e6,
      'host_median': 65.8e6,
      'visitor_median': 45.0e6,
      'first_round_mismatches': 1,
      'autobid_schools': ['Small Z'],
      'displaced_schools': ['Rich Z'],
      'autobid_budget_delta': -48.2e6,
    },
    'championship_matchups': pd.DataFrame(
      [
        {
          'conference': 'ACC',
          'richer_team': 'Rich ACC',
          'richer_rank': 6.0,
          'richer_record': '11-1',
          'richer_spend': 88.1e6,
          'poorer_team': 'Underdog ACC',
          'poorer_rank': 7.0,
          'poorer_record': '11-1',
          'poorer_spend': 39.4e6,
          'budget_ratio': 2.24,
          'completed': True,
          'winner': 'Underdog ACC',
          'loser': 'Rich ACC',
          'score': '34-31',
          'richer_won': False,
        }
      ]
    ),
    'championship_history': {
      'past_wins': 18.0,
      'past_games': 27.0,
      'past_rate': 18 / 27,
      'past_first': 2023.0,
      'past_last': 2025.0,
      'current_wins': 6.0,
      'current_games': 10.0,
      'current_p4_wins': 2.0,
      'current_p4_games': 4.0,
      'current_one_score': 6.0,
      'pooled_wins': 24.0,
      'pooled_games': 37.0,
      'pooled_rate': 24 / 37,
    },
    'postseason_by_season': pd.DataFrame(
      {
        'season': [2024, 2025],
        'bowl_games': [33, 33],
        'bowl_richer_wins': [17, 17],
        'bowl_richer_rate': [17 / 33, 17 / 33],
        'cfp_games': [11, 11],
        'cfp_richer_wins': [9, 6],
        'cfp_richer_rate': [9 / 11, 6 / 11],
      }
    ),
    'postseason_summary': {
      'first_season': 2024.0,
      'last_season': 2025.0,
      'bowl_games': 66.0,
      'bowl_wins': 34.0,
      'bowl_rate': 34 / 66,
      'bowl_p': 0.89,
      'bowl_vs_conf_p': 0.12,
      'conf_rate': 0.61,
      'bowl_mismatch_games': 25.0,
      'bowl_mismatch_wins': 12.0,
      'bowl_mismatch_rate': 0.48,
      'bowl_mismatch_p': 1.0,
      'reg_mismatch_games': 417.0,
      'reg_mismatch_wins': 348.0,
      'reg_mismatch_rate': 348 / 417,
      'bowl_vs_reg_mismatch_p': 0.0001,
      'cfp_games': 22.0,
      'cfp_wins': 15.0,
      'cfp_rate': 15 / 22,
      'cfp_p': 0.13,
      'cfp_first_round_games': 8.0,
      'cfp_first_round_wins': 7.0,
      'cfp_first_round_rate': 7 / 8,
      'cfp_mismatch_games': 3.0,
      'cfp_mismatch_wins': 3.0,
    },
    'cfp_rounds': pd.DataFrame(
      [
        {
          'round': 'First Round',
          'games': 8,
          'richer_wins': 7,
          'richer_rate': 0.875,
          'median_ratio': 1.61,
          'mean_margin': 17.8,
        }
      ]
    ),
    'bowl_mismatches': pd.DataFrame(
      [
        {
          'bowl_name': 'Big Gap Bowl',
          'richer_team': 'Rich Bowl',
          'richer_record': '6-6',
          'richer_spend': 55.9e6,
          'poorer_team': 'Small Bowl',
          'poorer_record': '7-5',
          'poorer_spend': 16.5e6,
          'budget_ratio': 3.39,
        }
      ]
    ),
    'bowl_left_out': pd.DataFrame(
      [
        {
          'school': 'Opt Out U',
          'wins': 8,
          'losses': 4,
          'football_expenses': 92.4e6,
        }
      ]
    ),
    'bowl_slate_summary': {
      'slots_filled': 1.0,
      'invited_teams': 84.0,
      'cfp_teams': 12.0,
      'bowl_teams': 72.0,
      'bowl_games': 36.0,
      'priced_bowls': 34.0,
      'median_ratio': 1.33,
      'mismatch_count': 5.0,
      'mismatch_share': 5 / 34,
    },
    'bowl_counts': {
      'eligible_all': 88,
      'fbs_teams': 138,
      'pending_five': 0,
      'ineligible_two_fcs': 1,
      'spots': 84,
      'surplus': 4,
    },
    'carousel_table': pd.DataFrame(
      [
        {
          'school': 'G6 School',
          'outgoing_coach': 'Coach G6',
          'departure_type': 'fired',
          'is_power': False,
          'buyout_usd': 0.0,
          'wins': 3,
          'losses': 9,
          'forecast_gap': -10.0,
          'incoming_coach': '',
          'previous_role': 'For cause',
        }
      ]
    ),
    'carousel_summary': {
      'dismissed_n': 1.0,
      'p4_dismissed_n': 0.0,
      'g6_dismissed_n': 1.0,
      'poached_n': 0.0,
      'p4_buyout_total': 0.0,
      'below_budget_n': 1.0,
      'below_budget_total': 1.0,
    },
  }

  card = pd.DataFrame(
    [
      {
        'week': 13,
        'claim': 'money_r',
        'value': 0.41,
        'baseline': 0.44,
        'low': 0.42,
        'high': 0.48,
        'p': np.nan,
        'n': 135,
      },
      {
        'week': 14,
        'claim': 'money_r',
        'value': 0.41,
        'baseline': 0.44,
        'low': 0.42,
        'high': 0.48,
        'p': np.nan,
        'n': 135,
      },
      {
        'week': 14,
        'claim': 'projected_r',
        'value': 0.41,
        'baseline': 0.44,
        'low': np.nan,
        'high': np.nan,
        'p': np.nan,
        'n': 135,
      },
      {
        'week': 14,
        'claim': 'contender_share',
        'value': 0.50,
        'baseline': 0.67,
        'low': np.nan,
        'high': np.nan,
        'p': 0.60,
        'n': 4,
      },
      {
        'week': 14,
        'claim': 'upset_rate',
        'value': 0.09,
        'baseline': 0.165,
        'low': np.nan,
        'high': np.nan,
        'p': 0.04,
        'n': 121,
      },
    ]
  )
  text = report.build_report(
    merged,
    pd.DataFrame(),
    None,
    pd.DataFrame(),
    season=2026,
    week=14,
    trends={
      'week': 14,
      'since_week': 13,
      'regular_weeks': 13,
      'comparison': comp,
      'scorecard': card,
      'dropouts': pd.DataFrame({'school': ['Rich ACC']}),
    },
    postseason=post,
  )
  assert 'through week 14 of 13' not in text
  assert 'through championship week (week 14; 13-week regular season)' in text
  assert 'Conference championships are complete' in text
  assert 'has the in line with' not in text
  assert 'Projected final r' not in text
  assert 'One-loss teams from the richest fifth' not in text
  assert 'left the one-loss group' not in text
  assert 'How automatic bids reshape' not in text
  assert '| Season | Poll Top 12 median | Actual bracket median |' in text
  assert 'Zero G6 teams ranked' not in text
  assert 'Unranked contenders in 2026' in text
  assert '2026 championship weekend results' in text
  assert 'Underdog ACC' in text and '34-31' in text
  assert (
    'Even 2x+ budget mismatches collapse in non-playoff bowls (clear)' in text
  )
  assert 'CFP money edge by playoff round (2024-25)' in text
  assert 'Big Gap Bowl' in text and '3.39x' in text
  assert 'Opt Out U' in text
  assert 'Colorado State' not in text
  assert 'G6 School dismissed Coach G6 for cause' in text


def test_fmt_signed_normalizes_negative_zero_and_post_regular_luck_wording():
  assert report._fmt_signed(-0.04) == '+0.0'
  assert report._fmt_r(-0.004) == '+0.00'
  assert report._fmt_signed(None) == '-'

  summary = pd.DataFrame(
    [
      {
        'season': 2025,
        'n': 20,
        'r_pythagorean': 0.9,
        'r_luck_money': -0.1,
        'p_luck_money': 0.5,
      },
      {
        'season': 2026,
        'n': 20,
        'r_pythagorean': 0.9,
        'r_luck_money': -0.1,
        'p_luck_money': 0.5,
      },
    ]
  )
  teams = pd.DataFrame(
    [
      {
        'school': 'Lucky U',
        'conference': 'Big 12',
        'football_expenses': 30e6,
        'wins': 10,
        'losses': 2,
        'pythagorean_pct': 0.7,
        'win_pct': 0.833,
        'luck_wins': 1.6,
      }
    ]
  )
  persistence = {'r': 0.04, 'p': 0.45, 'n': 400}
  post_text = '\n'.join(
    report._luck_lines(
      summary, teams, 2026, persistence, week=14, regular_weeks=13
    )
  )
  mid_text = '\n'.join(
    report._luck_lines(
      summary, teams, 2026, persistence, week=9, regular_weeks=13
    )
  )
  assert 'unlikely to repeat next season' in post_text
  assert 'Luckiest and unluckiest records in 2026' in post_text
  assert 'should drift back toward the scoring' in mid_text


def test_build_report_renders_dimensions_and_live_postseason_drama():
  merged = pd.DataFrame(
    [
      {
        'school': 'Alpha',
        'conference': 'SEC',
        'football_expenses': 70e6,
        'football_revenue': 110e6,
        'dept_total_revenue': 200e6,
        'wins': 11,
        'losses': 1,
        'win_pct': 11 / 12,
        'point_margin_per_game': 20.0,
        'games_played': 12,
        'money_report_year': 2025,
      }
    ]
  )
  dims = {
    'draft_summary': {
      'completed_n': 390.0,
      'first_season': 2023.0,
      'last_season': 2025.0,
      'r_spend_draft_3yr': 0.76,
      'p_spend_draft_3yr': 0.0001,
      'r_spend_next_draft': 0.67,
      'r_next_draft_margin': 0.56,
      'r_draft_resid_margin_resid': 0.39,
      'p_draft_resid_margin_resid': 0.0001,
      'ols_draft_t': 8.8,
      'ols_draft_p': 0.0001,
      'ols_spend_t': 4.7,
      'ols_spend_p': 0.0001,
      'reload_min_picks': 5.0,
      'reload_n': 53.0,
      'reload_rich_n': 45.0,
      'reload_rich_med_picks': 7.0,
      'reload_rich_med_delta': -0.8,
      'reload_rest_n': 8.0,
      'reload_rest_med_picks': 6.0,
      'reload_rest_med_delta': -9.8,
      'reload_p': 0.072,
    },
    'sector_table': pd.DataFrame(
      [
        {
          'group': 'Power 4 + ND (Public)',
          'teams': 54,
          'median_enrollment': 25000.0,
          'median_spend': 48.7e6,
          'median_net': 28.9e6,
          'balanced_pct': 0.185,
          'median_fb_share': 0.30,
          'mean_margin': 6.0,
        }
      ]
    ),
    'inst_summary': {
      'r_enroll_spend': 0.51,
      'r_enroll_margin': 0.20,
      'ols_enroll_t': -1.6,
      'ols_enroll_p': 0.11,
      'ols_spend_t': 8.5,
      'public_n': 117.0,
      'private_n': 18.0,
      'public_med_enroll': 19972.0,
      'private_med_enroll': 8876.0,
      'private_med_spend': 41.7e6,
      'p4_public_med_net': 28.9e6,
      'p4_public_balanced': 0.185,
      'p4_private_med_net': 4.8e6,
      'p4_private_balanced': 0.429,
    },
    'variance_factors': pd.DataFrame(
      [
        {
          'dimension': 'Football budget (log $)',
          'stage': 'preseason',
          'solo_r2': 0.206,
          'delta_over_budget_tier': 0.0,
        },
        {
          'dimension': 'QB passer rating (in-season)',
          'stage': 'in_season',
          'solo_r2': 0.558,
          'delta_over_budget_tier': 0.356,
        },
      ]
    ),
    'variance_betas': pd.DataFrame(
      [
        {
          'model': 'preseason',
          'feature': 'log_spend',
          'label': 'Football budget (log $)',
          'beta': 0.56,
          'p': 0.0001,
        },
        {
          'model': 'full_season',
          'feature': 'log_spend',
          'label': 'Football budget (log $)',
          'beta': 0.23,
          'p': 0.014,
        },
        {
          'model': 'full_season',
          'feature': 'passer_rating',
          'label': 'QB passer rating',
          'beta': 0.51,
          'p': 0.0001,
        },
      ]
    ),
    'variance_summary': {
      'n': 260.0,
      'first_season': 2024.0,
      'last_season': 2025.0,
      'base_r2': 0.245,
      'preseason_r2': 0.367,
      'full_r2': 0.742,
      'unexplained_r2': 0.258,
    },
  }
  post = {
    'live_postseason_summary': {
      'total_played': 8,
      'total_games': 44,
      'cfp_played': 3,
      'cfp_priced_played': 3,
      'cfp_richer_wins': 1,
      'cfp_mismatch_played': 1,
      'cfp_mismatch_wins': 1,
      'bowls_played': 5,
      'bowls_priced_played': 5,
      'bowls_richer_wins': 5,
    },
    'postseason_drama': pd.DataFrame(
      [
        {
          'date': '2026-12-11',
          'school': 'Wake Forest',
          'category': 'coaching_cfp',
          'headline': 'Dickert poached by Michigan',
          'postseason_game': 'Rose Bowl',
        }
      ]
    ),
    'news_intel': pd.DataFrame([{'topic': 'coaching', 'headline': 'H1'}]),
  }
  text = report.build_report(
    merged,
    pd.DataFrame(),
    None,
    pd.DataFrame(),
    season=2026,
    week=15,
    trends={'week': 15, 'regular_weeks': 13},
    postseason=post,
    dimensions=dims,
  )
  assert 'through CFP First Round and early bowls' in text
  assert '8 of 44 postseason games (including 3 CFP) are final' in text
  assert 'The NFL Draft pipeline: buying pros and buying the reload' in text
  assert 'University scale and public versus private economics' in text
  assert 'Putting it all together: what actually explains winning?' in text
  assert 'Dickert poached by Michigan' in text
  assert 'Protect College Sports Act' in text
  assert 'nflverse draft_picks.csv' in text
