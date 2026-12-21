"""Synthetic unit tests for NFL Draft, ESPN news and multi-dimensional models."""

from __future__ import annotations

import numpy as np
import pandas as pd

from cfbmoney import dimensions
from cfbmoney import names
from cfbmoney.sources import draft
from cfbmoney.sources import news


def _synthetic_panel() -> pd.DataFrame:
  """Builds a clean 3-season synthetic panel with EADA institutional fields."""
  rng = np.random.default_rng(42)
  rows = []
  schools = [f'Team {i:02d}' for i in range(1, 25)]
  confs = ['SEC'] * 8 + ['Big Ten'] * 6 + ['MAC'] * 10
  sectors = ['Public, 4-year or above'] * 18 + [
    'Private nonprofit, 4-year or above'
  ] * 6
  enrolls = (
    [35_000, 40_000, 28_000, 32_000, 25_000, 29_000, 22_000, 26_000]
    + [45_000, 38_000, 30_000, 24_000, 27_000, 20_000]
    + [18_000, 14_000, 12_000, 16_000]
    + [9_000, 8_000, 11_000, 7_000, 6_000, 10_000]
  )
  spends = (
    [85e6, 78e6, 72e6, 65e6, 58e6, 54e6, 48e6, 44e6]
    + [82e6, 70e6, 60e6, 50e6, 45e6, 40e6]
    + [15e6, 13e6, 12e6, 11e6]
    + [75e6, 62e6, 42e6, 39e6, 16e6, 14e6]
  )
  for season in (2024, 2025, 2026):
    for i, school in enumerate(schools):
      spend = spends[i]
      is_priv = 'Private' in sectors[i]
      rev = spend if is_priv else spend * (1.45 if i < 14 else 1.0)
      passer = 115.0 + 30.0 * (np.log10(spend) - 7.0) + rng.normal(0, 12.0)
      opp = 0.50 + 0.08 * (1 if i < 14 else -1) + rng.normal(0, 0.04)
      margin = (
        -120.0
        + 14.0 * np.log10(spend)
        + 0.35 * (passer - 135.0)
        - 18.0 * (opp - 0.5)
        + rng.normal(0, 5.0)
      )
      wins = int(np.clip(round(6.0 + margin / 5.0), 1, 12))
      rows.append(
        {
          'season': season,
          'school': school,
          'conference': confs[i],
          'sector': sectors[i],
          'undergrad_enrollment': float(enrolls[i]),
          'football_expenses': spend,
          'football_revenue': rev,
          'football_net': rev - spend,
          'dept_total_expenses': spend * 3.0,
          'passer_rating': float(passer),
          'opponent_win_pct': float(np.clip(opp, 0.25, 0.75)),
          'point_margin_per_game': float(margin),
          'wins': wins,
          'losses': 12 - wins,
          'win_pct': wins / 12.0,
        }
      )
  return pd.DataFrame(rows)


def _synthetic_draft() -> pd.DataFrame:
  """Builds tidy synthetic NFL Draft picks matching ``_synthetic_panel``."""
  rows = []
  for yr in range(2022, 2027):
    for i in range(1, 25):
      school = f'Team {i:02d}'
      if i <= 6:
        picks, r1, val = 7, 2, 180.0
      elif i <= 14:
        picks, r1, val = 5 if i % 2 == 0 else 3, 0, 55.0
      else:
        picks, r1, val = 1 if i % 3 == 0 else 0, 0, 8.0
      if picks:
        rows.append(
          {
            'draft_year': yr,
            'school': school,
            'picks': picks,
            'first_round': r1,
            'top100': r1 + 1,
            'qb_picks': 1 if i == 1 else 0,
            'draft_value': val,
          }
        )
  return pd.DataFrame(rows)


