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
