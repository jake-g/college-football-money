"""Multi-dimensional drivers of winning beyond raw football spending.

Extends the core money-versus-wins pipeline with three deeper lenses:

* **NFL Draft pipeline** - whether spending buys NFL talent, whether
  same-roster draft production explains the repeatable budget residual,
  and whether top-fifth budgets absorb heavy April draft losses better
  than the rest of FBS.
* **University and institutional dimensions** - how campus enrollment,
  public-versus-private status, football's share of department expenses,
  and football net surpluses relate to budgets and winning.
* **Multivariate variance accounting** - a unified horse-race comparing
  preseason structural inputs (budget, conference tier, trailing draft
  capital, campus scale, public/private sector, prior-season margin) and
  in-season play (QB passer rating, schedule strength) on one common
  complete-case sample.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from scipy import stats

from . import config

logger = logging.getLogger(__name__)

MONEY = 'football_expenses'
MARGIN = 'point_margin_per_game'

#: Trailing draft-year window (inclusive) for a program's draft pipeline.
DRAFT_WINDOW_YEARS = 3

#: Minimum April NFL Draft picks lost to count as a heavy draft exodus.
HEAVY_EXODUS_PICKS = 5

#: Quantile defining the top-fifth budget tier for post-draft reload tests.
TOP_FIFTH_QUANTILE = 0.8

#: Undergraduate enrollment ceiling defining a small-campus program.
SMALL_CAMPUS_ENROLLMENT = 15_000

#: Relative |net| / expenses cutoff for classifying balanced football books.
BALANCED_BOOKS_TOL = 0.01

#: Minimum observations required to fit multivariate OLS models.
MIN_OLS_N = 20

#: Minimum group size for two-sample Mann-Whitney tests.
MIN_GROUP_SIZE = 3

#: Normal z-score for 95% confidence intervals on standardized betas.
Z_95 = 1.96

#: Labels for dimensions shown in the multivariate variance decomposition.
FACTOR_SPECS: tuple[tuple[str, tuple[str, ...], str], ...] = (
  ('Football budget (log $)', ('log_spend',), 'preseason'),
  ('Power 4 + ND tier', ('is_power',), 'preseason'),
  ('NFL Draft pipeline (3-yr)', ('log_draft_3yr',), 'preseason'),
  ('Campus scale and sector', ('log_enroll', 'is_private'), 'preseason'),
  ('Prior-season margin', ('prior_margin',), 'preseason'),
  ('QB passer rating (in-season)', ('passer_rating',), 'in_season'),
  ('Schedule strength (opp win%)', ('opponent_win_pct',), 'in_season'),
)

BETA_LABELS: dict[str, str] = {
  'log_spend': 'Football budget (log $)',
  'is_power': 'Power 4 + ND tier',
  'log_draft_3yr': 'NFL Draft pipeline (3-yr)',
  'log_enroll': 'Undergrad enrollment (log)',
  'is_private': 'Private university',
  'prior_margin': 'Prior-season margin',
  'passer_rating': 'QB passer rating',
  'opponent_win_pct': 'Schedule strength',
}

_PRESEASON_COLS = [
  'log_spend',
  'is_power',
  'log_draft_3yr',
  'log_enroll',
  'is_private',
  'prior_margin',
]
_FULL_COLS = _PRESEASON_COLS + ['passer_rating', 'opponent_win_pct']


def _is_power_mask(frame: pd.DataFrame) -> pd.Series:
  """Returns boolean mask for Power Four programs plus Notre Dame."""
  return frame['conference'].isin(config.POWER_CONFERENCES) | (
    frame['school'] == 'Notre Dame'
  )


def _is_private_mask(frame: pd.DataFrame) -> pd.Series:
  """Returns boolean mask for private nonprofit universities."""
  if 'sector' not in frame.columns:
    return pd.Series(False, index=frame.index)
  return (
    frame['sector'].astype(str).str.contains('Private', case=False, na=False)
  )


def _ols_stats(
  frame: pd.DataFrame,
  y_col: str,
  x_cols: list[str],
  standardize: bool = False,
) -> tuple[float, dict[str, dict[str, float]]]:
  """Fits OLS and returns ``(r_squared, per_feature_stats)``."""
  usable = frame.dropna(subset=[y_col] + x_cols)
  n = len(usable)
  k = len(x_cols) + 1
  if n < max(MIN_OLS_N, k + 2):
    return float('nan'), {}
  y = usable[y_col].to_numpy(dtype=float)
  y_std = float(y.std(ddof=0))
  if y_std <= 0:
    return float('nan'), {}
  if standardize:
    y = (y - float(y.mean())) / y_std

  cols = [np.ones(n)]
  kept_names: list[str] = []
  for col in x_cols:
    arr = usable[col].to_numpy(dtype=float)
    std = float(arr.std(ddof=0))
    if std <= 0:
      return float('nan'), {}
    cols.append((arr - float(arr.mean())) / std if standardize else arr)
    kept_names.append(col)

  design = np.column_stack(cols)
  beta, *_ = np.linalg.lstsq(design, y, rcond=None)
  resid = y - design @ beta
  ss_tot = float(np.sum((y - y.mean()) ** 2))
  if ss_tot <= 0:
    return float('nan'), {}
  r2 = float(1.0 - np.sum(resid**2) / ss_tot)
  dof = n - design.shape[1]
  if dof <= 0:
    return r2, {}
  s2 = float((resid @ resid) / dof)
  try:
    cov = s2 * np.linalg.inv(design.T @ design)
  except np.linalg.LinAlgError:
    return r2, {}
  se = np.sqrt(np.maximum(np.diag(cov), 0.0))

  out: dict[str, dict[str, float]] = {}
  for idx, name in enumerate(kept_names, start=1):
    se_val = float(se[idx])
    t_val = float(beta[idx] / se_val) if se_val > 0 else 0.0
    p_val = float(2.0 * (1.0 - stats.t.cdf(abs(t_val), dof)))
    out[name] = {
      'coef': float(beta[idx]),
      'se': se_val,
      'ci95': Z_95 * se_val,
      't': t_val,
      'p': p_val,
    }
  return r2, out


def _attach_draft_features(
  panel: pd.DataFrame,
  draft_picks: pd.DataFrame | None,
) -> pd.DataFrame:
  """Joins trailing 3-year and same-roster next-April draft stats to panel."""
  out = panel.copy()
  cols = (
    'picks_3yr',
    'first_round_3yr',
    'top100_3yr',
    'draft_value_3yr',
    'april_picks',
    'april_draft_value',
    'next_picks',
    'next_first_round',
    'next_draft_value',
  )
  for col in cols:
    out[col] = 0.0
  if draft_picks is None or draft_picks.empty:
    return out
  if not {'draft_year', 'school', 'picks', 'draft_value'} <= set(
    draft_picks.columns
  ):
    return out

  seasons = sorted(int(s) for s in out['season'].dropna().unique())
  trailing_frames = []
  for yr in seasons:
    sub = draft_picks[
      (draft_picks['draft_year'] >= yr - (DRAFT_WINDOW_YEARS - 1))
      & (draft_picks['draft_year'] <= yr)
    ]
    if sub.empty:
      continue
    agg = sub.groupby('school', as_index=False).agg(
      picks_3yr=('picks', 'sum'),
      first_round_3yr=('first_round', 'sum')
      if 'first_round' in sub.columns
      else ('picks', lambda s: 0),
      top100_3yr=('top100', 'sum')
      if 'top100' in sub.columns
      else ('picks', lambda s: 0),
      draft_value_3yr=('draft_value', 'sum'),
    )
    agg['season'] = yr
    trailing_frames.append(agg)

  if trailing_frames:
    t3 = pd.concat(trailing_frames, ignore_index=True)
    out = out.drop(
      columns=['picks_3yr', 'first_round_3yr', 'top100_3yr', 'draft_value_3yr']
    ).merge(t3, on=['season', 'school'], how='left')
    for c in ('picks_3yr', 'first_round_3yr', 'top100_3yr', 'draft_value_3yr'):
      out[c] = out[c].fillna(0.0)

  same_yr = draft_picks.rename(
    columns={
      'draft_year': 'season',
      'picks': 'april_picks',
      'draft_value': 'april_draft_value',
    }
  )[['season', 'school', 'april_picks', 'april_draft_value']]
  out = out.drop(columns=['april_picks', 'april_draft_value']).merge(
    same_yr, on=['season', 'school'], how='left'
  )
  for c in ('april_picks', 'april_draft_value'):
    out[c] = out[c].fillna(0.0)

  next_yr = draft_picks.copy()
  next_yr['season'] = next_yr['draft_year'] - 1
  next_yr = next_yr.rename(
    columns={
      'picks': 'next_picks',
      'first_round': 'next_first_round',
      'draft_value': 'next_draft_value',
    }
  )
  keep_next = ['season', 'school', 'next_picks', 'next_draft_value']
  if 'next_first_round' in next_yr.columns:
    keep_next.append('next_first_round')
  out = out.drop(
    columns=[c for c in keep_next if c not in ('season', 'school')]
  ).merge(next_yr[keep_next], on=['season', 'school'], how='left')
  for c in ('next_picks', 'next_first_round', 'next_draft_value'):
    if c in out.columns:
      out[c] = out[c].fillna(0.0)
  return out


def nfl_draft_pipeline(
  panel: pd.DataFrame,
  draft_picks: pd.DataFrame | None,
  residuals: pd.DataFrame | None,
  season: int,
  top_n: int = 6,
) -> tuple[
  pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, float]
]:
  """Analyses how football spending, NFL Draft production and reloading interact.

  Measures:
    1. Correlation between spending and trailing 3-year / same-roster NFL Draft
       capital across completed seasons.
    2. Whether same-roster NFL Draft output adds signal beyond budget and tier,
       and correlates with each school's on-field budget residual.
    3. Post-draft reload test: when programs lose ``>= HEAVY_EXODUS_PICKS``
       players in the April draft, whether top-fifth budgets absorb the loss
       with a smaller margin drop than the rest of FBS.

  Args:
    panel (pd.DataFrame): Multi-season analysis panel.
    draft_picks (pd.DataFrame | None): Output of
      :func:`cfbmoney.sources.draft.load_draft_picks`.
    residuals (pd.DataFrame | None): Output of
      :func:`cfbmoney.drivers.budget_residuals`.
    season (int): Current season year.
    top_n (int): Rows in the over-developer / under-developer tables.

  Returns:
    tuple: ``(team_table_current, over_developers, under_developers,
    reload_frame, summary_stats)``.
  """
  empty = pd.DataFrame()
  if panel.empty or draft_picks is None or draft_picks.empty:
    return empty, empty, empty, empty, {}

  df = _attach_draft_features(panel, draft_picks)
  df['log_spend'] = np.log10(df[MONEY].where(df[MONEY] > 0))
  df['log_draft_3yr'] = np.log1p(df['draft_value_3yr'])
  df['log_next_draft'] = np.log1p(df['next_draft_value'])
  df['is_power'] = _is_power_mask(df).astype(float)
  if residuals is not None and not residuals.empty:
    df = df.merge(
      residuals[['season', 'school', 'residual']].drop_duplicates(
        ['season', 'school']
      ),
      on=['season', 'school'],
      how='left',
    )
  else:
    df['residual'] = np.nan

  max_draft_year = int(draft_picks['draft_year'].max())
  done = df[
    (df['season'] < season) & (df['season'] <= max_draft_year - 1)
  ].dropna(subset=['log_spend', MARGIN])
  summary: dict[str, float] = {}
  if len(done) >= MIN_OLS_N:
    r_sd, p_sd = stats.pearsonr(done['log_spend'], done['log_draft_3yr'])
    r_sn, p_sn = stats.pearsonr(done['log_spend'], done['log_next_draft'])
    r_nm, p_nm = stats.pearsonr(done['log_next_draft'], done[MARGIN])
    r_3m, p_3m = stats.pearsonr(done['log_draft_3yr'], done[MARGIN])
    r2_ols, coefs = _ols_stats(
      done, MARGIN, ['log_spend', 'log_next_draft', 'is_power']
    )
    summary.update(
      {
        'completed_n': float(len(done)),
        'first_season': float(done['season'].min()),
        'last_season': float(done['season'].max()),
        'r_spend_draft_3yr': float(r_sd),
        'p_spend_draft_3yr': float(p_sd),
        'r_spend_next_draft': float(r_sn),
        'p_spend_next_draft': float(p_sn),
        'r_next_draft_margin': float(r_nm),
        'p_next_draft_margin': float(p_nm),
        'r_draft_3yr_margin': float(r_3m),
        'p_draft_3yr_margin': float(p_3m),
        'ols_r2': float(r2_ols),
        'ols_spend_t': float(coefs.get('log_spend', {}).get('t', np.nan)),
        'ols_spend_p': float(coefs.get('log_spend', {}).get('p', np.nan)),
        'ols_draft_t': float(coefs.get('log_next_draft', {}).get('t', np.nan)),
        'ols_draft_p': float(coefs.get('log_next_draft', {}).get('p', np.nan)),
      }
    )
    slope_d, int_d = np.polyfit(done['log_spend'], done['log_next_draft'], 1)
    done = done.assign(
      next_draft_resid=done['log_next_draft']
      - (slope_d * done['log_spend'] + int_d)
    )
    with_res = done.dropna(subset=['residual'])
    if len(with_res) >= MIN_OLS_N:
      r_rr, p_rr = stats.pearsonr(
        with_res['next_draft_resid'], with_res['residual']
      )
      summary['r_draft_resid_margin_resid'] = float(r_rr)
      summary['p_draft_resid_margin_resid'] = float(p_rr)

  # Post-draft reload test: margin change after losing >= HEAVY_EXODUS_PICKS.
  prior = df[['season', 'school', MARGIN]].copy()
  prior['season'] = prior['season'] + 1
  re = df.merge(
    prior.rename(columns={MARGIN: 'prior_margin'}),
    on=['season', 'school'],
    how='inner',
  )
  re['margin_delta'] = re[MARGIN] - re['prior_margin']
  re = re.dropna(subset=[MONEY, 'margin_delta']).copy()
  reload_frame = empty
  if not re.empty:
    q80 = re.groupby('season')[MONEY].transform(
      lambda s: s.quantile(TOP_FIFTH_QUANTILE)
    )
    re['is_top_fifth'] = re[MONEY] >= q80
    heavy = re[re['april_picks'] >= HEAVY_EXODUS_PICKS].copy()
    reload_frame = heavy[
      [
        'season',
        'school',
        'conference',
        MONEY,
        'is_top_fifth',
        'april_picks',
        'prior_margin',
        MARGIN,
        'margin_delta',
      ]
    ].reset_index(drop=True)
    rich = heavy[heavy['is_top_fifth']]['margin_delta']
    rest = heavy[~heavy['is_top_fifth']]['margin_delta']
    if len(rich) >= MIN_GROUP_SIZE and len(rest) >= MIN_GROUP_SIZE:
      _, p_rel = stats.mannwhitneyu(rich, rest)
      summary.update(
        {
          'reload_min_picks': float(HEAVY_EXODUS_PICKS),
          'reload_n': float(len(heavy)),
          'reload_rich_n': float(len(rich)),
          'reload_rich_med_picks': float(
            heavy[heavy['is_top_fifth']]['april_picks'].median()
          ),
          'reload_rich_med_delta': float(rich.median()),
          'reload_rest_n': float(len(rest)),
          'reload_rest_med_picks': float(
            heavy[~heavy['is_top_fifth']]['april_picks'].median()
          ),
          'reload_rest_med_delta': float(rest.median()),
          'reload_p': float(p_rel),
        }
      )

  # Current-season team table & over/under-developers vs budget.
  cur = df[df['season'] == season].dropna(subset=['log_spend']).copy()
  if cur.empty:
    return empty, empty, empty, reload_frame, summary
  if len(cur) >= MIN_OLS_N:
    s_c, i_c = np.polyfit(cur['log_spend'], cur['log_draft_3yr'], 1)
    cur['draft_resid'] = cur['log_draft_3yr'] - (s_c * cur['log_spend'] + i_c)
  else:
    cur['draft_resid'] = 0.0
  cols = [
    'school',
    'conference',
    MONEY,
    'picks_3yr',
    'first_round_3yr',
    'top100_3yr',
    'draft_value_3yr',
    'draft_resid',
    'wins',
    'losses',
    MARGIN,
  ]
  keep = [c for c in cols if c in cur.columns]
  team_table = (
    cur[keep]
    .sort_values(['draft_value_3yr', 'picks_3yr'], ascending=False)
    .reset_index(drop=True)
  )
  over_dev = (
    team_table[team_table['picks_3yr'] >= 1]
    .nlargest(top_n, 'draft_resid')
    .reset_index(drop=True)
  )
  med_spend = float(team_table[MONEY].median())
  under_pool = team_table[team_table[MONEY] >= med_spend]
  under_dev = (
    (under_pool if len(under_pool) >= top_n else team_table)
    .nsmallest(top_n, 'draft_resid')
    .reset_index(drop=True)
  )
  return team_table, over_dev, under_dev, reload_frame, summary


#: Number of top small-campus spenders shown in the institutional table.
SMALL_CAMPUS_TOP_N = 10


def institutional_profile(
  panel: pd.DataFrame,
  season: int,
  small_n: int = SMALL_CAMPUS_TOP_N,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
  """Compares campus scale, public/private status and department economics.

  Args:
    panel (pd.DataFrame): Multi-season analysis panel with EADA institutional
      fields (``sector``, ``undergrad_enrollment``, ``football_net``,
      ``dept_total_expenses``).
    season (int): Current season year.
    small_n (int): Number of top small-campus spenders to list.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]: Four-group sector
    summary table, small-campus giants table for ``season``, and statistical
    summary dict.
  """
  empty = pd.DataFrame()
  if panel.empty or 'undergrad_enrollment' not in panel.columns:
    return empty, empty, {}

  df = panel.copy()
  df['log_spend'] = np.log10(df[MONEY].where(df[MONEY] > 0))
  df['log_enroll'] = np.log10(
    df['undergrad_enrollment'].where(df['undergrad_enrollment'] > 0)
  )
  df['is_private'] = _is_private_mask(df).astype(float)
  df['is_power'] = _is_power_mask(df)
  if 'dept_total_expenses' in df.columns:
    df['fb_share_dept'] = df[MONEY] / df['dept_total_expenses'].where(
      df['dept_total_expenses'] > 0
    )
  else:
    df['fb_share_dept'] = np.nan
  if 'football_net' in df.columns:
    df['balanced_books'] = (
      df['football_net'].abs() / df[MONEY].where(df[MONEY] > 0)
      < BALANCED_BOOKS_TOL
    )
  else:
    df['balanced_books'] = False

  cur = df[df['season'] == season].dropna(
    subset=[MONEY, 'undergrad_enrollment']
  )
  sector_rows = []
  for tier_label, tier_val in (('Power 4 + ND', True), ('Group of Six', False)):
    for sec_label, sec_val in (('Public', 0.0), ('Private', 1.0)):
      grp = cur[(cur['is_power'] == tier_val) & (cur['is_private'] == sec_val)]
      if grp.empty:
        continue
      sector_rows.append(
        {
          'group': f'{tier_label} ({sec_label})',
          'tier': tier_label,
          'sector': sec_label,
          'teams': int(len(grp)),
          'median_enrollment': float(grp['undergrad_enrollment'].median()),
          'median_spend': float(grp[MONEY].median()),
          'median_net': float(grp['football_net'].median())
          if 'football_net' in grp.columns
          else np.nan,
          'balanced_pct': float(grp['balanced_books'].mean()),
          'median_fb_share': float(grp['fb_share_dept'].median())
          if grp['fb_share_dept'].notna().any()
          else np.nan,
          'mean_margin': float(grp[MARGIN].mean())
          if MARGIN in grp.columns
          else np.nan,
        }
      )
  sector_table = pd.DataFrame(sector_rows)

  small_cols = [
    'school',
    'conference',
    'sector',
    'undergrad_enrollment',
    MONEY,
    'wins',
    'losses',
    MARGIN,
  ]
  keep_small = [c for c in small_cols if c in cur.columns]
  small_campus = (
    cur[cur['undergrad_enrollment'] < SMALL_CAMPUS_ENROLLMENT]
    .nlargest(small_n, MONEY)[keep_small]
    .reset_index(drop=True)
  )

  done = df[df['season'] < season].dropna(
    subset=['log_spend', 'log_enroll', MARGIN]
  )
  summary: dict[str, float] = {
    'small_campus_cutoff': float(SMALL_CAMPUS_ENROLLMENT),
  }
  if not cur.empty:
    pub = cur[cur['is_private'] == 0.0]
    priv = cur[cur['is_private'] == 1.0]
    summary.update(
      {
        'public_n': float(len(pub)),
        'private_n': float(len(priv)),
        'public_med_enroll': float(pub['undergrad_enrollment'].median())
        if not pub.empty
        else np.nan,
        'private_med_enroll': float(priv['undergrad_enrollment'].median())
        if not priv.empty
        else np.nan,
        'public_med_spend': float(pub[MONEY].median())
        if not pub.empty
        else np.nan,
        'private_med_spend': float(priv[MONEY].median())
        if not priv.empty
        else np.nan,
      }
    )
    p4_pub = cur[cur['is_power'] & (cur['is_private'] == 0.0)]
    p4_priv = cur[cur['is_power'] & (cur['is_private'] == 1.0)]
    if not p4_pub.empty and 'football_net' in cur.columns:
      summary['p4_public_med_net'] = float(p4_pub['football_net'].median())
      summary['p4_public_balanced'] = float(p4_pub['balanced_books'].mean())
    if not p4_priv.empty and 'football_net' in cur.columns:
      summary['p4_private_med_net'] = float(p4_priv['football_net'].median())
      summary['p4_private_balanced'] = float(p4_priv['balanced_books'].mean())

  if len(done) >= MIN_OLS_N:
    r_es, p_es = stats.pearsonr(done['log_enroll'], done['log_spend'])
    r_em, p_em = stats.pearsonr(done['log_enroll'], done[MARGIN])
    r2_inst, coefs = _ols_stats(
      done, MARGIN, ['log_spend', 'log_enroll', 'is_private']
    )
    summary.update(
      {
        'completed_n': float(len(done)),
        'r_enroll_spend': float(r_es),
        'p_enroll_spend': float(p_es),
        'r_enroll_margin': float(r_em),
        'p_enroll_margin': float(p_em),
        'ols_r2': float(r2_inst),
        'ols_spend_t': float(coefs.get('log_spend', {}).get('t', np.nan)),
        'ols_spend_p': float(coefs.get('log_spend', {}).get('p', np.nan)),
        'ols_enroll_t': float(coefs.get('log_enroll', {}).get('t', np.nan)),
        'ols_enroll_p': float(coefs.get('log_enroll', {}).get('p', np.nan)),
        'ols_private_t': float(coefs.get('is_private', {}).get('t', np.nan)),
        'ols_private_p': float(coefs.get('is_private', {}).get('p', np.nan)),
      }
    )
    net_sub = done.dropna(subset=['football_net'])
    if len(net_sub) >= MIN_OLS_N and net_sub['football_net'].nunique() > 1:
      r_nm, p_nm = stats.pearsonr(net_sub['football_net'], net_sub[MARGIN])
      summary['r_fb_net_margin'] = float(r_nm)
      summary['p_fb_net_margin'] = float(p_nm)
    sh_sub = done.dropna(subset=['fb_share_dept'])
    if len(sh_sub) >= MIN_OLS_N and sh_sub['fb_share_dept'].nunique() > 1:
      r_sm, p_sm = stats.pearsonr(sh_sub['fb_share_dept'], sh_sub[MARGIN])
      summary['r_fb_share_margin'] = float(r_sm)
      summary['p_fb_share_margin'] = float(p_sm)

  return sector_table, small_campus, summary


def variance_decomposition(
  panel: pd.DataFrame,
  draft_picks: pd.DataFrame | None,
  season: int,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
  """Runs a unified multi-factor horse-race explaining point margin.

  Evaluates seven dimensions on one complete-case completed-seasons sample
  (excluding the in-progress ``season`` so partial records never leak),
  reporting standalone ``R^2``, incremental ``Delta R^2`` added on top of
  budget + Power-4 tier, and standardized joint-model betas with 95% CIs
  for both a **Preseason-only** model and a **Full-season** model.

  Args:
    panel (pd.DataFrame): Multi-season analysis panel.
    draft_picks (pd.DataFrame | None): Output of
      :func:`cfbmoney.sources.draft.load_draft_picks`.
    season (int): Current (in-progress) season excluded from the fit.

  Returns:
    tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]: Factor ``R^2``
    table, standardized betas table, and headline summary dict.
  """
  empty = pd.DataFrame()
  if panel.empty or 'passer_rating' not in panel.columns:
    return empty, empty, {}

  df = _attach_draft_features(panel, draft_picks)
  df['log_spend'] = np.log10(df[MONEY].where(df[MONEY] > 0))
  df['log_draft_3yr'] = np.log1p(df['draft_value_3yr'])
  df['is_power'] = _is_power_mask(df).astype(float)
  df['is_private'] = _is_private_mask(df).astype(float)
  if 'undergrad_enrollment' in df.columns:
    df['log_enroll'] = np.log10(
      df['undergrad_enrollment'].where(df['undergrad_enrollment'] > 0)
    )
  else:
    df['log_enroll'] = np.nan

  prior = df[['season', 'school', MARGIN]].copy()
  prior['season'] = prior['season'] + 1
  df = df.merge(
    prior.rename(columns={MARGIN: 'prior_margin'}),
    on=['season', 'school'],
    how='left',
  )

  completed = (
    df[df['season'] < season].dropna(subset=[MARGIN] + _FULL_COLS).copy()
  )
  if len(completed) < MIN_OLS_N:
    return empty, empty, {}

  base_cols = ['log_spend', 'is_power']
  base_r2, _ = _ols_stats(completed, MARGIN, base_cols)
  pre_r2, pre_betas = _ols_stats(
    completed, MARGIN, _PRESEASON_COLS, standardize=True
  )
  full_r2, full_betas = _ols_stats(
    completed, MARGIN, _FULL_COLS, standardize=True
  )
  if pd.isna(pre_r2) or pd.isna(full_r2):
    return empty, empty, {}

  factor_rows = []
  for label, cols, stage in FACTOR_SPECS:
    solo_r2, _ = _ols_stats(completed, MARGIN, list(cols))
    extra = [c for c in cols if c not in base_cols]
    if extra:
      comb_r2, _ = _ols_stats(completed, MARGIN, base_cols + extra)
      delta_r2 = max(0.0, float(comb_r2 - base_r2))
    else:
      delta_r2 = 0.0
    factor_rows.append(
      {
        'dimension': label,
        'stage': stage,
        'solo_r2': float(solo_r2),
        'delta_over_budget_tier': float(delta_r2),
      }
    )
  factors = pd.DataFrame(factor_rows)

  beta_rows = []
  for model_name, col_list, stats_map in (
    ('preseason', _PRESEASON_COLS, pre_betas),
    ('full_season', _FULL_COLS, full_betas),
  ):
    for col in col_list:
      item = stats_map.get(col)
      if not item:
        continue
      beta_rows.append(
        {
          'model': model_name,
          'feature': col,
          'label': BETA_LABELS.get(col, col),
          'beta': item['coef'],
          'se': item['se'],
          'ci95': item['ci95'],
          't': item['t'],
          'p': item['p'],
        }
      )
  betas = pd.DataFrame(beta_rows)

  summary = {
    'n': float(len(completed)),
    'first_season': float(completed['season'].min()),
    'last_season': float(completed['season'].max()),
    'base_r2': float(base_r2),
    'preseason_r2': float(pre_r2),
    'full_r2': float(full_r2),
    'unexplained_r2': float(max(0.0, 1.0 - full_r2)),
  }
  return factors, betas, summary