def test_draft_college_resolution_and_aggregation():
  schools = ['Ohio State', 'Miami', 'NC State', 'UAB', "Hawai'i", 'Boise State']
  lookup = names.build_lookup(schools)
  assert draft.resolve_draft_college('Ohio St.', lookup) == 'Ohio State'
  assert draft.resolve_draft_college('Miami (FL)', lookup) == 'Miami'
  assert draft.resolve_draft_college('North Carolina St.', lookup) == 'NC State'
  assert draft.resolve_draft_college('Ala-Birmingham', lookup) == 'UAB'
  assert draft.resolve_draft_college('Hawaii', lookup) == "Hawai'i"
  assert draft.resolve_draft_college('Unknown FCS', lookup) is None
  assert draft.pick_value(1) == 100.0
  assert draft.pick_value(100) < draft.pick_value(10)

  raw = pd.DataFrame(
    [
      {
        'season': 2025,
        'round': 1,
        'pick': 5,
        'college': 'Ohio St.',
        'position': 'QB',
      },
      {
        'season': 2025,
        'round': 3,
        'pick': 75,
        'college': 'Ohio St.',
        'position': 'WR',
      },
      {
        'season': 2025,
        'round': 2,
        'pick': 40,
        'college': 'Miami (FL)',
        'position': 'DE',
      },
      {
        'season': 2025,
        'round': 7,
        'pick': 240,
        'college': 'Yale',
        'position': 'OL',
      },
    ]
  )
  agg = draft.aggregate_draft_picks(raw, schools, min_year=2024)
  osu = agg[agg['school'] == 'Ohio State'].iloc[0]
  assert int(osu['picks']) == 2
  assert int(osu['first_round']) == 1
  assert int(osu['qb_picks']) == 1
  assert 'Yale' not in set(agg['school'])


def test_news_topic_classification_and_payload_parsing():
  assert (
    news.classify_topic('School fires head coach after 4-8 season')
    == 'coaching'
  )
  assert (
    news.classify_topic('Star QB granted TRO for CFP eligibility')
    == 'portal_qb'
  )
  assert (
    news.classify_topic('House passes Protect College Sports Act on NIL')
    == 'nil_governance'
  )
  assert (
    news.classify_topic('Texas cruises in CFP first round') == 'playoffs_bowls'
  )

  payload = {
    'articles': [
      {
        'id': 'a1',
        'published': '2026-12-19T12:00:00Z',
        'headline': 'Wake Forest names Matt Entz head coach',
        'description': 'Follows Jake Dickert departure to Michigan.',
        'categories': [{'type': 'team', 'team': {'location': 'Wake Forest'}}],
        'links': {'web': {'href': 'https://espn.com/a1'}},
      }
    ]
  }
  frame = news.parse_news_payload(payload, {'Wake Forest', 'Michigan'})
  assert len(frame) == 1
  assert frame.iloc[0]['topic'] == 'coaching'
  assert 'Wake Forest' in frame.iloc[0]['schools']
  assert 'Michigan' in frame.iloc[0]['schools']


def test_dimensions_draft_institutional_and_variance_models():
  panel = _synthetic_panel()
  draft_df = _synthetic_draft()
  residuals = panel[['season', 'school', 'point_margin_per_game']].rename(
    columns={'point_margin_per_game': 'residual'}
  )

  team_tbl, over, under, reload_df, d_sum = dimensions.nfl_draft_pipeline(
    panel, draft_df, residuals, season=2026, top_n=4
  )
  assert len(team_tbl) == 24
  assert len(over) == 4 and len(under) == 4
  assert d_sum['r_spend_draft_3yr'] > 0.5
  assert not reload_df.empty
  assert d_sum['reload_n'] > 0

  sector_tbl, small_tbl, i_sum = dimensions.institutional_profile(
    panel, season=2026, small_n=5
  )
  assert not sector_tbl.empty
  assert len(small_tbl) == 5
  assert (
    small_tbl['undergrad_enrollment'] < dimensions.SMALL_CAMPUS_ENROLLMENT
  ).all()
  assert i_sum['private_n'] == 6.0

  factors, betas, v_sum = dimensions.variance_decomposition(
    panel, draft_df, season=2026
  )
  assert len(factors) == len(dimensions.FACTOR_SPECS)
  assert set(betas['model']) == {'preseason', 'full_season'}
  assert v_sum['full_r2'] > v_sum['preseason_r2'] > 0
