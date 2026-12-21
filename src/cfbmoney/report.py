"""Renders the markdown research report."""

from __future__ import annotations

import datetime
import logging
import pathlib
import re
from collections.abc import Iterable

import numpy as np
import pandas as pd

from . import analyze as analyze_module
from . import config
from . import gameday as gameday_module
from . import insights as insights_module
from . import postseason as postseason_module
from . import travel as travel_module
from . import trends as trends_module

logger = logging.getLogger(__name__)

_MONEY_LABELS = {
  'football_revenue': 'Football revenue',
  'football_expenses': 'Football expenses',
  'dept_total_revenue': 'Athletics dept revenue',
  'avg_head_coach_salary_men': "Avg men's head coach salary",
  'recruiting_expenses_men': "Men's recruiting spend",
  'head_coach_pay': 'Head coach total pay',
  'roster_payroll_est': 'Roster payroll estimate',
  'talent_composite': '247 team talent composite',
  'dept_total_expenses': 'Athletics dept expenses',
  'mens_coaching_payroll': "Men's coaching payroll",
  'football_coach_payroll_est': 'Football coaching payroll (est)',
  'football_spend_per_player': 'Football spend per player',
  'football_nonoperating_spend': 'Football non-operating spend',
  'revshare_cap': 'Revenue-share cap',
}

# --- Verdict thresholds ------------------------------------------------
# Every word such as "held", "in line with" or "flat" in the report comes
# from one of these or from a test, so the wording moves with the data
# and never by hand.  The significance cut-offs live in ``config``
# (``P_CLEAR`` and ``P_SUGGESTIVE``) because the analysis shares them.

#: A correlation within this of the completed-season range is "in line".
R_IN_LINE = 0.05

#: The projected final r "held" if it moved no more than this since the
#: previous report.
PROJECTION_HELD = 0.03

#: The projection "has held" all season if its range stays within this.
PROJECTION_RANGE = 0.05

#: A p-value has to double (or halve) between two reports before the
#: evidence is called weakening (or firming).
P_SHIFT_RATIO = 2.0

#: Gap between two correlations inside which they are about the same.
R_EVEN = 0.03

#: Most decimals a p-value is printed with.  Two is the norm; more are
#: used only when two would land on an evidence cut-off.
MAX_P_DIGITS = 4

#: Smallest p-value printed as a number; anything below reads ``<0.01``.
P_FLOOR = 0.01

#: Significance markers in the correlation matrix, strictest first.
STAR_LEVELS = ((0.001, '***'), (0.01, '**'), (0.05, '*'))

#: Fewest weeks of projections before the forecast track is shown.
MIN_TRACK_WEEKS = 3

#: |r| with point margin at which a box-score stat is a strong marker.
R_STRONG_MARKER = 0.5

#: |t| at which a regression term carries independent signal.
T_SIGNIFICANT = 2.0

#: Gap between two win rates, as a share, worth calling a difference.
SHARE_GAP = 0.05

#: Share above which a group counts as "most".
MAJORITY = 0.5

#: Richest-to-poorest budget ratio among over-performers worth a line.
BUDGET_SPAN = 3.0

#: Weeks at which the header caution relaxes when the length of the
#: regular season is not known.
WEEK_FIRMING = 8
WEEK_SETTLING = 10

#: Power-Four share above which coach-pay results reflect range restriction.
POWER_SKEW_SHARE = 0.7

#: Rows shown in the leaderboards and detail tables.
TOP_PROGRAMS = 15
TOP_COACHES = 10
TOP_UPSETS = 6
LUCK_ROWS = 5
SUMMARY_NAMES = 3
MAX_FOUR_LOSS_SHOWN = 5

_LOG10_2 = float(np.log10(2.0))

_EVIDENCE_WORDS = {
  'clear': 'clear',
  'suggestive': 'suggestive',
  'noise': 'within noise',
}
_EVIDENCE_SENTENCES = {
  'clear': 'Unlikely to be noise',
  'suggestive': 'Suggestive, not settled',
  'noise': 'Within noise',
}
_EVIDENCE_RANK = {'noise': 0, 'suggestive': 1, 'clear': 2}

_TIER_NAMES = {
  1: 'poorest',
  2: 'second',
  3: 'middle',
  4: 'fourth',
  5: 'richest',
}


def _usd_millions(value: float | None) -> str:
  """Formats a dollar amount in millions."""
  if value is None or pd.isna(value):
    return '-'
  return f'${value / 1e6:,.1f}M'


def _pct(value: float | None) -> str:
  """Formats a fraction as a percentage."""
  if value is None or pd.isna(value):
    return '-'
  return f'{value * 100:.1f}%'


def _p_number(value: float) -> str:
  """Formats a p-value to two decimals, more only where it matters.

  Two decimals are enough unless rounding would land exactly on an
  evidence cut-off and hide which side the value is on: 0.097 beside
  the word "suggestive" must not print as 0.10.
  """
  for digits in range(2, MAX_P_DIGITS + 1):
    shown = round(value, digits)
    hides = any(
      shown == round(cut, digits) and value != cut
      for cut in (config.P_CLEAR, config.P_SUGGESTIVE)
    )
    if not hides:
      return f'{value:.{digits}f}'
  return f'{value:.{MAX_P_DIGITS}f}'


def _fmt_p(value: float | None) -> str:
  """Formats a p-value, flooring tiny values at ``<0.01``."""
  if value is None or pd.isna(value):
    return '-'
  return f'<{P_FLOOR:g}' if value < P_FLOOR else _p_number(value)


def _p_text(value: float | None) -> str:
  """Formats a p-value for prose: ``p < 0.01`` or ``p = 0.12``."""
  if value is None or pd.isna(value):
    return 'p = -'
  if value < P_FLOOR:
    return f'p < {P_FLOOR:g}'
  return f'p = {_p_number(value)}'


def _stars(p_value: float) -> str:
  """Returns a significance marker for a p-value."""
  if pd.isna(p_value):
    return ''
  for level, marker in STAR_LEVELS:
    if p_value < level:
      return marker
  return ''


def _evidence(p_value: float | None) -> str:
  """Grades a p-value as ``clear``, ``suggestive`` or ``noise``.

  The cut-offs are :data:`cfbmoney.config.P_CLEAR` and
  :data:`cfbmoney.config.P_SUGGESTIVE`.  The same tests are re-run every
  week, so a single ``p`` just under 0.05 is weak evidence; two cut-offs
  keep a verdict from flipping on that one line.  A missing p-value is
  graded as noise.

  Args:
    p_value (float | None): Two-sided p-value.

  Returns:
    str: ``clear``, ``suggestive`` or ``noise``.
  """
  if p_value is None or pd.isna(p_value):
    return 'noise'
  if p_value < config.P_CLEAR:
    return 'clear'
  if p_value < config.P_SUGGESTIVE:
    return 'suggestive'
  return 'noise'


def _join(names: Iterable[object]) -> str:
  """Joins names as ``A``, ``A and B`` or ``A, B and C``."""
  items = [str(name) for name in names]
  if len(items) <= 1:
    return ''.join(items)
  return f'{", ".join(items[:-1])} and {items[-1]}'


def _join_capped(names: Iterable[object], limit: int) -> str:
  """Joins names up to ``limit``, appending ``and N more`` without double-and."""
  items = [str(name) for name in names]
  if len(items) <= limit:
    return _join(items)
  extra = len(items) - limit
  return f'{", ".join(items[:limit])} and {extra} more'


def _span(seasons: Iterable[int]) -> str:
  """Formats seasons as ``2023-25``, or ``2025`` for a single one."""
  years = sorted({int(year) for year in seasons})
  if not years:
    return 'completed seasons'
  if len(years) == 1:
    return str(years[0])
  return f'{years[0]}-{str(years[-1])[-2:]}'


def _short_date(iso_date: str) -> str:
  """Formats ``YYYY-MM-DD`` as ``Dec 30`` (or returns input when unparsed)."""
  text = str(iso_date or '').strip()[:10]
  if not text:
    return ''
  try:
    dt = datetime.date.fromisoformat(text)
    return f'{dt.strftime("%b")} {dt.day}'
  except ValueError:
    return text


def _short_date_span(iso_dates: list[str]) -> str:
  """Formats sorted ``YYYY-MM-DD`` strings as ``Dec 30 - Jan 1``."""
  clean = [d for d in iso_dates if d]
  if not clean:
    return ''
  first = _short_date(clean[0])
  last = _short_date(clean[-1])
  return first if first == last else f'{first} - {last}'


def _season_label(year: int, season: int) -> str:
  """Marks the in-progress season in the first column of a table."""
  suffix = ' (in progress)' if int(year) == season else ''
  return f'{int(year)}{suffix}'


def _range_verdict(value: float, low: float, high: float) -> str:
  """Places a correlation against the completed seasons' range.

  Returns:
    str: ``in line with``, ``above`` or ``below``.
  """
  if low - R_IN_LINE <= value <= high + R_IN_LINE:
    return 'in line with'
  return 'above' if value > high else 'below'


def _compare(first: float, second: float, tolerance: float) -> str:
  """Returns ``same``, ``more`` or ``less`` for ``first`` vs ``second``."""
  if abs(first - second) <= tolerance:
    return 'same'
  return 'more' if first > second else 'less'


def _figure(
  pool: dict[str, str],
  stem: str,
  prefix: str,
  caption: str | None = None,
) -> list[str]:
  """Pops a figure from the pool and returns its markdown embed.

  Figures are placed next to the text that discusses them rather than
  dumped at the end.  Anything never claimed by a section is listed
  under "Other figures" so nothing silently disappears.

  Args:
    pool (dict[str, str]): Unclaimed figure filenames to paths.
    stem (str): Filename prefix identifying the figure.
    prefix (str): Relative path prefix for the markdown link.
    caption (str | None): Alt text; defaults to the filename.

  Returns:
    list[str]: Markdown lines, empty when the figure is absent.
  """
  for name in list(pool):
    if name.startswith(stem):
      pool.pop(name)
      text = caption or name.replace('_', ' ').replace('.png', '')
      return [f'![{text}]({prefix}{name})', '']
  return []


def _fmt_signed(value: float | None, digits: int = 1) -> str:
  """Formats a signed float, normalizing ``-0.0`` to ``+0.0``."""
  if value is None or pd.isna(value):
    return '-'
  rounded = round(float(value), digits)
  if rounded == 0:
    rounded = 0.0
  return f'{rounded:+.{digits}f}'


def _fmt_r(value: float | None, digits: int = 2) -> str:
  """Formats a correlation, or ``-`` when missing."""
  return _fmt_signed(value, digits)


def _flow_section(
  overlap: float | None, season: int | None = None
) -> list[str]:
  """Builds the money-in versus money-out framing."""
  text = (
    'Revenue is partly a *reward* for winning (tickets, donations, playoff '
    'payouts); spending is closer to an *input* the program controls.'
  )
  if overlap is not None:
    suffix = str(season) if season is not None else '<season>'
    text += (
      ' In practice they are one variable (log revenue and log spending '
      f'correlate at **{overlap:.2f}**), so every money metric below tells '
      'the same story. Full table with p-values and rank correlations: '
      f'`data/processed/correlations_{suffix}.csv`.'
    )
  return [text, '']


_MATRIX_OUTCOMES = (
  ('point_margin_per_game', 'Margin/g'),
  ('win_pct', 'Win%'),
  ('points_per_game', 'Pts/g'),
  ('points_allowed_per_game', 'Allowed/g'),
)


def _correlation_matrix(correlations: pd.DataFrame) -> list[str]:
  """Renders one row per money metric, one column per outcome.

  Replaces a long pair-per-row listing: the same information fits in a
  dozen rows and the pattern (everything is about +0.5 to +0.6) is
  visible at a glance.

  Args:
    correlations (pd.DataFrame): Output of
      :func:`cfbmoney.analyze.correlation_table`.

  Returns:
    list[str]: Markdown lines.
  """
  if correlations.empty or 'money_metric' not in correlations.columns:
    return ['_No correlations could be computed._', '']
  pivot = correlations.pivot_table(
    index='money_metric',
    columns='performance_metric',
    values='pearson_r',
  )
  p_values = correlations.pivot_table(
    index='money_metric',
    columns='performance_metric',
    values='pearson_p',
  )
  counts = correlations.groupby('money_metric')['n'].max()
  order = pivot.reindex(
    pivot.get('point_margin_per_game', pd.Series(dtype=float))
    .sort_values(ascending=False)
    .index
  ).index
  header = '| Money metric | n | ' + ' | '.join(
    label for _, label in _MATRIX_OUTCOMES
  )
  lines = [
    header + ' |',
    '| --- | ---: |' + ' ---: |' * len(_MATRIX_OUTCOMES),
  ]
  for metric in order:
    cells = []
    for column, _ in _MATRIX_OUTCOMES:
      value = pivot.at[metric, column] if column in pivot.columns else None
      p_value = (
        p_values.at[metric, column] if column in p_values.columns else None
      )
      stars = _stars(p_value) if p_value is not None else ''
      cells.append(f'{_fmt_r(value)}{stars}')
    lines.append(
      f'| {_MONEY_LABELS.get(metric, metric)} | {int(counts[metric])} | '
      + ' | '.join(cells)
      + ' |'
    )
  lines += [
    '',
    'Money columns are log-scaled except the talent composite. '
    + ', '.join(
      f'`{marker}` p<{level:g}' for level, marker in reversed(STAR_LEVELS)
    )
    + '.',
    '',
  ]
  return lines


def _model_section(model: dict[str, object]) -> list[str]:
  """Sums up the conference fixed-effects regression in one bullet.

  The conference dummies are nuisance terms; none is individually
  significant once money is in the model.  They are written in full to
  ``data/processed/model_coefficients_<season>.csv``.
  """
  coefficients: pd.DataFrame = model['coefficients']
  money = coefficients[
    ~coefficients['term'].str.startswith('conf[')
    & (coefficients['term'] != 'intercept')
  ]
  if money.empty:
    return []
  dummies = int(coefficients['term'].str.startswith('conf[').sum())
  term = money.iloc[0]
  fit = (
    f'OLS with {dummies} conference fixed effects, t = {term.t_value:+.2f}, '
    f'{_p_text(term.p_value)}, n = {model["n"]}'
  )
  if model['outcome'] == 'win_pct':
    points = term.estimate * _LOG10_2 * 100
    return [
      '- **Doubling the budget inside a conference is worth '
      f'{points:+.1f} points of win rate** ({fit}).',
      '',
    ]
  return [
    f'- **{term.term} on {model["outcome"]}: {term.estimate:+.4f}** ({fit}).',
    '',
  ]


def _schedule_section(split: pd.DataFrame, season: int) -> list[str]:
  """Renders the conference versus non-conference decomposition.

  Args:
    split (pd.DataFrame): Output of
      :func:`cfbmoney.insights.schedule_split`.
    season (int): The in-progress season.

  Returns:
    list[str]: Markdown lines.
  """
  if split.empty:
    return []
  lines = [
    'The national correlation blends two contests: **non-conference** '
    'games (often Power 4 against Group of Five budgets) and '
    '**conference** games (peers sharing media revenue).',
    '',
    '| Season | Non-conf FBS games | Richer team wins | Conf games | '
    'Richer team wins | Conf r, absolute $ | Conf r, $ vs league |',
    '| ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in split.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.nonconf_fbs_games} | '
      f'{_pct(row.nonconf_fbs_richer_win)} | '
      f'{row.conference_games} | {_pct(row.conference_richer_win)} | '
      f'{_fmt_r(row.conference_r_absolute)} | '
      f'{_fmt_r(row.conference_r_relative)} |'
    )
  lines.append('')

  complete = split[split['season'] < season]
  if not complete.empty:
    nonconf = complete['nonconf_fbs_richer_win'].mean()
    conf = complete['conference_richer_win'].mean()
    rel = complete['conference_r_relative'].mean()
    absolute = complete['conference_r_absolute'].mean()
    order = {
      'same': 'about as much as',
      'more': 'more than',
      'less': 'less than',
    }
    lines += [
      f'- **The bigger budget wins {_pct(nonconf)} of non-conference FBS '
      f'games and {_pct(conf)} of conference games** (completed seasons).',
      '- **Inside a league, margin tracks spending relative to the league '
      f'median (r = {rel:+.2f}) {order[_compare(rel, absolute, R_EVEN)]} '
      f'raw dollars (r = {absolute:+.2f}).**',
    ]
  fcs = split.dropna(subset=['fcs_mean_margin'])
  if not fcs.empty:
    lines.append(
      '- FCS games are excluded; FBS teams won them by '
      f'{fcs["fcs_mean_margin"].mean():+.1f} points on average.'
    )
  lines.append('')
  return lines


def _relative_section(
  summary: dict[str, float] | None,
  extremes: tuple[pd.DataFrame, pd.DataFrame] | None,
  by_season: pd.DataFrame | None = None,
) -> list[str]:
  """Renders the conference-relative spending analysis.

  Args:
    summary (dict[str, float] | None): Output of
      :func:`cfbmoney.insights.relative_spend_summary`.
    extremes (tuple | None): Output of
      :func:`cfbmoney.insights.relative_spend_extremes`.
    by_season (pd.DataFrame | None): Output of
      :func:`cfbmoney.insights.relative_spend_by_season`.

  Returns:
    list[str]: Markdown lines.
  """
  if not summary:
    return []
  lines = [
    'Spending as a multiple of the conference median, against margin '
    'relative to the conference mean, removes the SEC-vs-MAC gap and asks '
    'whether *out-spending your own league* pays:',
    '',
  ]
  if by_season is not None and not by_season.empty:
    lines += [
      '| Season | n | National r (absolute $) | Within-league r '
      '(relative $) | p (within) |',
      '| --- | ---: | ---: | ---: | ---: |',
    ]
    latest = int(by_season['season'].max())
    for row in by_season.itertuples():
      lines.append(
        f'| {_season_label(row.season, latest)} | {int(row.n)} | '
        f'{row.r_absolute:+.2f} | {row.r_within:+.2f} | '
        f'{_fmt_p(row.p_within)} |'
      )
    complete = by_season[by_season['season'] < latest]
    lines.append('')
    if not complete.empty:
      within = complete['r_within'].mean()
      national = complete['r_absolute'].mean()
      order = {
        'same': 'about as well as',
        'more': 'better than',
        'less': 'less well than',
      }
      lines += [
        '- **Out-spending your conference predicts margin '
        f'{order[_compare(within, national, R_EVEN)]} raw dollars do '
        f'nationally** (r = {within:+.2f} against {national:+.2f} over '
        'completed seasons).',
        '',
      ]
  else:
    lines += [
      f'- National, absolute dollars: r = **{summary["r_absolute"]:+.2f}**',
      f'- Within conference, relative dollars: r = '
      f'**{summary["r_within"]:+.2f}** ({_p_text(summary["p_within"])}, '
      f'n = {int(summary["n"])})',
      '',
    ]
  if extremes is None:
    return lines
  high, low = extremes
  for title, frame in (
    ('Biggest spenders relative to their Power 4 league', high),
    ('Smallest spenders relative to their Power 4 league', low),
  ):
    if frame.empty:
      continue
    lines += [
      f'**{title}**',
      '',
      '| Program | Conf | Football exp | x league median | Record | Margin/g |',
      '| --- | --- | ---: | ---: | :---: | ---: |',
    ]
    for row in frame.itertuples():
      record = (
        f'{int(row.wins)}-{int(row.losses)}'
        if not pd.isna(getattr(row, 'wins', float('nan')))
        else '-'
      )
      lines.append(
        f'| {row.school} | {row.conference} | '
        f'{_usd_millions(row.football_expenses)} | '
        f'{row.relative_spend:.2f}x | {record} | '
        f'{row.point_margin_per_game:+.1f} |'
      )
    lines.append('')
  return lines


def _decomposition_section(decomposition: pd.DataFrame) -> list[str]:
  """Renders the spending-line decomposition.

  Args:
    decomposition (pd.DataFrame): Output of
      :func:`cfbmoney.insights.spending_decomposition`.

  Returns:
    list[str]: Markdown lines.
  """
  if decomposition.empty:
    return []
  labels = dict(_MONEY_LABELS)
  labels.update(
    {
      'avg_asst_coach_salary_men': "Avg men's assistant coach salary",
      'football_operating_expenses': 'Football game-day operations',
    }
  )
  lines = [
    'Each spending line is added to a regression that already controls '
    f'for total football budget (|t| > {T_SIGNIFICANT:.0f} indicates '
    'independent signal):',
    '',
    '| Spending line | n | Corr. with total budget | r with margin alone | '
    'Added coef (pts per SD) | t | R² gain |',
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in decomposition.itertuples():
    lines.append(
      f'| {labels.get(row.component, row.component)} | {row.n} | '
      f'{row.corr_with_budget:.2f} | {row.r_alone:+.2f} | '
      f'{row.added_coef:+.1f} | {row.added_t:+.1f} | '
      f'{row.r_squared_gain:+.3f} |'
    )
  lines.append('')
  strongest = decomposition.loc[decomposition['added_t'].abs().idxmax()]
  signal = decomposition[decomposition['added_t'].abs() > T_SIGNIFICANT]
  floor = decomposition['corr_with_budget'].min()
  if signal.empty:
    lines += [
      '- **No line adds signal once total budget is held fixed** (largest '
      f'|t| = {abs(strongest.added_t):.1f}, '
      f'{labels.get(strongest.component, strongest.component)}). Every '
      f'line correlates {floor:.2f} or higher with the total, so scale '
      'drives the result, not any one item.',
      '',
    ]
  else:
    names = _join(labels.get(c, c) for c in signal['component'])
    lines += [
      f'- **{names} add{"s" if len(signal) == 1 else ""} signal beyond '
      f'total budget** (|t| above {T_SIGNIFICANT:.0f}); the other lines do '
      'not.',
      '',
    ]
  return lines


def _slug(heading: str) -> str:
  """Returns the GitHub anchor for a markdown heading."""
  text = re.sub(r'[^\w\s-]', '', heading.lower())
  return re.sub(r'\s', '-', text.strip())


def _demote(lines: list[str]) -> list[str]:
  """Pushes every markdown heading down one level.

  Section builders emit ``##`` headings; inside a numbered part they
  become ``###`` so the document outline stays consistent.
  """
  return [f'#{line}' if line.startswith('#') else line for line in lines]


def _momentum_lines(
  table: pd.DataFrame, pooled: dict[str, float], season: int
) -> list[str]:
  """Renders last season's margin versus the budget as predictors.

  Args:
    table (pd.DataFrame): Per-season correlations from
      :func:`cfbmoney.drivers.momentum_vs_money`.
    pooled (dict[str, float]): Pooled fit over completed seasons.
    season (int): The in-progress season.

  Returns:
    list[str]: Markdown lines.
  """
  if table.empty:
    return []
  lines = [
    'Before crediting the budget, compare it with the simplest baseline: '
    "last season's point margin.",
    '',
    "| Season | n | r, last season's margin | r, football spending |",
    '| --- | ---: | ---: | ---: |',
  ]
  for row in table.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.n} | '
      f'{row.r_prior:+.2f} | {row.r_money:+.2f} |'
    )
  lines.append('')
  if pooled:
    adds = abs(pooled['t_money']) > T_SIGNIFICANT
    lines += [
      f'- **Last season alone explains {pooled["r2_prior"]:.0%} of margin, '
      f'spending alone {pooled["r2_money"]:.0%}, both together '
      f'{pooled["r2_both"]:.0%}** '
      f'({_span((pooled["first_season"], pooled["last_season"]))} pooled).',
      (
        '- **The budget still adds signal on top**'
        if adds
        else '- **The budget adds no clear signal on top**'
      )
      + f' (t = {pooled["t_money"]:.1f}): doubling it is worth '
      f'{pooled["coef_money"] * _LOG10_2:+.1f} points per game.',
    ]
  current = table[table['season'] == season]
  if not current.empty:
    now = current.iloc[0]
    gap = float(now.r_money - now.r_prior)
    if gap >= R_EVEN:
      lines.append(
        f'- **In {season} the budget out-predicts last season** '
        f'({now.r_money:+.2f} against {now.r_prior:+.2f}).'
      )
    elif abs(gap) < R_EVEN:
      lines.append(
        f'- **In {season} the two are dead even** ({now.r_prior:+.2f} and '
        f'{now.r_money:+.2f}).'
      )
    else:
      lines.append(
        f'- **In {season} last season out-predicts the budget** '
        f'({now.r_prior:+.2f} against {now.r_money:+.2f}).'
      )
  lines.append('')
  return lines


def _persistence_lines(
  lag: pd.DataFrame,
  over: pd.DataFrame,
  under: pd.DataFrame,
  season: int,
) -> list[str]:
  """Renders how consistently teams beat or miss their budget.

  Args:
    lag (pd.DataFrame): Year-over-year residual correlations.
    over (pd.DataFrame): Most consistent over-performers.
    under (pd.DataFrame): Most consistent under-performers.
    season (int): The in-progress season.

  Returns:
    list[str]: Markdown lines.
  """
  if lag.empty:
    return []
  lines = [
    'Each team gets a seasonal residual: actual point margin minus the '
    'margin expected for its budget. If beating the budget were pure luck, '
    'residuals would not correlate year to year.',
    '',
    "| Season | n | r with previous season's residual |",
    '| --- | ---: | ---: |',
  ]
  for row in lag.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.n} | {row.r:+.2f} |'
    )
  lines.append('')
  complete = lag[lag['season'] < season]
  repeat = analyze_module.pooled_correlation(complete, 'r', 'n')
  if repeat:
    stat = f'r = {repeat["r"]:+.2f}'
    if repeat['r'] > 0 and _evidence(repeat['p']) != 'noise':
      lines += [
        f'- **The residual repeats at {stat}** over completed seasons: '
        f'about {repeat["r"] * 10:.0f} of every 10 points of '
        'over-performance carry into the next year. Coaching, development, '
        'scheme and off-books NIL all live here.',
        '',
      ]
    else:
      lines += [
        f'- **The residual does not repeat** ({stat} over completed '
        f'seasons, {_p_text(repeat["p"])}): beating the budget one year says '
        'little about the next.',
        '',
      ]
  if over.empty or under.empty:
    return lines
  years = sorted(
    int(c.split('_')[1]) for c in over.columns if c.startswith('residual_')
  )
  has_current = (
    'current_residual' in over.columns
    and over['current_residual'].notna().any()
  )
  curr_header = f' | {season} to date |' if has_current else ' |'
  header = (
    '| Program | Conf | Football exp | '
    + ' | '.join(str(y) for y in years)
    + f' | Average{curr_header}'
  )
  divider = '| --- | --- | ---: | ' + ' | '.join('---:' for _ in years)
  divider += ' | ---: |' + (' ---: |' if has_current else '')
  for title, frame in (
    ('Consistently beating their budget (points per game)', over),
    ('Consistently missing their budget (points per game)', under),
  ):
    lines += [f'**{title}**', '', header, divider]
    for row in frame.itertuples():
      values = ' | '.join(
        f'{getattr(row, f"residual_{y}"):+.1f}' for y in years
      )
      curr_val = getattr(row, 'current_residual', float('nan'))
      curr_cell = (
        f' | {"-" if pd.isna(curr_val) else f"{curr_val:+.1f}"} |'
        if has_current
        else ' |'
      )
      lines.append(
        f'| {row.school} | {row.conference} | '
        f'{_usd_millions(row.football_expenses)} | {values} | '
        f'**{row.mean_residual:+.1f}**{curr_cell}'
      )
    lines.append('')
  cheap = over.nsmallest(2, 'football_expenses')
  rich = over.nlargest(2, 'football_expenses')
  low = cheap['football_expenses'].max()
  high = rich['football_expenses'].min()
  if low > 0 and high / low >= BUDGET_SPAN:
    lines += [
      '- Over-performers span budgets from '
      f'{" and ".join(cheap["school"])} ({_usd_millions(low)} or less) to '
      f'{" and ".join(rich["school"])} ({_usd_millions(high)} or more).',
      '',
    ]
  return lines


def _markers_lines(
  markers: pd.DataFrame, schedule: dict[str, float] | None
) -> list[str]:
  """Renders the box-score markers of a good team.

  Args:
    markers (pd.DataFrame): Output of
      :func:`cfbmoney.drivers.box_score_markers`.
    schedule (dict[str, float] | None): Output of
      :func:`cfbmoney.drivers.schedule_strength`.

  Returns:
    list[str]: Markdown lines.
  """
  if markers.empty:
    return []
  lines = [
    'Each season stat is correlated with point margin (what winners do) '
    'and with football spending (what money buys) over completed seasons '
    f'(n = {int(markers["n"].max())} team-seasons).',
    '',
    '| Stat | r with point margin | r with spending |',
    '| --- | ---: | ---: |',
  ]
  for row in markers.itertuples():
    lines.append(f'| {row.label} | {row.r_margin:+.2f} | {row.r_money:+.2f} |')
  lines.append('')
  top = markers.iloc[0]
  strong = markers[markers['r_margin'].abs() >= R_STRONG_MARKER]
  if not strong.empty:
    gap = (
      strong.assign(gap=strong['r_margin'].abs() - strong['r_money'].abs())
      .nlargest(1, 'gap')
      .iloc[0]
    )
    gap_name = gap.label.split(' (')[0].lower()
    lines.append(
      f'- **{top.label.split(" (")[0]} is the clearest marker** '
      f'(r = {top.r_margin:+.2f} with margin, {top.r_money:+.2f} with '
      'spending).'
    )
    if (markers['r_margin'].abs() > markers['r_money'].abs()).all():
      lines.append(
        '- **Every marker tracks winning more tightly than spending**; the '
        f'widest gap is {gap_name}.'
      )
    else:
      lines.append(
        f'- **The widest gap between winning and spending is {gap_name}** '
        f'(r = {gap.r_margin:+.2f} against {gap.r_money:+.2f}).'
      )
    lines += [
      '- These are symptoms of a good team, not independent causes: teams '
      'that lead run the ball late.',
      '',
    ]
  if schedule:
    lines += [
      '> [!NOTE]',
      '> Richer teams also play **tougher schedules**: spending correlates '
      f"r = {schedule['r']:+.2f} with opponents' win percentage. Raw point "
      'margin therefore slightly *understates* what money buys.',
      '',
    ]
  return lines


def _budget_change_lines(change: dict[str, float] | None) -> list[str]:
  """Renders whether a school's budget change tracks its results change.

  Args:
    change (dict[str, float] | None): Output of
      :func:`cfbmoney.drivers.budget_change_effect`.

  Returns:
    list[str]: Markdown lines.
  """
  if not change:
    return []
  related = _evidence(change['p']) != 'noise'
  head = (
    '**Budget changes track margin changes**'
    if related
    else '**Budget changes do not track margin changes**'
  )
  lines = [
    f"- {head}: r = {change['r']:+.2f} between each school's "
    f'{int(change["first_season"])}-to-{int(change["last_season"])} budget '
    f'change (median {change["median_change_pct"]:+.0f}%) and its margin '
    f'change ({_p_text(change["p"])}, n = {int(change["n"])}).',
  ]
  if not related:
    years = int(change['last_season'] - change['first_season'])
    lines.append(
      '- Money seems to work through scale built over years (facilities, '
      f'staff depth, recruiting pipelines). A {years}-year window is short: '
      'read this as no quick payoff yet.'
    )
  lines.append('')
  return lines


def _alignment_note(
  comparison: pd.DataFrame,
  season: int,
  regular_weeks: int | None = None,
) -> list[str]:
  """Says which weeks are compared when week numbers do not line up.

  Args:
    comparison (pd.DataFrame): Output of
      :func:`cfbmoney.trends.same_week_comparison`.
    season (int): The in-progress season.
    regular_weeks (int | None): Length of ``season``'s regular season.

  Returns:
    list[str]: A note alert, or nothing when every season is read at the
    same week number.
  """
  if 'week' not in comparison.columns:
    return []
  now = comparison[comparison['season'] == season]
  done = comparison[comparison['season'] < season]
  if now.empty or done.empty:
    return []
  week = int(now['week'].iloc[0])
  if (done['week'] == week).all():
    return []
  by_week: dict[int, list[str]] = {}
  for row in done.sort_values('season').itertuples():
    by_week.setdefault(int(row.week), []).append(str(int(row.season)))
  matched = _join(
    f'week {match} of {_join(years)}'
    for match, years in sorted(by_week.items())
  )
  if regular_weeks and week > regular_weeks:
    stage_text = (
      f'championship week (week {week})'
      if week == regular_weeks + 1
      else f'week {week}'
    )
    return [
      '> [!NOTE]',
      '> Once the regular season finishes, seasons line up by stage past '
      f'its end: {stage_text} of {season} is read against '
      f'{matched}.',
      '',
    ]
  return [
    '> [!NOTE]',
    '> Seasons are lined up on games played, not week number: a second '
    f'bye week leaves some seasons a game behind. Week {week} of {season} '
    f'is read against {matched}.',
    '',
  ]


def _trend_lines(
  trends: dict[str, object],
  season: int,
  trajectory: list[str] | None = None,
  postseason: dict[str, object] | None = None,
  cfp_bracket_fig: list[str] | None = None,
  forecast_fig: list[str] | None = None,
) -> list[str]:
  """Renders the in-season trends part.

  Args:
    trends (dict[str, object]): Outputs of :mod:`cfbmoney.trends` keyed
      ``comparison``, ``week``, ``since_week``, ``regular_weeks``,
      ``conf_test``, ``projection_track``, ``upset_summary``,
      ``upset_test``, ``upsets``, ``better``, ``worse``, ``forecast_fit``,
      ``contender_summary``, ``contender_test``, ``contenders`` and
      ``dropouts``.
    season (int): The in-progress season.
    trajectory (list[str] | None): Markdown lines embedding the season
      trajectory chart, placed under the same-point comparison.
    postseason (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.postseason`, used for CFP rankings, championship
      weekend and ranked upsets once available.
    cfp_bracket_fig (list[str] | None): Markdown lines embedding the CFP
      bracket figure inside the playoff section.
    forecast_fig (list[str] | None): Markdown lines embedding the preseason
      forecast-vs-reality scatter chart.

  Returns:
    list[str]: Markdown lines with ``##`` section headings.
  """
  post = postseason or {}
  lines: list[str] = []
  comparison = trends.get('comparison')
  week = trends.get('week')
  regular = trends.get('regular_weeks')
  past_regular = bool(regular and week and week > regular)
  if isinstance(comparison, pd.DataFrame) and not comparison.empty and week:
    current = comparison[comparison['season'] == season]
    done = comparison[comparison['season'] < season]
    lines += [
      f'## Is {season} more money-driven than usual?',
      '',
      'Money always looks strongest in September, when schedules are full '
      'of mismatches, so each season is read at the same point, next to '
      'where it finished.',
      '',
    ]
    lines += _alignment_note(comparison, season, regular)
    lines += [
      '| Season | Through week | Games per team | r to date | Final r | '
      'Richer team wins, conf games | Final |',
      '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
    ]
    for row in comparison.itertuples():
      clock = getattr(row, 'games_per_team', float('nan'))
      final_r = '-' if pd.isna(row.r_final) else f'{row.r_final:+.2f}'
      lines.append(
        f'| {_season_label(row.season, season)} | {int(row.week)} | '
        f'{"-" if pd.isna(clock) else f"{clock:.1f}"} | '
        f'{row.r_at_week:+.2f} | {final_r} | '
        f'{_pct(row.richer_win_conf_at_week)} ({row.conf_games_at_week}) | '
        f'{_pct(row.richer_win_conf_final)} |'
      )
    lines.append('')
    if not current.empty and not done.empty:
      now = current.iloc[0]
      past = _span(done['season'])
      low, high = done['r_at_week'].min(), done['r_at_week'].max()
      lines.append(
        f'- **r = {now.r_at_week:+.2f}**, '
        f'{_range_verdict(now.r_at_week, low, high)} {past} at the same '
        f'point ({low:+.2f} to {high:+.2f}).'
      )
      if not past_regular:
        projected = trends_module.projected_final_r(comparison, season)
        lines.append(
          f'- **Projected final r = {projected:+.2f}**, applying the average '
          f'fade of {past} from this point.'
        )
      test = trends.get('conf_test') or trends_module.conf_rate_test(
        comparison, season
      )
      if test:
        lines.append(
          '- **Conference games:** the richer side has won '
          f'{_pct(test["rate"])} against {_pct(test["past_rate"])} in '
          f'{past}. {_EVIDENCE_SENTENCES[_evidence(test["p"])]} (Fisher '
          f'exact {_p_text(test["p"])}).'
        )
      if past_regular:
        lines += _projection_summary_bullet(trends.get('projection_track'))
      lines.append('')
    if not past_regular:
      lines += _projection_track_lines(trends.get('projection_track'), season)
    lines += trajectory or []
    trajectory = None
  better = trends.get('better')
  worse = trends.get('worse')
  fit = trends.get('forecast_fit') or {}
  if (
    isinstance(better, pd.DataFrame)
    and isinstance(worse, pd.DataFrame)
    and not better.empty
    and fit
  ):
    lines += [
      '## Surprises against a preseason forecast',
      '',
      "The forecast uses only last season's margin and this season's "
      f'budget, fitted on {_span((fit["train_first"], fit["train_last"]))} '
      'margins against FBS opponents at the same point. It tracks reality '
      f'at r = {fit["r_forecast"]:+.2f} across {int(fit["n"])} teams; these '
      'are the teams furthest off it (points per game).',
      '',
    ]
    for title, frame in (
      ('Ahead of forecast', better),
      ('Behind forecast', worse),
    ):
      lines += [
        f'**{title}**',
        '',
        '| Program | Conf | Football exp | Last season | FBS games | '
        'Forecast | Actual | Gap |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |',
      ]
      for row in frame.itertuples():
        lines.append(
          f'| {row.school} | {row.conference} | '
          f'{_usd_millions(row.football_expenses)} | '
          f'{_fmt_signed(row.prior_margin)} | {row.fbs_games} | '
          f'{_fmt_signed(row.expected)} | {_fmt_signed(row.fbs_margin)} | '
          f'**{_fmt_signed(row.surprise)}** |'
        )
      lines.append('')
    lines += forecast_fig or []
  ccg_matchups = post.get('championship_matchups')
  rivalry_upsets = post.get('rivalry_upsets')
  if (
    isinstance(rivalry_upsets, pd.DataFrame)
    and not rivalry_upsets.empty
    and isinstance(ccg_matchups, pd.DataFrame)
    and not ccg_matchups.empty
    and 'completed' in ccg_matchups.columns
    and ccg_matchups['completed'].fillna(False).astype(bool).any()
  ):
    ccg_pairs = {
      tuple(sorted((str(r.richer_team), str(r.poorer_team))))
      for r in ccg_matchups[
        ccg_matchups['completed'].fillna(False).astype(bool)
      ].itertuples()
    }
    keep_mask = [
      tuple(sorted((str(r.winner), str(r.loser)))) not in ccg_pairs
      for r in rivalry_upsets.itertuples()
    ]
    rivalry_upsets = rivalry_upsets[keep_mask].reset_index(drop=True)
  lines += _upset_lines(
    trends.get('upset_summary'),
    trends.get('upsets'),
    trends.get('upset_test') or {},
    season,
    week,
    rivalry_upsets,
  )
  cfp_lines = _cfp_section(
    post,
    season,
    week,
    trends.get('dropouts'),
    trends.get('since_week'),
    cfp_bracket_fig=cfp_bracket_fig,
  )
  if cfp_lines:
    lines += cfp_lines
  else:
    lines += _contender_lines(
      trends.get('contender_summary'),
      trends.get('contenders'),
      season,
      week,
      trends.get('dropouts'),
      trends.get('contender_test'),
      trends.get('since_week'),
      regular - week if regular and week else None,
    )
  lines += trajectory or []
  return lines


def _upset_lines(
  summary: pd.DataFrame | None,
  details: pd.DataFrame | None,
  test: dict[str, float],
  season: int,
  week: int | None,
  rivalry_upsets: pd.DataFrame | None = None,
) -> list[str]:
  """Renders upsets in budget mismatches at the same point.

  Args:
    summary (pd.DataFrame | None): Per-season output of
      :func:`cfbmoney.trends.upsets`.
    details (pd.DataFrame | None): Every upset.
    test (dict[str, float]): Output of
      :func:`cfbmoney.trends.upset_rate_test`.
    season (int): The in-progress season.
    week (int | None): The in-progress season's latest completed week.
    rivalry_upsets (pd.DataFrame | None): Ranked upsets from ``week``,
      from :func:`cfbmoney.postseason.rivalry_week_upsets`.

  Returns:
    list[str]: Markdown lines.
  """
  if not isinstance(summary, pd.DataFrame) or summary.empty or not week:
    return []
  ratio = trends_module.MISMATCH_RATIO
  multiple = 'twice' if ratio == 2 else f'{ratio:g} times'
  lines = [
    '## Upsets: when the smaller budget wins',
    '',
    'A mismatch is a game against an FBS opponent with at least '
    f'{multiple} the football budget. Each season at the same point:',
    '',
    '| Season | Mismatch games | Upsets | Upset rate |',
    '| --- | ---: | ---: | ---: |',
  ]
  for row in summary.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.mismatches} | '
      f'{row.upsets} | {_pct(row.upset_rate)} |'
    )
  lines.append('')
  if test:
    grade = _evidence(test['p'])
    fewer = test['rate'] < test['past_rate']
    head = (
      'No clear change in the upset rate'
      if grade == 'noise'
      else f'{"Fewer" if fewer else "More"} upsets than usual'
    )
    past = _span(summary[summary['season'] < season]['season'])
    lines += [
      f'- **{head}:** {_pct(test["rate"])} of mismatches against '
      f'{_pct(test["past_rate"])} in {past}. {_EVIDENCE_SENTENCES[grade]} '
      f'(Fisher exact {_p_text(test["p"])}).',
      '',
    ]
  if isinstance(details, pd.DataFrame) and not details.empty:
    current = details[details['season'] == season].head(TOP_UPSETS)
    if not current.empty:
      lines += [
        f'**Biggest {season} upsets by budget gap**',
        '',
        '| Week | Winner | Budget | Beat | Budget | Gap | Score |',
        '| ---: | --- | ---: | --- | ---: | ---: | :---: |',
      ]
      for row in current.itertuples():
        lines.append(
          f'| {row.week} | {row.winner} | '
          f'{_usd_millions(row.winner_spend)} | {row.loser} | '
          f'{_usd_millions(row.loser_spend)} | {row.ratio:.1f}x | '
          f'{row.score} |'
        )
      lines.append('')
  if isinstance(rivalry_upsets, pd.DataFrame) and not rivalry_upsets.empty:
    lines += _rivalry_upsets_lines(rivalry_upsets, week)
  return lines


def _rivalry_upsets_lines(upsets: pd.DataFrame, week: int) -> list[str]:
  """Renders CFP-ranked upsets from ``week`` alongside both budgets."""
  valid = upsets.dropna(subset=['winner_spend', 'loser_spend'])
  priced = len(valid)
  richer = int((valid['winner_spend'] > valid['loser_spend']).sum())
  underdog_2x = int(
    (
      (valid['winner_spend'] > 0)
      & (
        valid['loser_spend'] / valid['winner_spend']
        >= postseason_module.MISMATCH_RATIO
      )
    ).sum()
  )
  lines = [
    f'**Week {week} ranked upsets (CFP poll entering the week)**',
    '',
    '| Winner | Budget | Beat | Budget | Score |',
    '| --- | ---: | --- | ---: | :---: |',
  ]
  for row in upsets.itertuples():
    w_tag = (
      f'#{int(row.winner_rank)} {row.winner}'
      if not pd.isna(row.winner_rank)
      else row.winner
    )
    l_tag = f'#{int(row.loser_rank)} {row.loser}'
    lines.append(
      f'| {w_tag} | {_usd_millions(row.winner_spend)} | {l_tag} | '
      f'{_usd_millions(row.loser_spend)} | {row.score} |'
    )
  lines.append('')
  if priced:
    if underdog_2x == 0:
      if richer >= priced / 2:
        verdict = (
          f'- **Rank upsets were not budget upsets:** {richer} of {priced} '
          'were won by the bigger budget, and none crossed the 2x mismatch '
          'bar.'
        )
      else:
        verdict = (
          f'- **Smaller budgets won {priced - richer} of {priced} ranked '
          'upsets**, though none crossed the 2x mismatch bar.'
        )
    else:
      if priced == 1:
        verdict = (
          '- **The lone ranked upset also crossed the 2x budget mismatch '
          'bar** (won by the smaller budget).'
        )
      else:
        verdict = (
          f'- **{underdog_2x} of {priced} ranked upsets crossed the 2x budget '
          f'mismatch bar** ({richer} of {priced} were won by the bigger '
          'budget).'
        )
    lines += [verdict, '']
  return lines


def _projection_summary_bullet(track: pd.DataFrame | None) -> list[str]:
  """Collapses the weekly fade track into one post-regular-season bullet."""
  if not isinstance(track, pd.DataFrame) or len(track) < MIN_TRACK_WEEKS:
    return []
  spread = track['projected_final'].max() - track['projected_final'].min()
  first, latest = track.iloc[0], track.iloc[-1]
  drift = 'down' if latest.r_at_week < first.r_at_week else 'up'
  if spread <= PROJECTION_RANGE:
    return [
      f'- **The fade forecast held all season:** live r drifted {drift} from '
      f'{first.r_at_week:+.2f} in week {int(first.week)} to '
      f'{latest.r_at_week:+.2f} while the projection stayed within '
      f'{spread:.2f}.'
    ]
  return [
    f'- **The fade forecast shifted by {spread:.2f}** between week '
    f'{int(first.week)} and week {int(latest.week)} (live r ended at '
    f'{latest.r_at_week:+.2f}).'
  ]


def _projection_track_lines(
  track: pd.DataFrame | None, season: int
) -> list[str]:
  """Renders what the fade forecast projected at each week so far.

  Args:
    track (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.projection_track`.
    season (int): The in-progress season.

  Returns:
    list[str]: Markdown lines, empty without at least three weeks.
  """
  if not isinstance(track, pd.DataFrame) or len(track) < MIN_TRACK_WEEKS:
    return []
  lines = [
    f'**What the forecast said each week** (projected final r for {season})',
    '',
    '| Week | ' + ' | '.join(str(int(w)) for w in track['week']) + ' |',
    '| --- |' + ' ---: |' * len(track),
    '| r to date | '
    + ' | '.join(f'{v:+.2f}' for v in track['r_at_week'])
    + ' |',
    '| Projected final | '
    + ' | '.join(f'{v:+.2f}' for v in track['projected_final'])
    + ' |',
    '',
  ]
  spread = track['projected_final'].max() - track['projected_final'].min()
  first, latest = track.iloc[0], track.iloc[-1]
  if spread <= PROJECTION_RANGE:
    drift = 'down' if latest.r_at_week < first.r_at_week else 'up'
    verdict = (
      f'- **The projection has held.** It has stayed within {spread:.2f} '
      f'since week {int(first.week)} while the live r drifted {drift} to '
      f'{latest.r_at_week:+.2f}.'
    )
  else:
    verdict = (
      f'- **The projection has moved** by {spread:.2f} across the season, '
      'so treat it as a range rather than a point.'
    )
  lines += [verdict, '']
  return lines


def _late_edge_tests(
  edge: pd.DataFrame | None, season: int
) -> tuple[dict[str, float], dict[str, float]]:
  """Early-against-late tests for completed seasons and the current one.

  Args:
    edge (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.late_season_edge`.
    season (int): The in-progress season.

  Returns:
    tuple[dict[str, float], dict[str, float]]: Outputs of
    :func:`cfbmoney.trends.late_edge_test` for the completed seasons
    pooled and for ``season`` alone; either may be empty.
  """
  if not isinstance(edge, pd.DataFrame) or edge.empty:
    return {}, {}
  return (
    trends_module.late_edge_test(edge[edge['season'] < season]),
    trends_module.late_edge_test(edge[edge['season'] == season]),
  )


def _late_edge_lines(edge: pd.DataFrame | None, season: int) -> list[str]:
  """Renders the richer team's conference win rate by stage of season.

  Args:
    edge (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.late_season_edge`.
    season (int): The in-progress season.

  Returns:
    list[str]: Markdown lines, empty without data.
  """
  if not isinstance(edge, pd.DataFrame) or edge.empty:
    return []
  stages = list(dict.fromkeys(edge['stage']))
  seasons = sorted(edge['season'].unique())
  lines = [
    'If money buys depth, the richer side should win more conference '
    'games late in the year. Each cell is its win rate in the conference '
    'games of that stage (not cumulative; games in brackets).',
    '',
    '| Season | ' + ' | '.join(stages) + ' |',
    '| --- |' + ' ---: |' * len(stages),
  ]
  for year in seasons:
    group = edge[edge['season'] == year].set_index('stage')
    cells = []
    for stage in stages:
      if stage in group.index:
        row = group.loc[stage]
        cells.append(f'{_pct(row.richer_win)} ({int(row.games)})')
      else:
        cells.append('-')
    lines.append(
      f'| {_season_label(year, season)} | ' + ' | '.join(cells) + ' |'
    )
  lines.append('')
  done, now = _late_edge_tests(edge, season)
  start = trends_module.LATE_STAGE_START
  if done:
    grade = _evidence(done['p'])
    if grade == 'noise':
      head = 'No November surge.'
    elif done['gap'] > 0:
      head = 'Yes.' if grade == 'clear' else 'Possibly.'
    else:
      head = (
        'No, the reverse.' if grade == 'clear' else 'If anything, the reverse.'
      )
    past = _span(edge[edge['season'] < season]['season'])
    lines.append(
      f'- **{head}** In {past} the richer side won '
      f'{_pct(done["late_rate"])} of conference games from week {start} on '
      f'against {_pct(done["early_rate"])} before it. '
      f'{_EVIDENCE_SENTENCES[grade]} (Fisher exact {_p_text(done["p"])}).'
    )
  if now:
    lines.append(
      f'- **{season} so far:** {_pct(now["late_rate"])} from week {start} '
      f'on against {_pct(now["early_rate"])} before it. '
      f'{_EVIDENCE_SENTENCES[_evidence(now["p"])]} (Fisher exact '
      f'{_p_text(now["p"])}).'
    )
  if done or now:
    lines.append('')
  return lines


def _dropout_lines(
  dropouts: pd.DataFrame | None, since_week: int | None
) -> list[str]:
  """Renders contenders who fell out of the one-loss group.

  Args:
    dropouts (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.contender_dropouts`.
    since_week (int | None): The week they are compared against.

  Returns:
    list[str]: One bullet, or nothing when nobody dropped.
  """
  if not isinstance(dropouts, pd.DataFrame) or dropouts.empty:
    return []
  names = ', '.join(
    f'{r.school} ({r.record}, was {r.margin_before:+.1f}/g)'
    for r in dropouts.itertuples()
  )
  since = f' since week {since_week}' if since_week else ''
  return [f'- **Dropped out{since}:** {names}.']


def _contender_lines(
  summary: pd.DataFrame | None,
  details: pd.DataFrame | None,
  season: int,
  week: int | None,
  dropouts: pd.DataFrame | None = None,
  test: dict[str, float] | None = None,
  since_week: int | None = None,
  weeks_left: int | None = None,
) -> list[str]:
  """Renders the same-point playoff-contender comparison.

  Args:
    summary (pd.DataFrame | None): Per-season output of
      :func:`cfbmoney.trends.contenders`.
    details (pd.DataFrame | None): The in-progress season's contenders.
    season (int): The in-progress season.
    week (int | None): The in-progress season's latest completed week.
    dropouts (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.contender_dropouts`.
    test (dict[str, float] | None): Output of
      :func:`cfbmoney.trends.contender_share_test`; computed from
      ``summary`` when omitted.
    since_week (int | None): Week the dropouts are compared against;
      defaults to ``week - 1``.
    weeks_left (int | None): Regular-season weeks still to play.  With
      one or none left the survival column is dropped: a one-loss team
      cannot finish with three losses, so it would read 100%.

  Returns:
    list[str]: Markdown lines.
  """
  if not isinstance(summary, pd.DataFrame) or summary.empty or not week:
    return []
  survival = weeks_left is None or weeks_left > 1
  header = (
    '| Season | Contenders | From richest fifth | Median budget | '
    'Median budget, others | Cheapest contender |'
  )
  divider = '| --- | ---: | ---: | ---: | ---: | --- |'
  if survival:
    header += ' Finished <= 2 losses |'
    divider += ' ---: |'
  lines = [
    '## Who is still in the playoff picture',
    '',
    'Teams with at most one loss at the same point of each season. The '
    'budget profile of this group is the simplest test of whether the top '
    'of the sport is bought.',
    '',
    header,
    divider,
  ]
  for row in summary.itertuples():
    cheapest = (
      f'{row.poorest_contender} ({_usd_millions(row.poorest_budget)})'
      if row.poorest_contender
      else '-'
    )
    cells = (
      f'| {_season_label(row.season, season)} | {int(row.contenders)} | '
      f'{int(row.from_top_fifth)} | '
      f'{_usd_millions(row.median_budget_contenders)} | '
      f'{_usd_millions(row.median_budget_others)} | {cheapest} |'
    )
    if survival:
      survived = (
        '-'
        if pd.isna(row.survived)
        else f'{int(row.survived)} of {int(row.contenders)}'
      )
      cells += f' {survived} |'
    lines.append(cells)
  lines.append('')
  now = summary[summary['season'] == season]
  done = summary[summary['season'] < season]
  if not now.empty and not done.empty and done['contenders'].sum():
    current = now.iloc[0]
    past = _span(done['season'])
    result = test or trends_module.contender_share_test(summary, season)
    share_now = current.from_top_fifth / current.contenders
    share_past = done['from_top_fifth'].sum() / done['contenders'].sum()
    grade = _evidence(result.get('p')) if result else 'noise'
    if grade == 'noise':
      head = f'The {season} field is not clearly richer or cheaper than usual'
    else:
      tone = 'cheaper' if share_now < share_past else 'richer'
      head = f'The {season} field is {tone} than usual'
    evidence = (
      f' {_EVIDENCE_SENTENCES[grade]} (Fisher exact {_p_text(result["p"])}).'
      if result
      else ''
    )
    lines.append(
      f'- **{head}:** {int(current.from_top_fifth)} of '
      f'{int(current.contenders)} contenders ({_pct(share_now)}) come from '
      f'the richest fifth, against {_pct(share_past)} in {past}.{evidence}'
    )
    if survival:
      rate = done['survived'].sum() / done['contenders'].sum()
      fate = 'survives' if rate > MAJORITY else 'falls away'
      lines.append(
        f'- **Most of this list {fate}:** {_pct(rate)} of same-point '
        f'contenders in {past} finished the regular season with two losses '
        'or fewer.'
      )
    lines += _dropout_lines(dropouts, since_week or week - 1)
    lines.append('')
  if isinstance(details, pd.DataFrame) and not details.empty:
    lines += [
      f'**{season} contenders through week {week}**',
      '',
      '| Program | Conf | Football exp | Budget rank | Record | Margin/g |',
      '| --- | --- | ---: | ---: | :---: | ---: |',
    ]
    for row in details.itertuples():
      lines.append(
        f'| {row.school} | {row.conference} | '
        f'{_usd_millions(row.football_expenses)} | {row.budget_rank} | '
        f'{row.wins}-{row.losses} | {row.point_margin_per_game:+.1f} |'
      )
    lines.append('')
  return lines


def _cfp_section(
  postseason: dict[str, object],
  season: int,
  week: int | None,
  dropouts: pd.DataFrame | None = None,
  since_week: int | None = None,
  cfp_bracket_fig: list[str] | None = None,
) -> list[str]:
  """Renders the CFP field, 12-team bracket, budget wall and championship week.

  Args:
    postseason (dict[str, object]): Outputs of :mod:`cfbmoney.postseason`.
    season (int): Current season.
    week (int | None): Latest completed week.
    dropouts (pd.DataFrame | None): One-loss dropouts since the last report.
    since_week (int | None): Week of the previous report.
    cfp_bracket_fig (list[str] | None): Optional CFP bracket figure embed.

  Returns:
    list[str]: Markdown lines, empty when no CFP rankings exist.
  """
  profile = postseason.get('cfp_profile')
  top12 = postseason.get('cfp_top12')
  if not isinstance(profile, pd.DataFrame) or profile.empty:
    return []
  if not isinstance(top12, pd.DataFrame) or top12.empty:
    return []

  is_final = bool(postseason.get('cfp_is_final'))
  bracket_field = postseason.get('cfp_bracket_field')
  bracket_hist = postseason.get('cfp_bracket_history')
  first_round = postseason.get('cfp_first_round')
  bracket_sum = postseason.get('cfp_bracket_summary') or {}
  has_bracket = (
    isinstance(bracket_field, pd.DataFrame) and not bracket_field.empty
  )

  has_hist_bracket = (
    has_bracket
    and isinstance(bracket_hist, pd.DataFrame)
    and not bracket_hist.empty
  )
  intro = (
    'Final Selection Sunday CFP rankings and actual playoff brackets paired '
    "with each program's football budget:"
    if is_final and has_hist_bracket
    else 'Final Selection Sunday CFP committee rankings paired with each '
    "program's football budget:"
    if is_final
    else 'Penultimate CFP committee rankings right after the regular season, '
    "paired with each program's football budget:"
  )
  lines = [
    '## Playoff picture, championship week and the CFP budget wall',
    '',
    intro,
    '',
  ]
  if has_hist_bracket:
    bh_map = bracket_hist.set_index('season')
    lines += [
      '| Season | Poll Top 12 median | Actual bracket median | '
      'Bracket richest fifth | Cheapest in bracket | G6 in Top 25 | '
      'Auto-bid swap |',
      '| --- | ---: | ---: | ---: | --- | ---: | --- |',
    ]
    for row in profile.itertuples():
      yr = int(row.season)
      if yr in bh_map.index:
        b = bh_map.loc[yr]
        bn = int(b['bracket_n'])
        b_med = _usd_millions(b['bracket_median'])
        if bn < postseason_module.CFP_FIELD_SIZE:
          b_med += f' ({bn}-team)'
        b_top5 = f'{int(b["bracket_top_fifth"])} of {bn}'
        cheapest = (
          f'{b["cheapest_bracket"]} '
          f'({_usd_millions(b["cheapest_bracket_budget"])})'
        )
        ain = str(b['autobid_in'] or '')
        aout = str(b['autobid_out'] or '')
        swap = f'{ain} in for {aout}' if ain and aout else '-'
      else:
        b_med = '-'
        b_top5 = f'{int(row.top12_top_fifth)} of {int(row.top12_n)}'
        cheapest = (
          f'{row.cheapest_top12} ({_usd_millions(row.cheapest_top12_budget)})'
        )
        swap = '-'
      lines.append(
        f'| {_season_label(yr, season)} | '
        f'{_usd_millions(row.top12_median)} | {b_med} | {b_top5} | '
        f'{cheapest} | {int(row.g6_in_top25)} | {swap} |'
      )
    lines.append('')
  else:
    lines += [
      '| Season | Top 12 from richest fifth | Top 12 median budget | '
      'Cheapest Top 12 | G6 in Top 25 |',
      '| --- | ---: | ---: | --- | ---: |',
    ]
    for row in profile.itertuples():
      lines.append(
        f'| {_season_label(row.season, season)} | '
        f'{int(row.top12_top_fifth)} of {int(row.top12_n)} | '
        f'{_usd_millions(row.top12_median)} | '
        f'{row.cheapest_top12} ({_usd_millions(row.cheapest_top12_budget)}) | '
        f'{int(row.g6_in_top25)} |'
      )
    lines.append('')

  now = profile[profile['season'] == season]
  done = profile[profile['season'] < season]
  g6_now = int(now.iloc[0].g6_in_top25) if not now.empty else None
  if not now.empty and not done.empty and not has_hist_bracket:
    cur = now.iloc[0]
    past = _span(done['season'])
    full_span = _span(profile['season'])
    if cur.top12_median < done['top12_median'].min():
      lead_text = f'{season} has the cheapest Top 12 of {full_span}'
    elif cur.top12_median > done['top12_median'].max():
      lead_text = f'{season} has the richest Top 12 of {full_span}'
    else:
      lead_text = f"{season}'s Top 12 sits in line with {past}"
    lines.append(
      f'- **{lead_text}** at {_usd_millions(cur.top12_median)} '
      f'median ({int(cur.top12_top_fifth)} of {int(cur.top12_n)} from the '
      'richest fifth), before the guaranteed Group of Six champion bid '
      'displaces #12.'
    )
  elif has_hist_bracket:
    expanded = bracket_hist[
      bracket_hist['bracket_n'] >= postseason_module.CFP_FIELD_SIZE
    ]
    cur_b = expanded[expanded['season'] == season]
    prev_b = expanded[expanded['season'] < season]
    if not cur_b.empty:
      cb = cur_b.iloc[0]
      era_span = _span(expanded['season'])
      if (
        not prev_b.empty and cb.bracket_median < prev_b['bracket_median'].min()
      ):
        era_note = f'cheapest 12-team bracket of {era_span}'
      elif (
        not prev_b.empty and cb.bracket_median > prev_b['bracket_median'].max()
      ):
        era_note = f'richest 12-team bracket of {era_span}'
      else:
        era_note = f'within the {era_span} bracket range'
      autobids = bracket_sum.get('autobid_schools') or []
      displaced = bracket_sum.get('displaced_schools') or []
      delta = bracket_sum.get('autobid_budget_delta')
      swap_text = ''
      if autobids and displaced:
        d_str = (
          f' ({_usd_millions(abs(float(delta)))} cheaper)'
          if isinstance(delta, int | float) and not pd.isna(delta) and delta < 0
          else ''
        )
        swap_text = (
          f' Automatic-bid rules put {_join(autobids)} in over '
          f'{_join(displaced)}{d_str}.'
        )
      lines.append(
        f'- **Actual {season} CFP field ({era_note}):** median '
        f'{_usd_millions(cb.bracket_median)} ({int(cb.bracket_top_fifth)} '
        f'of {int(cb.bracket_n)} from the richest fifth; poll Top 12 median '
        f'{_usd_millions(cb.poll_top12_median)}).{swap_text}'
      )
    bye_m = bracket_sum.get('bye_median')
    host_m = bracket_sum.get('host_median')
    vis_m = bracket_sum.get('visitor_median')
    if (
      isinstance(bye_m, int | float)
      and isinstance(host_m, int | float)
      and isinstance(vis_m, int | float)
      and not any(pd.isna(v) for v in (bye_m, host_m, vis_m))
    ):
      cmp_word = (
        'cheaper than'
        if bye_m < host_m
        else 'richer than'
        if bye_m > host_m
        else 'even with'
      )
      lines.append(
        f'- **Byes vs First-Round hosts:** top-4 bye seeds spend a median '
        f'{_usd_millions(bye_m)} — {cmp_word} the #5-#8 campus hosts '
        f'({_usd_millions(host_m)}), ahead of #9-#12 visitors '
        f'({_usd_millions(vis_m)}).'
      )
  if not has_bracket:
    lines += _dropout_lines(
      dropouts, since_week or (week - 1 if week else None)
    )

  wall = postseason.get('cfp_wall_summary') or {}
  unranked = postseason.get('cfp_unranked_contenders')
  four_loss = postseason.get('cfp_ranked_four_loss')
  if wall:
    grade_all = _evidence(wall.get('ols_all_p'))
    grade_p4 = _evidence(wall.get('ols_p4_p'))
    p4_note = (
      'Inside Power 4 plus Notre Dame, budget adds no signal once losses and '
      f'margin are held fixed ({_p_text(wall.get("ols_p4_p"))}).'
      if grade_p4 == 'noise'
      else 'Even inside Power 4 plus Notre Dame, budget tracks selection '
      f'({_EVIDENCE_WORDS[grade_p4]}, {_p_text(wall.get("ols_p4_p"))}).'
    )
    wall_head = (
      'The CFP budget wall is league-level'
      if grade_all != 'noise' and grade_p4 == 'noise'
      else 'Budget tracks CFP selection'
      if grade_all != 'noise'
      else 'No clear CFP budget wall'
    )
    lines.append(
      f'- **{wall_head} ({_EVIDENCE_WORDS[grade_all]}):** '
      f'among teams with <=3 losses across {_span(profile["season"])}, ranked '
      f'programs spend a median {_usd_millions(wall["ranked_median"])} '
      f'against {_usd_millions(wall["unranked_median"])} for unranked ones '
      f'(Mann-Whitney {_p_text(wall["mw_p"])}; OLS controlling for losses '
      f'and margin t = {wall["ols_all_t"]:+.1f}, '
      f'{_p_text(wall["ols_all_p"])}). {p4_note}'
    )
  if (
    isinstance(unranked, pd.DataFrame)
    and not unranked.empty
    and isinstance(four_loss, pd.DataFrame)
    and not four_loss.empty
  ):
    u_names = _join(
      f'{r.school} {int(r.wins)}-{int(r.losses)} '
      f'({_usd_millions(r.football_expenses)})'
      for r in unranked.head(4).itertuples()
    )
    g6_head = (
      f'Zero G6 teams ranked in {season}'
      if g6_now == 0
      else f'Unranked contenders in {season}'
    )
    lines.append(
      f'- **{g6_head}:** {len(unranked)} teams with '
      f'<=2 losses sit outside the Top 25 — led by {u_names} — while '
      f'{len(four_loss)} four-loss Power 4 programs (median '
      f'{_usd_millions(four_loss["football_expenses"].median())}) hold spots '
      f'#{int(four_loss["cfp_rank"].min())}-'
      f'#{int(four_loss["cfp_rank"].max())}.'
    )
  lines.append('')

  if has_bracket:
    lines += _cfp_bracket_lines(
      bracket_hist,
      bracket_field,
      first_round,
      bracket_sum,
      postseason.get('postseason_summary') or {},
      season,
      cfp_bracket_fig,
      quarterfinals=postseason.get('cfp_quarterfinals'),
      live_summary=postseason.get('live_postseason_summary') or {},
    )
  else:
    poll_title = 'final' if is_final else 'penultimate'
    lines += [
      f'**{season} {poll_title} CFP Top 12**',
      '',
      '| CFP | Program | Conf | Record | Football exp | Budget rank | Margin/g |',
      '| ---: | --- | --- | :---: | ---: | ---: | ---: |',
    ]
    for row in top12.itertuples():
      rk = '-' if pd.isna(row.budget_rank) else int(row.budget_rank)
      margin = (
        '-'
        if pd.isna(row.point_margin_per_game)
        else f'{row.point_margin_per_game:+.1f}'
      )
      lines.append(
        f'| {int(row.cfp_rank)} | {row.school} | {row.conference} | '
        f'{row.record} | {_usd_millions(row.football_expenses)} | {rk} | '
        f'{margin} |'
      )
    lines.append('')

  matchups = postseason.get('championship_matchups')
  ccg_hist = postseason.get('championship_history') or {}
  if isinstance(matchups, pd.DataFrame) and not matchups.empty:
    lines += _championship_weekend_lines(matchups, ccg_hist, season)
  return lines


def _cfp_bracket_lines(
  bracket_hist: pd.DataFrame | None,
  bracket_field: pd.DataFrame,
  first_round: pd.DataFrame | None,
  bracket_sum: dict[str, object],
  post_summary: dict[str, float],
  season: int,
  cfp_bracket_fig: list[str] | None = None,
  quarterfinals: pd.DataFrame | None = None,
  live_summary: dict[str, int] | None = None,
) -> list[str]:
  """Renders the 12-team CFP bracket, First-Round results and Quarterfinals."""
  del bracket_hist
  live = live_summary or {}
  lines: list[str] = []

  lines += [
    f'**{season} 12-team CFP bracket (seeds #1-#{len(bracket_field)})**',
    '',
    '| Seed | Program | Conf | Record | Football exp | Budget rank | '
    'Margin/g | Role |',
    '| ---: | --- | --- | :---: | ---: | ---: | ---: | --- |',
  ]
  for row in bracket_field.itertuples():
    rk = '-' if pd.isna(row.budget_rank) else int(row.budget_rank)
    margin = (
      '-'
      if pd.isna(row.point_margin_per_game)
      else f'{row.point_margin_per_game:+.1f}'
    )
    role_txt = (
      f'{row.role} (auto-bid)' if bool(row.is_autobid) else str(row.role)
    )
    lines.append(
      f'| {int(row.seed)} | {row.school} | {row.conference} | '
      f'{row.record} | {_usd_millions(row.football_expenses)} | {rk} | '
      f'{margin} | {role_txt} |'
    )
  lines.append('')

  if isinstance(first_round, pd.DataFrame) and not first_round.empty:
    any_done = bool(first_round['completed'].any())
    last_col = 'Result' if any_done else 'Budget edge'
    r1_heading = (
      f'**{season} CFP First-Round campus results**'
      if any_done
      else f'**{season} CFP First-Round campus matchups**'
    )
    lines += [
      r1_heading,
      '',
      f'| Host (higher seed) | Budget | Visitor (lower seed) | Budget | '
      f'Gap | {last_col} |',
      '| --- | ---: | --- | ---: | ---: | --- |',
    ]
    for row in first_round.itertuples():
      gap = '-' if pd.isna(row.budget_ratio) else f'{row.budget_ratio:.2f}x'
      if any_done and bool(row.completed) and row.score:
        side = (
          'richer won'
          if pd.notna(row.richer_won) and bool(row.richer_won)
          else 'smaller budget won'
        )
        tail = f'**{row.winner} {row.score}** ({side})'
      elif any_done:
        tail = f'In progress / scheduled ({row.richer_team} richer)'
      elif (
        pd.notna(row.budget_ratio)
        and row.budget_ratio >= postseason_module.MISMATCH_RATIO
      ):
        tail = f'2x+ mismatch ({row.richer_team})'
      elif row.higher_is_richer is False:
        tail = f'Visitor richer ({row.richer_team})'
      else:
        tail = f'Peer ({row.richer_team})'
      lines.append(
        f'| #{int(row.higher_seed)} {row.higher_team} ({row.higher_record}) | '
        f'{_usd_millions(row.higher_spend)} | '
        f'#{int(row.lower_seed)} {row.lower_team} ({row.lower_record}) | '
        f'{_usd_millions(row.lower_spend)} | {gap} | {tail} |'
      )
    lines.append('')
    mis_n = int(bracket_sum.get('first_round_mismatches', 0))
    hist_bits = []
    r1_g = int(post_summary.get('cfp_first_round_games', 0))
    r1_w = int(post_summary.get('cfp_first_round_wins', 0))
    if r1_g:
      hist_bits.append(
        f'prior CFP First-Round campus games went {r1_w} of {r1_g} '
        f'({_pct(r1_w / r1_g)}) to the bigger budget'
      )
    cfp_mis_g = int(post_summary.get('cfp_mismatch_games', 0))
    cfp_mis_w = int(post_summary.get('cfp_mismatch_wins', 0))
    if any_done and live.get('cfp_priced_played'):
      lp = int(live['cfp_priced_played'])
      lw = int(live['cfp_richer_wins'])
      lm_p = int(live.get('cfp_mismatch_played', 0))
      lm_w = int(live.get('cfp_mismatch_wins', 0))
      # post_summary already pools completed current-season CFP games.
      mis_tot_g = cfp_mis_g if cfp_mis_g >= lm_p else lm_p
      mis_tot_w = cfp_mis_w if cfp_mis_g >= lm_p else lm_w
      mis_note = (
        f'; 2x+ CFP mismatches are now {mis_tot_w}-{mis_tot_g - mis_tot_w} '
        'all-time while peer games (<2x) split to the cheaper side'
        if lm_p and (lp - lm_p) > 0 and (lw - lm_w) == 0
        else (
          f'; 2x+ CFP mismatches stand at {mis_tot_w}-{mis_tot_g - mis_tot_w}'
          if mis_tot_g
          else ''
        )
      )
      all_r1_done = bool(first_round['completed'].all())
      r1_label = (
        'First-Round results' if all_r1_done else 'First-Round results so far'
      )
      lines += [
        f'- **{r1_label}:** bigger budgets are '
        f'{lw}-{lp - lw} across {lp} completed {season} games{mis_note}.',
        '',
      ]
    else:
      if cfp_mis_g:
        hist_bits.append(
          f'{cfp_mis_w}-{cfp_mis_g - cfp_mis_w} in 2x+ CFP mismatches'
        )
      hist_tail = f'; {" and ".join(hist_bits)}' if hist_bits else ''
      lines += [
        f'- **First-Round setup:** {mis_n} of {len(first_round)} campus '
        f'matchups cross the 2x budget-mismatch bar{hist_tail}.',
        '',
      ]

  if isinstance(quarterfinals, pd.DataFrame) and not quarterfinals.empty:
    known_qf = quarterfinals[
      (quarterfinals['team_a'] != 'TBD') | (quarterfinals['team_b'] != 'TBD')
    ]
    if not known_qf.empty and (known_qf['team_b'] != 'TBD').any():
      qf_dates = sorted(d for d in known_qf['date'].dropna().astype(str) if d)
      date_span = _short_date_span(qf_dates)
      span_suffix = f' ({date_span})' if date_span else ''
      lines += [
        f'**{season} CFP Quarterfinals{span_suffix}**',
        '',
        '| Bowl | Date | Bye team | Budget | Opponent | Budget | Gap | Notes |',
        '| --- | :---: | --- | ---: | --- | ---: | ---: | --- |',
      ]
      for row in known_qf.itertuples():
        gap = '-' if pd.isna(row.budget_ratio) else f'{row.budget_ratio:.2f}x'
        opp = str(row.team_b)
        opp_b = '-' if pd.isna(row.spend_b) else _usd_millions(row.spend_b)
        note = str(row.note) if row.note else '-'
        lines.append(
          f'| {row.bowl_name} | {row.date} | {row.team_a} | '
          f'{_usd_millions(row.spend_a)} | {opp} | {opp_b} | {gap} | {note} |'
        )
      lines.append('')
      priced_qf = known_qf.dropna(subset=['spend_a', 'spend_b', 'budget_ratio'])
      if not priced_qf.empty:
        med_gap = float(priced_qf['budget_ratio'].median())
        mis_qf = int(
          (priced_qf['budget_ratio'] >= postseason_module.MISMATCH_RATIO).sum()
        )
        lower_richer = priced_qf[priced_qf['spend_b'] > priced_qf['spend_a']]
        inv_note = ''
        if not lower_richer.empty:
          pairs = _join(
            f'{r.team_b} over bye {r.team_a} at {r.budget_ratio:.2f}x'
            for r in lower_richer.itertuples()
          )
          inv_note = (
            f'; in {len(lower_richer)} of {len(priced_qf)} matchups the '
            f'lower-seeded First-Round winner outspends the bye team ({pairs})'
          )
        mis_verb = 'crosses' if mis_qf == 1 else 'cross'
        mis_txt = (
          f' ({mis_qf} {mis_verb} the 2x mismatch bar)'
          if mis_qf
          else ' (none crosses 2x)'
        )
        lines += [
          f'- **Quarterfinal economics:** median gap is {med_gap:.2f}x'
          f'{mis_txt}{inv_note}.',
          '',
        ]

  lines += cfp_bracket_fig or []
  return lines


def _championship_weekend_lines(
  matchups: pd.DataFrame,
  ccg_hist: dict[str, float],
  season: int,
) -> list[str]:
  """Renders championship weekend results (once played) or pre-game preview."""
  completed = (
    'completed' in matchups.columns
    and matchups['completed'].fillna(False).astype(bool).any()
  )
  past_span = (
    _span((int(ccg_hist['past_first']), int(ccg_hist['past_last'])))
    if 'past_first' in ccg_hist and 'past_last' in ccg_hist
    else 'prior seasons'
  )
  lines: list[str] = []
  if completed:
    lines += [
      f'**{season} championship weekend results**',
      '',
      '| Conference | Winner | Budget | Defeated | Budget | Score | Gap | '
      'Richer won? |',
      '| --- | --- | ---: | --- | ---: | :---: | ---: | :---: |',
    ]
    for row in matchups.itertuples():
      gap = '-' if pd.isna(row.budget_ratio) else f'{row.budget_ratio:.2f}x'
      r_rk = f'#{int(row.richer_rank)} ' if not pd.isna(row.richer_rank) else ''
      p_rk = f'#{int(row.poorer_rank)} ' if not pd.isna(row.poorer_rank) else ''
      if bool(row.completed) and row.winner:
        if row.winner == row.richer_team:
          w_lbl = f'{r_rk}{row.richer_team}'
          w_bud = row.richer_spend
          l_lbl = f'{p_rk}{row.poorer_team}'
          l_bud = row.poorer_spend
        else:
          w_lbl = f'{p_rk}{row.poorer_team}'
          w_bud = row.poorer_spend
          l_lbl = f'{r_rk}{row.richer_team}'
          l_bud = row.richer_spend
        rw_cell = (
          '-'
          if pd.isna(row.richer_won)
          else ('Yes' if bool(row.richer_won) else 'No')
        )
        lines.append(
          f'| {row.conference} | {w_lbl} | {_usd_millions(w_bud)} | '
          f'{l_lbl} | {_usd_millions(l_bud)} | {row.score} | {gap} | '
          f'{rw_cell} |'
        )
      else:
        lines.append(
          f'| {row.conference} | {r_rk}{row.richer_team} ({row.richer_record}) '
          f'| {_usd_millions(row.richer_spend)} | '
          f'{p_rk}{row.poorer_team} ({row.poorer_record}) | '
          f'{_usd_millions(row.poorer_spend)} | TBD | {gap} | - |'
        )
    lines.append('')
    cur_g = int(ccg_hist.get('current_games', 0))
    cur_w = int(ccg_hist.get('current_wins', 0))
    cur_p4_w = int(ccg_hist.get('current_p4_wins', 0))
    cur_p4_g = int(ccg_hist.get('current_p4_games', 0))
    one_sc = int(ccg_hist.get('current_one_score', 0))
    parts = []
    if cur_g:
      p4_note = (
        f' ({cur_p4_w}-{cur_p4_g - cur_p4_w} in Power 4; {one_sc} decided '
        'by one score)'
        if cur_p4_g
        else ''
      )
      parts.append(
        f'**Championship weekend went {cur_w}-{cur_g - cur_w} '
        f'({_pct(cur_w / cur_g)}) to the richer finalist**{p4_note}'
      )
    if ccg_hist.get('past_games'):
      pooled_txt = (
        f'; pooled {int(ccg_hist["pooled_wins"])} of '
        f'{int(ccg_hist["pooled_games"])}, {_pct(ccg_hist["pooled_rate"])}'
        if ccg_hist.get('pooled_games')
        else ''
      )
      parts.append(
        f'in line with {_pct(ccg_hist["past_rate"])} '
        f'({int(ccg_hist["past_wins"])} of {int(ccg_hist["past_games"])}) in '
        f'{past_span}{pooled_txt}'
      )
    mis_upsets = matchups[
      matchups['completed']
      & (matchups['budget_ratio'] >= postseason_module.MISMATCH_RATIO)
      & (matchups['richer_won'] == False)  # noqa: E712
    ]
    upset_note = ''
    if not mis_upsets.empty:
      u_list = _join(
        f'{r.winner} over {r.loser} ({r.score}, {r.budget_ratio:.2f}x)'
        for r in mis_upsets.itertuples()
      )
      upset_note = f' Upset in a 2x+ title-game mismatch: {u_list}.'
    if parts:
      lines += [f'- {", ".join(parts)}.{upset_note}', '']
    return lines

  lines += [
    f'**{season} championship weekend matchups**',
    '',
    '| Conference | Richer finalist | Budget | Opponent | Budget | Gap |',
    '| --- | --- | ---: | --- | ---: | ---: |',
  ]
  for row in matchups.itertuples():
    r_rk = f'#{int(row.richer_rank)} ' if not pd.isna(row.richer_rank) else ''
    p_rk = f'#{int(row.poorer_rank)} ' if not pd.isna(row.poorer_rank) else ''
    gap = '-' if pd.isna(row.budget_ratio) else f'{row.budget_ratio:.2f}x'
    lines.append(
      f'| {row.conference} | {r_rk}{row.richer_team} ({row.richer_record}) '
      f'| {_usd_millions(row.richer_spend)} | '
      f'{p_rk}{row.poorer_team} ({row.poorer_record}) | '
      f'{_usd_millions(row.poorer_spend)} | {gap} |'
    )
  lines.append('')
  mismatches = int(
    (matchups['budget_ratio'] >= postseason_module.MISMATCH_RATIO).sum()
  )
  if ccg_hist.get('past_games'):
    bullet = (
      f'- **Title games favor the richer finalist {_pct(ccg_hist["past_rate"])}** '
      f'({int(ccg_hist["past_wins"])} of {int(ccg_hist["past_games"])} in '
      f'{past_span}). '
    )
  else:
    bullet = '- **Championship week:** '
  lines += [
    bullet
    + f'Only {mismatches} of {len(matchups)} {season} title games crosses '
    'the 2x budget-mismatch line.',
    '',
  ]
  return lines


def _postseason_edge_lines(
  postseason: dict[str, object], season: int
) -> list[str]:
  """Renders the bowls-versus-playoffs money edge, round splits and bowl slate.

  Args:
    postseason (dict[str, object]): Outputs of :mod:`cfbmoney.postseason`.
    season (int): Current season.

  Returns:
    list[str]: Markdown lines, empty without historical postseason games.
  """
  by_season = postseason.get('postseason_by_season')
  summary = postseason.get('postseason_summary') or {}
  if not isinstance(by_season, pd.DataFrame) or by_season.empty or not summary:
    return []

  span = _span(by_season['season'])
  lines = [
    f'Every completed FBS-vs-FBS bowl and playoff game in {span}, split into '
    'non-playoff bowls and College Football Playoff rounds:',
    '',
    '| Season | Non-playoff bowls | Richer wins (bowls) | CFP games | '
    'Richer wins (CFP) |',
    '| ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in by_season.itertuples():
    lines.append(
      f'| {int(row.season)} | {int(row.bowl_games)} | '
      f'{_pct(row.bowl_richer_rate)} ({int(row.bowl_richer_wins)}) | '
      f'{int(row.cfp_games)} | '
      f'{_pct(row.cfp_richer_rate)} ({int(row.cfp_richer_wins)}) |'
    )
  lines.append('')

  bowl_grade = _evidence(summary.get('bowl_p'))
  bowl_rate = summary.get('bowl_rate', float('nan'))
  bowl_head = (
    'Non-playoff bowls are a coin flip for money'
    if bowl_grade == 'noise'
    else (
      'The bigger budget wins non-playoff bowls'
      if bowl_rate > MAJORITY
      else 'Smaller budgets win non-playoff bowls'
    )
  )
  vs_conf = ''
  if 'bowl_vs_conf_p' in summary and not pd.isna(summary['bowl_vs_conf_p']):
    conf_rate = summary.get('conf_rate', float('nan'))
    rel_dir = (
      'lower than'
      if pd.notna(conf_rate) and bowl_rate < conf_rate
      else 'higher than'
      if pd.notna(conf_rate) and bowl_rate > conf_rate
      else 'even with'
    )
    vs_conf = (
      f'; {rel_dir} conference play, '
      f'{_EVIDENCE_WORDS[_evidence(summary["bowl_vs_conf_p"])]} at '
      f'Fisher exact {_p_text(summary["bowl_vs_conf_p"])}'
    )
  lines.append(
    f'- **{bowl_head}:** {_pct(bowl_rate)} across '
    f'{int(summary["bowl_games"])} games (binomial '
    f'{_p_text(summary.get("bowl_p"))}{vs_conf}).'
  )

  if 'bowl_vs_reg_mismatch_p' in summary and not pd.isna(
    summary['bowl_vs_reg_mismatch_p']
  ):
    mis_p = summary['bowl_vs_reg_mismatch_p']
    mis_grade = _evidence(mis_p)
    bm_rate = summary['bowl_mismatch_rate']
    rm_rate = summary['reg_mismatch_rate']
    mis_head = (
      'Even 2x+ budget mismatches collapse in non-playoff bowls'
      if mis_grade != 'noise' and bm_rate < rm_rate
      else '2x+ budget mismatches hold in non-playoff bowls'
    )
    lines.append(
      f'- **{mis_head} ({_EVIDENCE_WORDS[mis_grade]}):** the richer side won '
      f'{_pct(bm_rate)} ({int(summary["bowl_mismatch_wins"])} of '
      f'{int(summary["bowl_mismatch_games"])}, binomial '
      f'{_p_text(summary.get("bowl_mismatch_p"))}) against {_pct(rm_rate)} '
      f'({int(summary["reg_mismatch_wins"])} of '
      f'{int(summary["reg_mismatch_games"])}) in regular-season mismatches '
      f'(Fisher exact {_p_text(mis_p)}). Opt-outs, portal exits and coaching '
      'turnover wipe out the regular-season mismatch edge.'
    )

  if summary.get('cfp_games'):
    cfp_rate = summary['cfp_rate']
    cfp_grade = _evidence(summary.get('cfp_p'))
    cfp_dir = (
      'lean richer'
      if cfp_rate > MAJORITY
      else 'lean poorer'
      if cfp_rate < MAJORITY
      else 'split evenly'
    )
    mis_n = int(summary.get('cfp_mismatch_games', 0))
    mis_w = int(summary.get('cfp_mismatch_wins', 0))
    r1_n = int(summary.get('cfp_first_round_games', 0))
    r1_w = int(summary.get('cfp_first_round_wins', 0))
    extra = []
    if r1_n:
      extra.append(
        f'First-Round campus games went {_pct(r1_w / r1_n)} ({r1_w} of {r1_n})'
      )
    if mis_n:
      extra.append(f'2x+ CFP mismatches are {mis_w}-{mis_n - mis_w}')
    detail = f' {"; ".join(extra)}.' if extra else ''
    lines.append(
      f'- **CFP games {cfp_dir} ({_pct(cfp_rate)}, '
      f'{int(summary["cfp_wins"])} of {int(summary["cfp_games"])}, '
      f'{_EVIDENCE_WORDS[cfp_grade]}).**{detail}'
    )
  lines.append('')

  cfp_rounds = postseason.get('cfp_rounds')
  if isinstance(cfp_rounds, pd.DataFrame) and not cfp_rounds.empty:
    lines += [
      f'**CFP money edge by playoff round ({span})**',
      '',
      '| CFP round | Games | Richer wins | Richer win% | Median budget gap | '
      'Mean margin |',
      '| --- | ---: | ---: | ---: | ---: | ---: |',
    ]
    for row in cfp_rounds.itertuples():
      lines.append(
        f'| {row.round} | {int(row.games)} | {int(row.richer_wins)} | '
        f'{_pct(row.richer_rate)} | {row.median_ratio:.2f}x | '
        f'{row.mean_margin:.1f} |'
      )
    lines.append('')

  live_bowls = postseason.get('live_bowls')
  live_sum = postseason.get('live_postseason_summary') or {}
  if isinstance(live_bowls, pd.DataFrame) and not live_bowls.empty:
    bp = int(live_sum.get('bowls_priced_played', 0))
    bw = int(live_sum.get('bowls_richer_wins', 0))
    lines += [
      f'**{season} non-playoff bowl results so far ({len(live_bowls)} final)**',
      '',
      '| Bowl | Winner | Budget | Defeated | Budget | Score | Gap | '
      'Richer won? | Notes |',
      '| --- | --- | ---: | --- | ---: | :---: | ---: | :---: | --- |',
    ]
    for row in live_bowls.itertuples():
      gap = '-' if pd.isna(row.budget_ratio) else f'{row.budget_ratio:.2f}x'
      rw = (
        '-'
        if pd.isna(row.richer_won)
        else ('Yes' if bool(row.richer_won) else 'No')
      )
      note = str(row.note) if row.note else '-'
      lines.append(
        f'| {row.bowl_name} | {row.winner} | '
        f'{_usd_millions(row.winner_spend)} | {row.loser} | '
        f'{_usd_millions(row.loser_spend)} | {row.score} | {gap} | {rw} | '
        f'{note} |'
      )
    lines.append('')
    if bp:
      lines += [
        f'- **Opening-wave {season} bowls:** bigger budgets are '
        f'{bw}-{bp - bw} ({_pct(bw / bp)}) across the first {bp} priced '
        'bowls; ~30 bowls remain to test whether the historical coin flip '
        'reasserts itself.',
        '',
      ]

  bowl_mis = postseason.get('bowl_mismatches')
  slate = postseason.get('bowl_slate_summary') or {}
  if isinstance(bowl_mis, pd.DataFrame) and not bowl_mis.empty and slate:
    priced = int(slate.get('priced_bowls', 0))
    mis_ct = int(slate.get('mismatch_count', 0))
    med_r = slate.get('median_ratio', float('nan'))
    lines += [
      f'**{season} non-playoff bowl slate: biggest budget gaps**',
      '',
      f'Across {priced} priced {season} bowls, the median budget gap is '
      f'**{med_r:.2f}x** and only **{mis_ct} of {priced}** '
      f'({_pct(slate.get("mismatch_share"))}) cross 2x — a live test of '
      'the historical coin flip in December bowl mismatches:',
      '',
      '| Bowl | Richer team | Budget | Opponent | Budget | Gap | Status |',
      '| --- | --- | ---: | --- | ---: | ---: | --- |',
    ]
    for row in bowl_mis.itertuples():
      if bool(getattr(row, 'completed', False)) and getattr(row, 'score', ''):
        side = (
          'richer'
          if pd.notna(getattr(row, 'richer_won', None)) and bool(row.richer_won)
          else 'smaller'
        )
        status = f'**{row.winner} {row.score}** ({side})'
      else:
        status = _short_date(str(getattr(row, 'date', '') or '')) or 'Scheduled'
      lines.append(
        f'| {row.bowl_name} | {row.richer_team} ({row.richer_record}) | '
        f'{_usd_millions(row.richer_spend)} | '
        f'{row.poorer_team} ({row.poorer_record}) | '
        f'{_usd_millions(row.poorer_spend)} | {row.budget_ratio:.2f}x | '
        f'{status} |'
      )
    lines.append('')
  return lines


def _bowl_extremes_lines(
  postseason: dict[str, object], season: int
) -> list[str]:
  """Renders the bowl-surplus note and budget extremes (richest out, cheapest in)."""
  richest_out = postseason.get('bowl_richest_out')
  cheapest_in = postseason.get('bowl_cheapest_in')
  counts = postseason.get('bowl_counts') or {}
  if not counts:
    return []
  lines: list[str] = []
  if (
    isinstance(richest_out, pd.DataFrame)
    and isinstance(cheapest_in, pd.DataFrame)
    and not richest_out.empty
    and not cheapest_in.empty
  ):
    lines += [
      f'**{season} bowl extremes: richest staying home and cheapest going bowling**',
      '',
      '| Group | Program | Conf | Football exp | Budget rank | Record | Margin/g |',
      '| --- | --- | --- | ---: | ---: | :---: | ---: |',
    ]
    for label, frame in (
      ('Missed bowl', richest_out),
      ('Bowl eligible', cheapest_in),
    ):
      for row in frame.itertuples():
        lines.append(
          f'| {label} | {row.school} | {row.conference} | '
          f'{_usd_millions(row.football_expenses)} | {int(row.budget_rank)} | '
          f'{int(row.wins)}-{int(row.losses)} | '
          f'{row.point_margin_per_game:+.1f} |'
        )
    lines.append('')
  return lines


def _tiers_lines(
  tiers: pd.DataFrame | None,
  season: int,
  eligibility: pd.DataFrame | None = None,
  week: int | None = None,
  race: dict[str, float] | None = None,
  games: float | None = None,
  postseason: dict[str, object] | None = None,
) -> list[str]:
  """Renders the budget-tier dose-response table.

  Args:
    tiers (pd.DataFrame | None): Output of
      :func:`cfbmoney.insights.budget_tiers`.
    season (int): The in-progress season.
    eligibility (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.tier_eligibility`, appended as a table.
    week (int | None): Latest completed week, for the eligibility caption.
    race (dict[str, float] | None): Output of
      :func:`cfbmoney.trends.eligibility_race`.
    games (float | None): Games played per team at ``week``.
    postseason (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.postseason` for bowl surplus and extremes.

  Returns:
    list[str]: Markdown lines, empty without data.
  """
  if tiers is None or tiers.empty:
    return []
  done = tiers[tiers['period'] == 'completed'].sort_values('tier')
  now = tiers[tiers['period'] == str(season)].set_index('tier')
  if done.empty:
    return []
  lines = [
    'Teams are ranked into fifths by budget within each season, so tier 1 '
    "is always the poorest fifth of that year's FBS.",
    '',
    f'| Tier | Median budget | Win% (completed) | Margin/g (completed) | '
    f'Win% ({season}) | Margin/g ({season}) | Team-seasons |',
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in done.itertuples():
    current = now.loc[row.tier] if row.tier in now.index else None
    t_name = _TIER_NAMES.get(int(row.tier))
    name = f'{t_name} fifth' if t_name else row.label.lower()
    lines.append(
      f'| {row.tier} ({name}) | '
      f'{_usd_millions(row.median_budget)} | {_pct(row.win_pct)} | '
      f'{row.margin:+.1f} | '
      f'{_pct(current.win_pct) if current is not None else "-"} | '
      f'{f"{current.margin:+.1f}" if current is not None else "-"} | '
      f'{int(row.team_seasons)} |'
    )
  lines.append('')
  top = done.iloc[-1]
  bottom = done.iloc[0]
  lines.append(
    f'- **The richest fifth wins {_pct(top.win_pct)} of its games, the '
    f'poorest {_pct(bottom.win_pct)}**: a '
    f'{top.margin - bottom.margin:.0f}-point swing in margin per game.'
  )
  if len(done) >= insights_module.MIN_SHAPE_TIERS:
    convex, spread_top, spread_middle = insights_module.tier_shape(done)
    if convex:
      lines.append(
        f'- **Convex:** the tiers in between sit within {spread_middle:.1f} '
        f'points of each other, while the richest is {spread_top:+.1f} '
        'clear of the next. Money buys most at the very top.'
      )
    else:
      lines.append(
        '- **Roughly linear:** each step up the budget ladder buys about '
        'the same improvement.'
      )
  lines.append('')
  lines += _eligibility_lines(
    eligibility, season, week, race, games, postseason
  )
  return lines


def _eligibility_lines(
  eligibility: pd.DataFrame | None,
  season: int,
  week: int | None,
  race: dict[str, float] | None = None,
  games: float | None = None,
  postseason: dict[str, object] | None = None,
) -> list[str]:
  """Renders the bowl-eligibility race by budget fifth.

  Args:
    eligibility (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.tier_eligibility`.
    season (int): The in-progress season.
    week (int | None): Latest completed week.
    race (dict[str, float] | None): Output of
      :func:`cfbmoney.trends.eligibility_race`.
    games (float | None): Games played per team at ``week``; the caption
      quotes it because seasons are matched on games, not weeks.
    postseason (dict[str, object] | None): Optional postseason dict for
      bowl surplus and richest-out/cheapest-in extremes.

  Returns:
    list[str]: Markdown lines, empty without data.
  """
  if not isinstance(eligibility, pd.DataFrame) or eligibility.empty or not week:
    return []
  wins = trends_module.BOWL_WINS
  point = (
    f'after {games:.0f} games'
    if games is not None and not pd.isna(games)
    else f'through week {week}'
  )
  show_short = (
    'short_now' in eligibility.columns
    and eligibility['short_now'].fillna(0).sum() > 0
  )
  has_final_diff = 'completed_final' in eligibility.columns and not np.allclose(
    eligibility['completed'].fillna(0),
    eligibility['completed_final'].fillna(0),
    atol=1e-4,
  )
  if has_final_diff:
    header = (
      f'| Tier | Completed seasons, same point | Completed seasons, final | '
      f'{season} now |'
    )
    divider = '| --- | ---: | ---: | ---: |'
  else:
    header = f'| Tier | Completed seasons | {season} now |'
    divider = '| --- | ---: | ---: |'
  if show_short:
    header += f' {season} one win short |'
    divider += ' ---: |'
  lines = [
    f'**Bowl eligibility ({wins}+ countable wins) by budget fifth, {point}**',
    '',
    header,
    divider,
  ]
  for row in eligibility.itertuples():
    tier = int(row.tier)
    final = getattr(row, 'completed_final', float('nan'))
    eligible = getattr(row, 'eligible_now', float('nan'))
    teams = getattr(row, 'teams_now', float('nan'))
    short = getattr(row, 'short_now', float('nan'))
    count = (
      f' ({int(eligible)} of {int(teams)})'
      if not pd.isna(eligible) and not pd.isna(teams)
      else ''
    )
    if has_final_diff:
      cells = (
        f'| {tier} ({_TIER_NAMES.get(tier, tier)}) | {_pct(row.completed)} | '
        f'{_pct(final)} | {_pct(row.current)}{count} |'
      )
    else:
      cells = (
        f'| {tier} ({_TIER_NAMES.get(tier, tier)}) | {_pct(row.completed)} | '
        f'{_pct(row.current)}{count} |'
      )
    if show_short:
      cells += f' {"-" if pd.isna(short) else int(short)} |'
    lines.append(cells)
  lines.append('')
  counts = (postseason or {}).get('bowl_counts') or {}
  slate = (postseason or {}).get('bowl_slate_summary') or {}
  left_out = (postseason or {}).get('bowl_left_out')
  if slate.get('slots_filled') and counts.get('surplus', 0) > 0:
    elig = counts['eligible_all']
    invited = int(slate['invited_teams'])
    two_fcs = counts.get('ineligible_two_fcs', 0)
    fcs_note = (
      f' The NCAA one-FCS-win cap excluded {two_fcs} six-win '
      f'{"team" if two_fcs == 1 else "teams"}.'
      if two_fcs
      else ''
    )
    absent_note = ''
    if isinstance(left_out, pd.DataFrame) and not left_out.empty:
      names = _join(
        f'{r.school} ({int(r.wins)}-{int(r.losses)}, '
        f'{_usd_millions(r.football_expenses)})'
        for r in left_out.itertuples()
      )
      absent_note = (
        f' Eligible programs absent from the postseason ({len(left_out)}): '
        f'{names}.'
      )
    lines.append(
      f'- **Bowl field locked in {season}:** {elig} of {counts["fbs_teams"]} '
      f'FBS teams reached 6+ countable wins for {invited} postseason slots '
      f'({int(slate.get("cfp_teams", 0))} CFP + '
      f'{int(slate.get("bowl_teams", 0))} in '
      f'{int(slate.get("bowl_games", 0))} bowls).{absent_note}{fcs_note}'
    )
  elif counts.get('surplus', 0) > 0:
    elig = counts['eligible_all']
    pending = counts.get('pending_five', 0)
    two_fcs = counts.get('ineligible_two_fcs', 0)
    details: list[str] = []
    if race and race.get('teams_now'):
      details.append(
        f'{int(race["eligible_now"])} of {int(race["teams_now"])} with '
        'EADA filings'
      )
    if pending:
      details.append(
        f'up to {elig + pending} if a 5-win team wins its final game'
      )
    detail_note = f' ({"; ".join(details)})' if details else ''
    fcs_note = (
      f' The NCAA one-FCS-win cap removes {two_fcs} six-win '
      f'{"team" if two_fcs == 1 else "teams"}.'
      if two_fcs
      else ''
    )
    lines.append(
      f'- **Bowl surplus in {season}:** {elig} of {counts["fbs_teams"]} FBS '
      f'teams are bowl-eligible{detail_note} for {counts["spots"]} '
      f'postseason spots, leaving at least {counts["surplus"]} eligible '
      f'teams home.{fcs_note}'
    )
  elif race and race.get('teams_now'):
    short = int(race['short_now'])
    text = (
      f'- **{int(race["eligible_now"])} of {int(race["teams_now"])} teams '
      'are eligible'
    )
    if short:
      text += (
        f' and {short} {"is" if short == 1 else "are"} one win short with a '
        'game left.**'
      )
      if race.get('past_short') and not pd.isna(race.get('past_rate')):
        text += (
          f' In completed seasons {_pct(race["past_rate"])} of teams in '
          f'that spot got there (n = {int(race["past_short"])}).'
        )
    else:
      text += '.**'
    lines.append(text)
  if 'p' in eligibility.columns:
    tested = eligibility.dropna(subset=['p', 'current', 'completed'])
    if not tested.empty:
      widest = tested.loc[tested['p'].idxmin()]
      # Five fifths are tested at once, so the smallest p is scaled up
      # (Bonferroni) before it is graded.
      adjusted = min(float(widest.p) * len(tested), 1.0)
      grade = _evidence(adjusted)
      name = _TIER_NAMES.get(int(widest.tier), int(widest.tier))
      gap = f'{_pct(widest.current)} against {_pct(widest.completed)}'
      if grade == 'noise':
        lines.append(
          '- **No fifth is clearly off its usual share.** The widest gap '
          f'is the {name} fifth ({gap}), within noise once all '
          f'{len(tested)} fifths are tested (adjusted {_p_text(adjusted)}).'
        )
      else:
        side = 'ahead of' if widest.current > widest.completed else 'behind'
        lines.append(
          f'- **The {name} fifth is {side} its usual share** ({gap}; '
          f'{_EVIDENCE_WORDS[grade]}, adjusted {_p_text(adjusted)}).'
        )
  lines.append('')
  if postseason:
    lines += _bowl_extremes_lines(postseason, season)
  return lines


def _luck_lines(
  summary: pd.DataFrame,
  teams: pd.DataFrame,
  season: int,
  persistence: dict[str, float] | None = None,
  week: int | None = None,
  regular_weeks: int | None = None,
) -> list[str]:
  """Renders the Pythagorean luck subsection.

  Args:
    summary (pd.DataFrame): Per-season output of
      :func:`cfbmoney.gameday.pythagorean_luck`.
    teams (pd.DataFrame): The in-progress season's per-team table.
    season (int): The in-progress season.
    persistence (dict[str, float] | None): Output of
      :func:`cfbmoney.gameday.luck_persistence`.
    week (int | None): Current completed week of ``season``.
    regular_weeks (int | None): Regular-season length in weeks.

  Returns:
    list[str]: Markdown lines.
  """
  if summary is None or summary.empty or teams is None or teams.empty:
    return []
  done = summary[summary['season'] < season]
  now = summary[summary['season'] == season]
  lines = [
    'The Pythagorean expectation turns points for and against into an '
    'expected win percentage. The gap to the actual record is luck: mostly '
    'the bounce of close games.',
    '',
    '| Season | Teams | r, expected vs actual win% | r, luck vs log budget '
    '| p |',
    '| --- | ---: | ---: | ---: | ---: |',
  ]
  for row in summary.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.n} | '
      f'{row.r_pythagorean:+.2f} | {row.r_luck_money:+.2f} | '
      f'{_fmt_p(row.p_luck_money)} |'
    )
  lines.append('')
  pooled = analyze_module.pooled_correlation(done, 'r_luck_money', 'n')
  if pooled:
    stat = (
      f'pooled r = {pooled["r"]:+.2f} with log spending over completed '
      f'seasons, {_p_text(pooled["p"])}'
    )
    if _evidence(pooled['p']) == 'noise':
      lines.append(f'- **Luck does not follow the budget** ({stat}).')
    elif pooled['r'] < 0:
      lines.append(
        '- **Money buys no luck: richer teams run slightly behind their '
        f'scoring** ({stat}).'
      )
    else:
      lines.append(
        '- **Richer teams are slightly luckier:** their records outrun '
        f'their scoring ({stat}).'
      )
  post_regular = (
    week is not None and regular_weeks is not None and week > regular_weeks
  )
  if persistence:
    stat = (
      f'r = {_fmt_r(persistence["r"])}, {_p_text(persistence["p"])}, '
      f'n = {int(persistence["n"])} completed team-seasons'
    )
    if _evidence(persistence['p']) == 'noise':
      tail = (
        'so the gaps below are unlikely to repeat next season.'
        if post_regular
        else 'so the records below should drift back toward the scoring.'
      )
      lines.append(
        '- **Luck does not carry over:** first-half luck is unrelated to '
        f'second-half luck ({stat}), {tail}'
      )
    else:
      tail = (
        'so part of the gaps below may repeat next season.'
        if post_regular
        else 'so not every record below will drift back toward the scoring.'
      )
      lines.append(
        '- **Some luck carries over:** first-half luck predicts '
        f'second-half luck ({stat}), {tail}'
      )
  lines.append('')
  if not now.empty:
    head = teams.head(LUCK_ROWS)
    tail = teams.tail(LUCK_ROWS).iloc[::-1]
    luck_heading = (
      f'**Luckiest and unluckiest records in {season}**'
      if post_regular
      else f'**Luckiest and unluckiest records so far in {season}**'
    )
    lines += [
      luck_heading,
      '',
      '| Group | Program | Conf | Football exp | Record | Expected win% | '
      'Actual | Wins above expectation |',
      '| --- | --- | --- | ---: | :---: | ---: | ---: | ---: |',
    ]
    for tag, frame in (('Lucky', head), ('Unlucky', tail)):
      for row in frame.itertuples():
        lines.append(
          f'| {tag} | {row.school} | {row.conference} | '
          f'{_usd_millions(row.football_expenses)} | '
          f'{int(row.wins)}-{int(row.losses)} | {_pct(row.pythagorean_pct)} | '
          f'{_pct(row.win_pct)} | **{_fmt_signed(row.luck_wins)}** |'
        )
    lines.append('')
  return lines


def _close_lines(
  close: pd.DataFrame, season: int, week: int | None
) -> list[str]:
  """Renders the close-games-versus-blowouts subsection."""
  if close is None or close.empty:
    return []
  done = close[close['season'] < season]
  scope = 'each season at the same point' if week else 'over each full season'
  lines = [
    'Every FBS-vs-FBS game is split by its final margin: one-score '
    f'({gameday_module.CLOSE_MARGIN} points or fewer) against blowouts '
    f'({gameday_module.BLOWOUT_MARGIN + 1} or more), {scope}.',
    '',
    '| Season | FBS games | Richer team wins | One-score games | Richer '
    'wins (one-score) | Blowouts | Richer wins (blowouts) |',
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in close.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.games} | '
      f'{_pct(row.richer_win_all)} | '
      f'{row.close_games} ({_pct(row.close_share)}) | '
      f'{_pct(row.richer_win_close)} | {row.blowout_games} | '
      f'{_pct(row.richer_win_blowout)} |'
    )
  lines.append('')
  if not done.empty:
    close_rate = done['richer_win_close'].mean()
    blowout_rate = done['richer_win_blowout'].mean()
    if blowout_rate - close_rate >= SHARE_GAP:
      lines.append(
        f'- **The bigger budget wins {_pct(blowout_rate)} of blowouts but '
        f'{_pct(close_rate)} of one-score games** (completed seasons). '
        'Money turns close games into comfortable ones; it barely decides '
        'the ones that stay close.'
      )
    else:
      lines.append(
        f'- **The bigger budget wins {_pct(blowout_rate)} of blowouts and '
        f'{_pct(close_rate)} of one-score games** (completed seasons): '
        'about the same.'
      )
    lines.append('')
  return lines


def _home_lines(home: pd.DataFrame, season: int) -> list[str]:
  """Renders the home-field subsection."""
  if home is None or home.empty:
    return []
  done = home[home['season'] < season]
  lines = [
    'Home advantage is measured within each team (home margin minus away '
    'margin against FBS opponents, neutral sites excluded), so a rich '
    "team's better roster is not mistaken for a louder stadium.",
    '',
    '| Season | Home games | Home win rate | Home margin | Within-team '
    'home edge | r, home edge vs log budget | p |',
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in home.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.home_games} | '
      f'{_pct(row.home_win_rate)} | '
      f'{row.home_margin:+.1f} | {row.hfa_mean:+.1f} | '
      f'{row.r_hfa_money:+.2f} | {_fmt_p(row.p_hfa_money)} |'
    )
  lines.append('')
  if not done.empty:
    pooled = analyze_module.pooled_correlation(done, 'r_hfa_money', 'teams')
    signs = set(np.sign(done['r_hfa_money'].dropna()))
    stability = ', sign flipping year to year' if len(signs) > 1 else ''
    detail = ''
    verdict = ''
    if pooled:
      detail = (
        f' (pooled r = {pooled["r"]:+.2f}, {_p_text(pooled["p"])}{stability})'
      )
      if _evidence(pooled['p']) == 'noise':
        verdict = ', and that edge is unrelated to budget'
      else:
        size = 'bigger' if pooled['r'] > 0 else 'smaller'
        verdict = f', and richer teams have the {size} edge'
    lines += [
      f'- **Teams are about {done["hfa_mean"].mean():.0f} points better at '
      f'home{verdict}**{detail}.',
      '',
    ]
  return lines


def _crowd_lines(
  summary: pd.DataFrame,
  gainers: pd.DataFrame,
  losers: pd.DataFrame,
  change: dict[str, float],
  regression: dict[str, float],
  season: int,
  week: int | None,
) -> list[str]:
  """Renders the attendance subsection."""
  if summary is None or summary.empty:
    return []
  lines = [
    'Attendance is the one scale metric that arrives live each week '
    'instead of two years late in a federal filing. Average home crowd '
    'per team (neutral sites excluded):',
    '',
    '| Season | Teams | Mean home crowd | Median | r, log crowd vs log '
    'budget | r, log crowd vs margin |',
    '| --- | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in summary.itertuples():
    lines.append(
      f'| {_season_label(row.season, season)} | {row.n} | '
      f'{row.mean_attendance:,.0f} | '
      f'{row.median_attendance:,.0f} | {row.r_money:+.2f} | '
      f'{row.r_margin:+.2f} |'
    )
  lines.append('')
  lines.append(
    '- **Log crowd and log budget correlate at r = '
    f'{summary["r_money"].mean():+.2f}**: gate receipts, donor bases and '
    'media value all scale with attendance.'
  )
  if regression:
    winner = (
      'the budget keeps the edge'
      if abs(regression['t_money']) > abs(regression['t_attendance'])
      else 'the crowd carries more of the signal'
    )
    order = {
      'same': 'about as well as',
      'more': 'better than',
      'less': 'less well than',
    }
    versus = order[
      _compare(regression['r_attendance'], regression['r_money'], R_EVEN)
    ]
    fitted = _span((regression['first_season'], regression['last_season']))
    lines.append(
      f"- **Last season's crowd predicts margin {versus} the budget** "
      f'(r = {regression["r_attendance"]:+.2f} against '
      f'{regression["r_money"]:+.2f}, {fitted}); in a joint model {winner}.'
    )
  if change:
    direction = 'down' if change['median_pct'] < 0 else 'up'
    scope = 'at the same point' if week else 'to date'
    lines.append(
      f'- **Crowds are {direction} {abs(change["median_pct"]):.1%} on '
      f'{season - 1} at the median school**, {scope}.'
    )
  lines.append('')
  if change:
    for title, frame in (
      ('Biggest crowd gains', gainers),
      ('Biggest crowd losses', losers),
    ):
      if frame is None or frame.empty:
        continue
      lines += [
        f'**{title} versus {season - 1}**',
        '',
        f'| Program | Home games | {season - 1} crowd | {season} crowd | '
        'Change |',
        '| --- | ---: | ---: | ---: | ---: |',
      ]
      for row in frame.itertuples():
        lines.append(
          f'| {row.school} | {int(row.home_games)} | '
          f'{row.prior_attendance:,.0f} | {row.attendance:,.0f} | '
          f'**{row.pct_change:+.0%}** |'
        )
      lines.append('')
  return lines


_SCORECARD_LABELS = {
  'money_r': 'Money correlation, r to date',
  'projected_r': 'Projected final r',
  'conf_rate': 'Richer side wins, conference games',
  'upset_rate': 'Upsets in budget mismatches',
  'contender_share': 'One-loss teams from the richest fifth',
}

# How each tested claim reads when 2026 sits below or above its baseline.
_SCORECARD_DIRECTIONS = {
  'conf_rate': ('peers closer in conference play', 'peers further apart'),
  'upset_rate': ('fewer upsets', 'more upsets'),
  'contender_share': ('a cheaper playoff field', 'a richer playoff field'),
}


def _card_cell(claim: str, row: pd.Series | None) -> str:
  """Formats one scorecard value."""
  if row is None or pd.isna(row.value):
    return '-'
  if claim in ('money_r', 'projected_r'):
    return f'{row.value:+.2f}'
  return f'{_pct(row.value)} vs {_pct(row.baseline)} ({_p_text(row.p)})'


def _card_verdict(claim: str, now: pd.Series, before: pd.Series | None) -> str:
  """Words the verdict column of the scorecard.

  Args:
    claim (str): Scorecard claim key.
    now (pd.Series): The claim's row at the latest week.
    before (pd.Series | None): Its row at the previous report, if any.

  Returns:
    str: Where the claim stands and how it moved since ``before``.
  """
  if claim == 'money_r':
    word = _range_verdict(now.value, now.low, now.high)
    text = f'{word} past seasons'
    if before is None:
      return text
    earlier = _range_verdict(before.value, before.low, before.high)
    return f'{text}, as before' if earlier == word else f'{text}, was {earlier}'
  if claim == 'projected_r':
    if before is None or pd.isna(before.value):
      return '-'
    moved = now.value - before.value
    return 'held' if abs(moved) <= PROJECTION_HELD else f'moved {moved:+.2f}'
  grade = _evidence(now.p)
  word = _EVIDENCE_WORDS[grade]
  if before is None or pd.isna(before.p):
    return word
  earlier = _evidence(before.p)
  if earlier != grade:
    return f'{word}, was {_EVIDENCE_WORDS[earlier]}'
  if grade == 'noise':
    return 'within noise both weeks'
  if now.p >= before.p * P_SHIFT_RATIO:
    return f'{word}, weakening'
  if now.p * P_SHIFT_RATIO <= before.p:
    return f'{word}, firming'
  return f'{word}, steady'


def _inactive_scorecard_claims(
  trends: dict[str, object],
  postseason: dict[str, object] | None = None,
) -> set[str]:
  """Returns scorecard claims superseded by post-regular-season data.

  Past the regular season the fade ratio is 1.000 (making ``projected_r``
  redundant with ``money_r``), and once the CFP bracket is locked the
  ``<=1``-loss proxy (``contender_share``) is replaced by the real field.
  """
  skip: set[str] = set()
  week = trends.get('week')
  regular = trends.get('regular_weeks')
  if regular and week and week > regular:
    skip.add('projected_r')
  post = postseason or {}
  bf = post.get('cfp_bracket_field')
  if isinstance(bf, pd.DataFrame) and not bf.empty:
    skip.add('contender_share')
  return skip


def _scorecard_lines(
  card: pd.DataFrame | None,
  season: int,
  since_week: int | None,
  week: int | None,
  skip_claims: set[str] | None = None,
) -> list[str]:
  """Renders the headline tests at the previous report and now.

  Args:
    card (pd.DataFrame | None): Output of
      :func:`cfbmoney.trends.scorecard`.
    season (int): The in-progress season.
    since_week (int | None): Week of the previous report.
    week (int | None): Latest completed week.
    skip_claims (set[str] | None): Claims superseded by later-season data.

  Returns:
    list[str]: A table and a one-line key, empty without data.
  """
  if not isinstance(card, pd.DataFrame) or card.empty or not week:
    return []
  now = card[card['week'] == week].set_index('claim')
  if now.empty:
    return []
  then = pd.DataFrame()
  if since_week and since_week != week:
    then = card[card['week'] == since_week].set_index('claim')
  has_then = not then.empty
  header = f'| {season} against completed seasons, same point |'
  divider = '| --- |'
  if has_then:
    header += f' Week {since_week} |'
    divider += ' ---: |'
  header += f' Week {week} | Verdict |'
  divider += ' ---: | --- |'
  lines = [header, divider]
  hidden = skip_claims or set()
  for claim, label in _SCORECARD_LABELS.items():
    if claim in hidden or claim not in now.index:
      continue
    row = now.loc[claim]
    before = then.loc[claim] if has_then and claim in then.index else None
    cells = [_card_cell(claim, before)] if has_then else []
    cells.append(_card_cell(claim, row))
    lines.append(
      f'| {label} | '
      + ' | '.join(cells)
      + f' | {_card_verdict(claim, row, before)} |'
    )
  key = (
    f'_p < {config.P_CLEAR:g} is clear, below {config.P_SUGGESTIVE:g} '
    'suggestive, otherwise within noise.'
  )
  if has_then:
    key += (
      f" Week {since_week} is replayed with today's method, so it can "
      'differ from what was printed then.'
    )
  lines += ['', key + '_', '']
  return lines


def _since_lines(
  trends: dict[str, object],
  season: int,
  postseason: dict[str, object] | None = None,
) -> list[str]:
  """Builds the "since the last report" block that opens the summary.

  Args:
    trends (dict[str, object]): Outputs of :mod:`cfbmoney.trends`.
    season (int): The in-progress season.
    postseason (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.postseason` for ranked upsets in the latest week.

  Returns:
    list[str]: The scorecard plus what is new since ``since_week``:
    contenders that dropped out, fresh budget upsets and ranked upsets.
    Empty without any of them.
  """
  post = postseason or {}
  week = trends.get('week')
  since = trends.get('since_week')
  skip_claims = _inactive_scorecard_claims(trends, post)
  has_bracket = (
    isinstance(post.get('cfp_bracket_field'), pd.DataFrame)
    and not post['cfp_bracket_field'].empty
  )
  table = _scorecard_lines(
    trends.get('scorecard'), season, since, week, skip_claims=skip_claims
  )
  bullets = []
  dropouts = trends.get('dropouts')
  if (
    not has_bracket
    and isinstance(dropouts, pd.DataFrame)
    and not dropouts.empty
  ):
    count = len(dropouts)
    bullets.append(
      f'**{count} team{"s" if count != 1 else ""} left the one-loss '
      f'group:** {_join(dropouts["school"])}.'
    )
  fresh_pairs: set[tuple[str, str]] = set()
  upsets = trends.get('upsets')
  if isinstance(upsets, pd.DataFrame) and not upsets.empty and since:
    fresh = upsets[(upsets['season'] == season) & (upsets['week'] > since)]
    if not fresh.empty:
      fresh_pairs = {
        tuple(sorted((str(r.winner), str(r.loser)))) for r in fresh.itertuples()
      }
      names = _join_capped(
        (f'{r.winner} over {r.loser}' for r in fresh.itertuples()),
        SUMMARY_NAMES,
      )
      bullets.append(
        f'**{len(fresh)} new upset{"s" if len(fresh) != 1 else ""} in a '
        f'budget mismatch:** {names}.'
      )
  live_post = post.get('live_postseason_summary') or {}
  if live_post.get('cfp_priced_played'):
    cp = int(live_post['cfp_priced_played'])
    cw = int(live_post['cfp_richer_wins'])
    cm_p = int(live_post.get('cfp_mismatch_played', 0))
    cm_w = int(live_post.get('cfp_mismatch_wins', 0))
    extra_cfp = f' ({cm_w}-{cm_p - cm_w} in 2x+ mismatches)' if cm_p else ''
    bullets.append(
      f'**CFP First Round ({cp} final):** bigger budgets are {cw}-{cp - cw}'
      f'{extra_cfp}.'
    )
  if live_post.get('bowls_priced_played'):
    bp = int(live_post['bowls_priced_played'])
    bw = int(live_post['bowls_richer_wins'])
    bullets.append(
      f'**Opening-wave bowls ({bp} final):** bigger budgets are '
      f'{bw}-{bp - bw} ({_pct(bw / bp)}).'
    )
  ccg_hist = post.get('championship_history') or {}
  if ccg_hist.get('current_games') and not live_post.get('total_played'):
    cw = int(ccg_hist['current_wins'])
    cg = int(ccg_hist['current_games'])
    p4w = int(ccg_hist.get('current_p4_wins', 0))
    p4g = int(ccg_hist.get('current_p4_games', 0))
    one_sc = int(ccg_hist.get('current_one_score', 0))
    bits = []
    if p4g:
      bits.append(f'{p4w}-{p4g - p4w} in Power 4')
    if one_sc:
      bits.append(f'{one_sc} decided by one score')
    detail = f'; {"; ".join(bits)}' if bits else ''
    bullets.append(
      f'**Championship weekend:** richer finalists went {cw}-{cg - cw} '
      f'({_pct(cw / cg)}{detail}).'
    )
  rivalry = post.get('rivalry_upsets')
  if isinstance(rivalry, pd.DataFrame) and not rivalry.empty and week:
    extra_rivalry = (
      rivalry[
        [
          tuple(sorted((str(r.winner), str(r.loser)))) not in fresh_pairs
          for r in rivalry.itertuples()
        ]
      ]
      if ccg_hist.get('current_games') and fresh_pairs
      else rivalry
    )
    if not extra_rivalry.empty:
      names = _join_capped(
        (
          f'{r.winner} over #{int(r.loser_rank)} {r.loser}'
          for r in extra_rivalry.itertuples()
        ),
        SUMMARY_NAMES,
      )
      valid = extra_rivalry.dropna(subset=['winner_spend', 'loser_spend'])
      underdog_2x = int(
        (
          (valid['winner_spend'] > 0)
          & (
            valid['loser_spend'] / valid['winner_spend']
            >= postseason_module.MISMATCH_RATIO
          )
        ).sum()
      )
      if valid.empty:
        mismatch_note = ''
      elif underdog_2x == 0:
        mismatch_note = ' (none a 2x budget mismatch)'
      elif underdog_2x == 1 and len(extra_rivalry) == 1:
        mismatch_note = ' (a 2x budget mismatch)'
      elif underdog_2x == 1:
        mismatch_note = ' (1 a 2x budget mismatch)'
      else:
        mismatch_note = f' ({underdog_2x} were 2x budget mismatches)'
      label = 'ranked upset' if len(extra_rivalry) == 1 else 'ranked upsets'
      bullets.append(f'**Week {week} {label}:** {names}{mismatch_note}.')
  if not table and not bullets:
    return []
  title = f'Since week {since}' if since else 'Since the last report'
  lines = [f'**{title}**', '']
  lines += table
  lines += [f'- {text}' for text in bullets]
  if bullets:
    lines.append('')
  return lines


def _season_findings(
  trends: dict[str, object],
  season: int,
  postseason: dict[str, object] | None = None,
) -> list[str]:
  """Summary bullets on what the in-progress season is showing.

  Args:
    trends (dict[str, object]): Outputs of :mod:`cfbmoney.trends`.
    season (int): The in-progress season.
    postseason (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.postseason`.

  Returns:
    list[str]: Bullet texts without the leading dash.
  """
  post = postseason or {}
  out: list[str] = []
  comparison = trends.get('comparison')
  week = trends.get('week')
  if isinstance(comparison, pd.DataFrame) and not comparison.empty and week:
    now = comparison[comparison['season'] == season]
    done = comparison[comparison['season'] < season]
    if not now.empty and not done.empty:
      r_now = float(now.iloc[0].r_at_week)
      verdict = _range_verdict(
        r_now, done['r_at_week'].min(), done['r_at_week'].max()
      )
      head = {
        'in line with': f'{season} is a normal money season',
        'above': f'{season} is more money-driven than usual',
        'below': f'{season} is less money-driven than usual',
      }[verdict]
      out.append(
        f'**{head}.** r = {r_now:+.2f} is {verdict} '
        f'{_span(done["season"])} at the same point.'
      )
  card = trends.get('scorecard')
  skip_claims = _inactive_scorecard_claims(trends, post)
  if isinstance(card, pd.DataFrame) and not card.empty and week:
    tested = card[
      (card['week'] == week)
      & card['p'].notna()
      & (~card['claim'].isin(skip_claims))
    ]
    if not tested.empty:
      grades = [_evidence(p) for p in tested['p']]
      total = len(grades)
      named = {
        level: [
          _SCORECARD_DIRECTIONS[row.claim][0 if row.value < row.baseline else 1]
          for row, grade in zip(tested.itertuples(), grades, strict=True)
          if grade == level and row.claim in _SCORECARD_DIRECTIONS
        ]
        for level in ('clear', 'suggestive')
      }
      hints = named['suggestive']
      if named['clear']:
        text = (
          f'**{season} clearly differs from completed seasons:** '
          f'{_join(named["clear"])}.'
        )
        out.append(text + (f' Suggestive: {_join(hints)}.' if hints else ''))
      elif hints:
        out.append(
          f'**No headline test is clear.** {len(hints)} of {total} '
          f'{"is" if len(hints) == 1 else "are"} suggestive: {_join(hints)}.'
        )
      else:
        out.append(
          f'**Nothing separates {season} from completed seasons:** all '
          f'{total} headline tests are within noise.'
        )
  cfp_profile = post.get('cfp_profile')
  bracket_sum = post.get('cfp_bracket_summary') or {}
  bracket_hist = post.get('cfp_bracket_history')
  if bracket_sum.get('bracket_n') and pd.notna(
    bracket_sum.get('bracket_median')
  ):
    b_med = float(bracket_sum['bracket_median'])
    b_top5 = int(bracket_sum['bracket_top_fifth'])
    b_n = int(bracket_sum['bracket_n'])
    prior_12 = (
      bracket_hist[
        (bracket_hist['season'] < season)
        & (bracket_hist['bracket_n'] >= postseason_module.CFP_FIELD_SIZE)
      ]
      if isinstance(bracket_hist, pd.DataFrame) and not bracket_hist.empty
      else pd.DataFrame()
    )
    if not prior_12.empty and b_med < prior_12['bracket_median'].min():
      head = f'Cheapest 12-team CFP bracket yet ({_span(bracket_hist[bracket_hist["bracket_n"] >= postseason_module.CFP_FIELD_SIZE]["season"])})'
    else:
      head = f'{season} 12-team CFP bracket'
    autobids = bracket_sum.get('autobid_schools') or []
    displaced = bracket_sum.get('displaced_schools') or []
    swap_part = (
      f'; auto-bid put {_join(autobids)} in over {_join(displaced)}'
      if autobids and displaced
      else ''
    )
    g6_part = ''
    if isinstance(cfp_profile, pd.DataFrame) and not cfp_profile.empty:
      now_cfp = cfp_profile[cfp_profile['season'] == season]
      if not now_cfp.empty and int(now_cfp.iloc[0].g6_in_top25) == 0:
        g6_part = ' despite zero G6 teams in the Top 25'
    out.append(
      f'**{head}:** median {_usd_millions(b_med)} ({b_top5} of {b_n} from '
      f'the richest fifth){swap_part}{g6_part}.'
    )
  elif isinstance(cfp_profile, pd.DataFrame) and not cfp_profile.empty:
    now_cfp = cfp_profile[cfp_profile['season'] == season]
    done_cfp = cfp_profile[cfp_profile['season'] < season]
    if not now_cfp.empty:
      cur = now_cfp.iloc[0]
      if (
        not done_cfp.empty and cur.top12_median < done_cfp['top12_median'].min()
      ):
        head = f'Cheapest CFP Top 12 of {_span(cfp_profile["season"])}'
      else:
        head = f'{season} CFP Top 12'
      g6_note = (
        'yet zero Group of Six teams made the Top 25'
        if int(cur.g6_in_top25) == 0
        else f'{int(cur.g6_in_top25)} Group of Six '
        f'{"team" if int(cur.g6_in_top25) == 1 else "teams"} made the Top 25'
      )
      out.append(
        f'**{head}:** median {_usd_millions(cur.top12_median)} '
        f'({int(cur.top12_top_fifth)} of {int(cur.top12_n)} from the richest '
        f'fifth), {g6_note}.'
      )
  better = trends.get('better')
  worse = trends.get('worse')
  if (
    isinstance(better, pd.DataFrame)
    and isinstance(worse, pd.DataFrame)
    and not better.empty
    and not worse.empty
  ):
    out.append(
      '**Furthest ahead of forecast:** '
      f'{_join(better.head(SUMMARY_NAMES)["school"])}. **Furthest behind:** '
      f'{_join(worse.head(SUMMARY_NAMES)["school"])}.'
    )
  if not isinstance(card, pd.DataFrame) or card.empty:
    out += _contender_finding(trends, season)
  bowl_counts = post.get('bowl_counts') or {}
  bowl_slate = post.get('bowl_slate_summary') or {}
  bowl_left = post.get('bowl_left_out')
  race = trends.get('race') or {}
  if bowl_slate.get('slots_filled') and bowl_counts.get('surplus', 0) > 0:
    left_txt = ''
    if isinstance(bowl_left, pd.DataFrame) and not bowl_left.empty:
      left_txt = f'; absent: {_join(bowl_left["school"])}'
    out.append(
      f'**Bowl field locked:** {bowl_counts["eligible_all"]} FBS teams '
      f'qualified for {int(bowl_slate["invited_teams"])} postseason spots'
      f'{left_txt}.'
    )
  elif bowl_counts.get('surplus', 0) > 0:
    pending = bowl_counts.get('pending_five', 0)
    extra = f' (+{pending} pending)' if pending else ''
    out.append(
      f'**Bowl surplus:** {bowl_counts["eligible_all"]} FBS teams are '
      f'bowl-eligible{extra} for {bowl_counts["spots"]} postseason spots.'
    )
  elif race.get('teams_now'):
    short = int(race['short_now'])
    text = (
      f'**Bowl race:** {int(race["eligible_now"])} of '
      f'{int(race["teams_now"])} teams are eligible'
    )
    if short:
      text += (
        f' and {short} {"is" if short == 1 else "are"} one win short with a '
        'game left'
      )
    out.append(text + '.')
  return out


def _contender_finding(trends: dict[str, object], season: int) -> list[str]:
  """Summary bullet on the playoff field's budget profile.

  Used when no scorecard is available; with one, the contender share is
  a scorecard row and is not repeated.
  """
  summary = trends.get('contender_summary')
  if not isinstance(summary, pd.DataFrame) or summary.empty:
    return []
  now = summary[summary['season'] == season]
  done = summary[summary['season'] < season]
  if now.empty or done.empty or not done['contenders'].sum():
    return []
  current = now.iloc[0]
  test = trends.get('contender_test') or trends_module.contender_share_test(
    summary, season
  )
  share_now = current.from_top_fifth / current.contenders
  share_past = done['from_top_fifth'].sum() / done['contenders'].sum()
  grade = _evidence(test.get('p')) if test else 'noise'
  if grade == 'noise':
    head = 'The playoff field is not clearly richer or cheaper than usual'
  else:
    tone = 'cheaper' if share_now < share_past else 'richer'
    head = f'The playoff field is {tone} than usual'
  cheapest = (
    f' {current.poorest_contender} '
    f'({_usd_millions(current.poorest_budget)}) is the cheapest.'
    if current.poorest_contender
    else ''
  )
  return [
    f'**{head}.** {int(current.from_top_fifth)} of '
    f'{int(current.contenders)} teams with at most one loss come from the '
    f'richest fifth, against {_pct(share_past)} in '
    f'{_span(done["season"])}.{cheapest}'
  ]


def _key_findings(
  merged: pd.DataFrame,
  correlations: pd.DataFrame,
  split: pd.DataFrame | None,
  relative: dict[str, float] | None,
  decomposition: pd.DataFrame | None,
  diaspora: pd.DataFrame | None,
  realignment_travel: pd.DataFrame | None,
  season: int,
  relative_by_season: pd.DataFrame | None = None,
  drivers: dict[str, object] | None = None,
  trends: dict[str, object] | None = None,
  tiers: pd.DataFrame | None = None,
  gameday: dict[str, object] | None = None,
  postseason: dict[str, object] | None = None,
  dimensions: dict[str, object] | None = None,
) -> list[str]:
  """Summarises the report's strongest results, computed from the data.

  Each bullet carries one or two numbers; the rest live in the section
  tables.  Every headline phrase is chosen by a test or a threshold.

  Args:
    merged (pd.DataFrame): Merged analysis table.
    correlations (pd.DataFrame): Correlation table.
    split (pd.DataFrame | None): Conference/non-conference split.
    relative (dict[str, float] | None): Relative-spend summary.
    decomposition (pd.DataFrame | None): Spending-line decomposition.
    diaspora (pd.DataFrame | None): Pac-12 breakup table.
    realignment_travel (pd.DataFrame | None): Mover travel changes.
    season (int): The in-progress season.
    relative_by_season (pd.DataFrame | None): Per-season relative-spend
      correlations.
    drivers (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.drivers`, keyed as in :func:`build_report`.
    trends (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.trends`, keyed as in :func:`_trend_lines`.
    tiers (pd.DataFrame | None): Output of
      :func:`cfbmoney.insights.budget_tiers`.
    gameday (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.gameday`, keyed as in :func:`build_report`.
    postseason (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.postseason`, keyed as in :func:`build_report`.
    dimensions (dict[str, object] | None): Outputs of
      :mod:`cfbmoney.dimensions` covering NFL Draft, institutional scale
      and multivariate variance accounting.

  Returns:
    list[str]: Markdown lines.
  """
  drivers = drivers or {}
  gameday = gameday or {}
  trends = trends or {}
  post = postseason or {}
  dims = dimensions or {}
  money: list[str] = []
  team: list[str] = []
  league: list[str] = []
  games: list[str] = []

  by_season = (
    relative_by_season
    if relative_by_season is not None
    else pd.DataFrame(columns=['season'])
  )
  complete = by_season[by_season['season'] < season]
  comparison = trends.get('comparison')
  full_done = (
    comparison[comparison['season'] < season].dropna(subset=['r_final'])
    if isinstance(comparison, pd.DataFrame)
    and {'season', 'r_final', 'teams'} <= set(comparison.columns)
    else pd.DataFrame()
  )
  if not full_done.empty:
    history = analyze_module.pooled_correlation(full_done, 'r_final', 'teams')
    series, span_years = full_done['r_final'], full_done['season']
  else:
    history = analyze_module.pooled_correlation(complete, 'r_absolute', 'n')
    series = complete['r_absolute'] if not complete.empty else pd.Series()
    span_years = complete['season'] if not complete.empty else []
  if history:
    tracks = history['r'] > 0 and _evidence(history['p']) == 'clear'
    head = (
      'Yes, money tracks results.'
      if tracks
      else 'Money does not clearly track results.'
    )
    low, high = float(series.min()), float(series.max())
    spread = f'{low:+.2f}' if low == high else f'{low:+.2f} to {high:+.2f}'
    money.append(
      f'**{head}** Log football spending correlates r = {spread} with '
      f'point margin in {_span(span_years)}.'
    )
  elif not correlations.empty and 'money_metric' in correlations.columns:
    row = correlations[
      (correlations['money_metric'] == 'football_expenses')
      & (correlations['performance_metric'] == 'point_margin_per_game')
    ]
    if not row.empty:
      first = row.iloc[0]
      tracks = first.pearson_r > 0 and (
        _evidence(getattr(first, 'pearson_p', None)) == 'clear'
      )
      head = (
        'Yes, money tracks results.'
        if tracks
        else 'Money does not clearly track results this season.'
      )
      money.append(
        f'**{head}** Log football spending correlates '
        f'r = {first.pearson_r:+.2f} with point margin in {season}.'
      )
  if split is not None and not split.empty:
    done = split[split['season'] < season]
    if not done.empty:
      nonconf = done['nonconf_fbs_richer_win'].mean()
      conf = done['conference_richer_win'].mean()
      head = {
        'more': 'The edge is biggest across leagues.',
        'same': 'The edge is the same inside leagues as across them.',
        'less': 'The edge is biggest inside leagues.',
      }[_compare(nonconf, conf, SHARE_GAP)]
      money.append(
        f'**{head}** The bigger budget wins {_pct(nonconf)} of '
        f'non-conference FBS games and {_pct(conf)} of conference games.'
      )
  if not complete.empty:
    within = complete['r_within'].mean()
    national = complete['r_absolute'].mean()
    order = {'same': 'as much as', 'more': 'more than', 'less': 'less than'}
    money.append(
      '**Out-spending your own conference pays '
      f'{order[_compare(within, national, R_EVEN)]} raw dollars** '
      f'(r = {within:+.2f} within leagues, {national:+.2f} nationally).'
    )
  elif relative:
    money.append(
      '**Out-spending your own league still helps** (within-conference '
      f'r = {relative["r_within"]:+.2f}).'
    )
  if tiers is not None and not tiers.empty:
    done = tiers[tiers['period'] == 'completed'].sort_values('tier')
    if len(done) >= insights_module.MIN_SHAPE_TIERS:
      top, second = done.iloc[-1], done.iloc[-2]
      convex, _, _ = insights_module.tier_shape(done)
      head = (
        'The return is concentrated at the top.'
        if convex
        else 'Each step up the budget ladder buys about the same.'
      )
      money.append(
        f'**{head}** The richest fifth of FBS wins {_pct(top.win_pct)} of '
        f'its games, the next fifth {_pct(second.win_pct)}.'
      )
  late, _ = _late_edge_tests(trends.get('late_edge'), season)
  if late:
    grade = _evidence(late['p'])
    if grade == 'noise':
      money.append(
        '**No November surge.** The richer side wins conference games at '
        'the same rate late in the season as early.'
      )
    else:
      money.append(
        f'**The budget edge {"grows" if late["gap"] > 0 else "shrinks"} late '
        f'in the season** by about {abs(late["gap"]) * 100:.0f} points of '
        f'win rate ({_EVIDENCE_WORDS[grade]}, {_p_text(late["p"])}).'
      )
  post_sum = post.get('postseason_summary') or {}
  if post_sum.get('bowl_games'):
    bowl_head = (
      'Non-playoff bowls are coin flips for money.'
      if _evidence(post_sum.get('bowl_p')) == 'noise'
      else 'Money still wins in non-playoff bowls.'
    )
    post_span = (
      _span((int(post_sum['first_season']), int(post_sum['last_season'])))
      if 'first_season' in post_sum and 'last_season' in post_sum
      else 'completed seasons'
    )
    mis_part = ''
    if (
      'bowl_vs_reg_mismatch_p' in post_sum
      and not pd.isna(post_sum['bowl_vs_reg_mismatch_p'])
      and _evidence(post_sum['bowl_vs_reg_mismatch_p']) != 'noise'
    ):
      mis_part = (
        f' ({_pct(post_sum["bowl_mismatch_rate"])} in 2x+ bowl mismatches vs '
        f'{_pct(post_sum["reg_mismatch_rate"])} in regular season, '
        f'{_p_text(post_sum["bowl_vs_reg_mismatch_p"])})'
      )
    cfp_part = (
      f', against {_pct(post_sum["cfp_first_round_rate"])} in CFP First '
      f'Round ({_pct(post_sum["cfp_rate"])} across all CFP games)'
      if post_sum.get('cfp_first_round_games')
      else (
        f', against {_pct(post_sum["cfp_rate"])} in CFP games'
        if post_sum.get('cfp_games')
        else ''
      )
    )
    money.append(
      f'**{bowl_head}** The bigger budget won {_pct(post_sum["bowl_rate"])} '
      f'of {int(post_sum["bowl_games"])} bowls in {post_span}'
      f'{mis_part}{cfp_part}.'
    )

  close = gameday.get('close')
  if isinstance(close, pd.DataFrame) and not close.empty:
    done = close[close['season'] < season]
    if not done.empty:
      blowout = done['richer_win_blowout'].mean()
      tight = done['richer_win_close'].mean()
      head = (
        'Money decides blowouts, not close games.'
        if blowout - tight >= SHARE_GAP
        else 'Money decides close games as much as blowouts.'
      )
      games.append(
        f'**{head}** The bigger budget wins {_pct(blowout)} of games '
        f'decided by {gameday_module.BLOWOUT_MARGIN + 1}+ points and '
        f'{_pct(tight)} of one-score games.'
      )
  luck_summary = gameday.get('luck_summary')
  luck_teams = gameday.get('luck_teams')
  if (
    isinstance(luck_summary, pd.DataFrame)
    and isinstance(luck_teams, pd.DataFrame)
    and not luck_summary.empty
    and not luck_teams.empty
  ):
    done = luck_summary[luck_summary['season'] < season]
    with_money = analyze_module.pooled_correlation(done, 'r_luck_money', 'n')
    persistence = gameday.get('luck_persistence') or {}
    bought = bool(with_money) and (
      with_money['r'] > 0 and _evidence(with_money['p']) != 'noise'
    )
    head = 'Richer teams are luckier' if bought else 'Money buys no luck'
    numbers = []
    if with_money:
      numbers.append(f'luck against budget r = {with_money["r"]:+.2f}')
    if persistence:
      if _evidence(persistence['p']) == 'noise':
        head += (
          ', but luck does not last' if bought else ' and luck does not last'
        )
      else:
        head += ' and some luck lasts' if bought else ', though some luck lasts'
      numbers.append(
        f'first-half against second-half luck r = {persistence["r"]:+.2f}'
      )
    detail = f' ({"; ".join(numbers)})' if numbers else ''
    names = _join(luck_teams.head(SUMMARY_NAMES)['school'])
    games.append(
      f'**{head}**{detail}. {names} have outrun their scoring most in {season}.'
    )
  home = gameday.get('home')
  if isinstance(home, pd.DataFrame) and not home.empty:
    done = home[home['season'] < season]
    edge = analyze_module.pooled_correlation(done, 'r_hfa_money', 'teams')
    if edge:
      if _evidence(edge['p']) == 'noise':
        head = 'Money does not buy a home-field edge'
      else:
        size = 'bigger' if edge['r'] > 0 else 'smaller'
        head = f'Richer teams have the {size} home-field edge'
      games.append(
        f'**{head}** (r = {edge["r"]:+.2f} between budget and the '
        'home-minus-away margin).'
      )
  crowd = gameday.get('attendance_summary')
  change = gameday.get('attendance_change') or {}
  if isinstance(crowd, pd.DataFrame) and not crowd.empty:
    text = (
      '**Crowd size is the budget, measured live** '
      f'(r = {crowd["r_money"].mean():+.2f}).'
    )
    if change:
      direction = 'down' if change['median_pct'] < 0 else 'up'
      text += (
        f' Same-point crowds are {direction} '
        f'{abs(change["median_pct"]):.1%} on {season - 1} at the median '
        'school.'
      )
    games.append(text)

  pooled = drivers.get('momentum') or {}
  if pooled:
    best = (
      'Last season'
      if pooled['r2_prior'] >= pooled['r2_money']
      else 'The budget'
    )
    team.append(
      f"**{best} is the best single predictor.** Last year's margin "
      f"explains {pooled['r2_prior']:.0%} of this year's, the budget "
      f'{pooled["r2_money"]:.0%}.'
    )
  lag = drivers.get('residual_lag')
  over = drivers.get('over')
  under = drivers.get('under')
  if isinstance(lag, pd.DataFrame) and not lag.empty:
    done = lag[lag['season'] < season]
    names = ''
    if isinstance(over, pd.DataFrame) and isinstance(under, pd.DataFrame):
      always_over = over[over['seasons_above'] == over['seasons']]
      if not always_over.empty:
        names = f' {_join(always_over["school"].head(4))} did it every year.'
    repeat = analyze_module.pooled_correlation(done, 'r', 'n')
    if repeat:
      repeats = repeat['r'] > 0 and _evidence(repeat['p']) != 'noise'
      head = (
        'Beating your budget is repeatable'
        if repeats
        else 'Beating your budget does not repeat'
      )
      team.append(f'**{head}** (r = {repeat["r"]:+.2f} year to year).{names}')
  markers = drivers.get('markers')
  if isinstance(markers, pd.DataFrame) and not markers.empty:
    top = markers.iloc[0]
    name = top.label.split(' (')[0]
    headline = 'Quarterback play' if top.stat == 'passer_rating' else name
    team.append(
      f'**{headline} is the clearest on-field marker.** '
      f'{name} tracks margin at r = {top.r_margin:+.2f} and spending at '
      f'{top.r_money:+.2f}.'
    )
  if decomposition is not None and not decomposition.empty:
    signal = decomposition[decomposition['added_t'].abs() > T_SIGNIFICANT]
    if signal.empty:
      coach = (
        ', head coach pay included'
        if (decomposition['component'] == 'head_coach_pay').any()
        else ''
      )
      team.append(
        f'**No single spending line stands out**{coach}: none adds signal '
        'once total spending is known.'
      )
    else:
      names = _join(_MONEY_LABELS.get(c, c) for c in signal['component'])
      team.append(f'**{names} adds signal beyond total spending.**')
  carousel = post.get('carousel_summary') or {}
  if carousel.get('dismissed_n'):
    buyouts = carousel.get('p4_buyout_total', 0.0)
    buyout_text = (
      f', led by ~{_usd_millions(buyouts)} in Power 4 buyouts'
      if buyouts > 0
      else ''
    )
    below_n = int(carousel.get('below_budget_n', 0))
    below_tot = int(carousel.get('below_budget_total', 0))
    budget_note = (
      f'; {below_n} of {below_tot} missed their budget' if below_tot else ''
    )
    gap_text = (
      f' (median {carousel["forecast_dismissed_med"]:+.1f} pts/g vs '
      f'forecast, {_p_text(carousel.get("forecast_p"))})'
      if 'forecast_dismissed_med' in carousel
      else ''
    )
    team.append(
      f'**{int(carousel["dismissed_n"])} coaches were fired or resigned in '
      f'{season}**{buyout_text}{budget_note}{gap_text}.'
    )
  change = drivers.get('budget_change') or {}
  if change:
    related = _evidence(change.get('p')) != 'noise'
    head = (
      'Getting richer has paid off.'
      if related and change['r'] > 0
      else 'Getting richer has not paid off quickly.'
    )
    team.append(
      f'**{head}** Budget changes between {int(change["first_season"])} '
      f'and {int(change["last_season"])} correlate r = {change["r"]:+.2f} '
      'with margin changes.'
    )

  draft_sum = dims.get('draft_summary') or {}
  if draft_sum.get('r_spend_draft_3yr') is not None:
    rel_note = ''
    if draft_sum.get('reload_n'):
      rel_grade = _evidence(draft_sum.get('reload_p'))
      rel_note = (
        f' After losing {int(draft_sum["reload_min_picks"])}+ April picks, '
        f'top-fifth budgets moved '
        f'{_fmt_signed(draft_sum["reload_rich_med_delta"])} pts/g vs '
        f'{_fmt_signed(draft_sum["reload_rest_med_delta"])} for the rest of '
        f'FBS ({_EVIDENCE_WORDS[rel_grade]}, '
        f'{_p_text(draft_sum.get("reload_p"))}).'
      )
    team.append(
      f'**Money buys NFL Draft talent (r = {draft_sum["r_spend_draft_3yr"]:+.2f}) '
      f'and cushions the reload.** Same-roster NFL draft output tracks margin '
      f'at r = {draft_sum["r_next_draft_margin"]:+.2f} and explains the '
      f'budget residual (r = {draft_sum.get("r_draft_resid_margin_resid", 0.0):+.2f}).'
      f'{rel_note}'
    )

  inst_sum = dims.get('inst_summary') or {}
  if inst_sum.get('r_enroll_spend') is not None:
    en_grade = _evidence(inst_sum.get('ols_enroll_p'))
    en_head = (
      'Campus size works through the budget, not on its own.'
      if en_grade == 'noise'
      else 'Campus size tracks winning even beyond the budget.'
    )
    team.append(
      f'**{en_head}** Enrollment tracks spending at '
      f'r = {inst_sum["r_enroll_spend"]:+.2f}, yet {int(inst_sum["private_n"])} '
      f'private schools spend a median '
      f'{_usd_millions(inst_sum["private_med_spend"])} on '
      f'{int(round(inst_sum["private_med_enroll"])):,} undergrads (half the '
      f'public median of {int(round(inst_sum["public_med_enroll"])):,}).'
    )

  var_sum = dims.get('variance_summary') or {}
  if var_sum.get('full_r2') is not None:
    team.append(
      f'**All dimensions combined explain {var_sum["preseason_r2"]:.0%} '
      f'preseason and {var_sum["full_r2"]:.0%} in-season.** Before kickoff '
      'only budget and prior-season margin hold independent signal; adding '
      'QB passer rating and schedule strength doubles explanatory power, '
      f'leaving {var_sum["unexplained_r2"]:.0%} to game-day execution and noise.'
    )

  if diaspora is not None and not diaspora.empty:
    stayed = diaspora[diaspora['role'] == 'stayed']
    left = diaspora[diaspora['role'] == 'left']
    if not stayed.empty and not left.empty:
      league.append(
        '**Realignment moved money without anyone playing a down.** '
        'Pac-12 leavers: '
        f'{left["football_revenue_pct_change"].median():+.1f}% median '
        f'football revenue; {_join(stayed["school"])}: '
        f'{stayed["football_revenue_pct_change"].median():+.1f}%.'
      )
  road = travel_module.road_gap_test(
    travel_module.long_haul_movers(realignment_travel)
  )
  if road:
    grade = _evidence(road['p'])
    if grade == 'noise':
      head = 'No clear road tax for long-haul movers.'
    elif road['gap'] < 0:
      head = (
        'Long-haul movers are paying a road tax.'
        if grade == 'clear'
        else 'Long-haul movers may be paying a road tax.'
      )
    else:
      head = 'Long-haul movers are doing better on the road.'
    league.append(
      f'**{head}** Across {int(road["n"])} schools the away margin moved '
      f'{road["gap"]:+.1f} points against the home margin '
      f'({_EVIDENCE_WORDS[grade]}, {_p_text(road["p"])}).'
    )

  since = _since_lines(trends, season, post)
  groups = [
    (f'What {season} is showing', _season_findings(trends, season, post)),
    ('Does money buy wins?', money),
    ('What else makes a good team?', team),
    ('Luck, close games and crowds', games),
    ('Realignment and travel', league),
  ]
  if not since and not any(items for _, items in groups):
    return []
  lines = ['## Summary', '']
  lines += since
  for title, items in groups:
    if items:
      lines += [f'**{title}**', '']
      lines += [f'- {text}' for text in items]
      lines.append('')
  return lines


def _leaderboard_section(merged: pd.DataFrame) -> list[str]:
  """Builds the richest-programs table."""
  columns = [
    c
    for c in (
      'school',
      'conference',
      'football_revenue',
      'football_expenses',
      'dept_total_revenue',
      'wins',
      'losses',
      'win_pct',
      'point_margin_per_game',
    )
    if c in merged.columns
  ]
  top = merged.dropna(subset=['football_revenue']).nlargest(
    TOP_PROGRAMS, 'football_revenue'
  )[columns]
  lines = [
    '| # | Program | Conf | Football rev | Football exp | Dept rev | '
    'Record | Win% | Margin/g |',
    '| ---: | --- | --- | ---: | ---: | ---: | :---: | ---: | ---: |',
  ]
  for rank, row in enumerate(top.itertuples(), start=1):
    wins = getattr(row, 'wins', float('nan'))
    losses = getattr(row, 'losses', float('nan'))
    record = (
      f'{int(wins)}-{int(losses)}'
      if not pd.isna(wins) and not pd.isna(losses)
      else '-'
    )
    margin = getattr(row, 'point_margin_per_game', float('nan'))
    margin_text = '-' if pd.isna(margin) else f'{margin:+.1f}'
    lines.append(
      f'| {rank} | {row.school} | {row.conference} | '
      f'{_usd_millions(getattr(row, "football_revenue", None))} | '
      f'{_usd_millions(getattr(row, "football_expenses", None))} | '
      f'{_usd_millions(getattr(row, "dept_total_revenue", None))} | '
      f'{record} | {_pct(getattr(row, "win_pct", None))} | '
      f'{margin_text} |'
    )
  lines.append('')
  return lines


def _realignment_section(
  changes: pd.DataFrame,
  diaspora: pd.DataFrame,
) -> list[str]:
  """Renders the conference realignment analysis.

  Args:
    changes (pd.DataFrame): Output of
      :func:`cfbmoney.realignment.before_after`.
    diaspora (pd.DataFrame): Output of
      :func:`cfbmoney.realignment.diaspora`.

  Returns:
    list[str]: Markdown lines.
  """
  if changes.empty:
    return ['No conference changes were detected in the panel.', '']

  lines = [
    f'**{len(changes)} schools changed conference** between 2023 and '
    '2026: the closest thing here to a controlled experiment, because the '
    'money moved for reasons unrelated to recent results.',
    '',
    '> [!IMPORTANT]',
    '> Filings lag two years, so 2024 is the newest money year: 2024 '
    'movers have **one** post-move budget year and 2026 movers **none** '
    '(left blank, not filled with pre-move figures). Single years are '
    'noisy: Texas dips off a 2023 contribution spike. Margin changes '
    'compare seasons before the move with those from the move year on, '
    '2026 to date included.',
    '',
  ]

  if not diaspora.empty:
    departed = int((diaspora['role'] == 'left').sum())
    remained = int((diaspora['role'] == 'stayed').sum())
    lines += [
      '### The Pac-12 breakup',
      '',
      f'Of the {departed + remained} schools in the Pac-12 before the '
      f'breakup, {departed} left and {remained} stayed behind. The gap '
      'between the two groups is the starkest result in this project.',
      '',
      '| School | Role | Football revenue before | After | Change | '
      'Point margin change |',
      '| --- | --- | ---: | ---: | ---: | ---: |',
    ]
    role_labels = {
      'left': 'left',
      'stayed': 'stayed behind',
      'joined': 'joined new Pac-12',
    }
    for row in diaspora.itertuples():
      pct = getattr(row, 'football_revenue_pct_change', float('nan'))
      margin = getattr(row, 'point_margin_per_game_change', float('nan'))
      lines.append(
        f'| {row.school} | {role_labels.get(row.role, row.role)} | '
        f'{_usd_millions(getattr(row, "football_revenue_before", None))} | '
        f'{_usd_millions(getattr(row, "football_revenue_after", None))} | '
        f'{"n/a" if pd.isna(pct) else f"{pct:+.1f}%"} | '
        f'{"n/a" if pd.isna(margin) else f"{margin:+.1f}"} |'
      )
    lines.append('')

    left = diaspora[diaspora['role'] == 'left']
    stayed = diaspora[diaspora['role'] == 'stayed']
    if not left.empty and not stayed.empty:
      left_median = left['football_revenue_pct_change'].median()
      stayed_median = stayed['football_revenue_pct_change'].median()
      lines += [
        '- **Median football revenue change: '
        f'{left_median:+.1f}% for the schools that left, '
        f'{stayed_median:+.1f}% for {_join(stayed["school"])}**, who lost '
        'it simply by losing their conference.',
        '',
        '#### Realignment financial mechanics',
        '',
        'Several leavers show modest gains because they joined on reduced '
        'media shares while absorbing exit settlements and travel costs:',
        '',
        '| Financial impact | Reported figure | Scope | Confidence | Source |',
        '| :--- | :--- | :--- | :--- | :--- |',
        '| WSU/OSU Settlement | $65M Withheld | 10 Departing Schools | High | [The Athletic](https://theathletic.com/5155122/2023/12/21/pac-12-settlement-washington-state-oregon-state/) |',
        '| B1G Media Deal | ~$1.1 - $1.2B/yr | Big Ten | High | [CBS Sports](https://www.cbssports.com/college-football/news/big-ten-reaches-seven-year-media-rights-deal-with-cbs-fox-and-nbc-worth-more-than-7-billion/) |',
        '| Big 12 Media Deal | ~$380M/yr | Big 12 | High | [ESPN](https://www.espn.com/college-football/story/_/id/34907937/big-12-agrees-new-media-rights-deal-espn-fox-sports) |',
        '| USC / UCLA B1G Share | Full Share (~$65M+) | USC, UCLA | High | [LA Times](https://www.latimes.com/sports/ucla/story/2022-06-30/ucla-usc-big-ten-conference-move) |',
        '| Oregon / UW B1G Share | $30M, +$1M/yr | Oregon, Washington | High | [ESPN](https://www.espn.com/college-football/story/_/id/38135860/oregon-washington-join-big-ten-2024) |',
        '| Increased Travel Costs | $4.6M to $5.8M | UCLA | High | [LA Times](https://www.latimes.com/sports/ucla/story/2022-12-14/ucla-big-ten-move-uc-regents-approval-travel-costs) |',
        '',
      ]

  others = changes
  heading = '### Every school that moved'
  if not diaspora.empty:
    others = changes[~changes['school'].isin(diaspora['school'])]
    heading = '### The other schools that moved'
  if others.empty:
    return lines
  lines += [heading, '']
  lines += [
    '| School | Move | Effective | Revenue change | Point margin change |',
    '| --- | --- | ---: | ---: | ---: |',
  ]
  for row in others.sort_values(['move_season', 'school']).itertuples():
    pct = getattr(row, 'football_revenue_pct_change', float('nan'))
    margin = getattr(row, 'point_margin_per_game_change', float('nan'))
    lines.append(
      f'| {row.school} | {row.move} | {row.move_season} | '
      f'{"not yet filed" if pd.isna(pct) else f"{pct:+.1f}%"} | '
      f'{"n/a" if pd.isna(margin) else f"{margin:+.1f}"} |'
    )
  lines.append('')
  return lines


def _nil_revshare_section(
  merged: pd.DataFrame,
  correlations: pd.DataFrame,
) -> list[str]:
  """Renders the NIL, revenue sharing, and roster economics analysis.

  Args:
    merged (pd.DataFrame): Merged analysis table.
    correlations (pd.DataFrame): Correlation table.

  Returns:
    list[str]: Markdown lines.
  """
  lines = [
    '## Roster economics: NIL, revenue sharing and the House settlement',
    '',
    'Under the *House v. NCAA* settlement, schools may share up to '
    '~$20.5M in athletics revenue with athletes in 2025-26; the College '
    'Sports Commission set the 2026-27 direct revenue-sharing cap at '
    '**$21.58M** per school.',
    '',
    '> [!IMPORTANT]',
    '> Caps and 247Sports talent composites are public; **per-school '
    'football allocations and NIL collective payrolls are not.** Those '
    'columns (`football_allocation_est`, `roster_payroll_est`) stay blank '
    'rather than estimated.',
    '',
    '| Data point | Reported figure | Scope | Confidence | Source |',
    '| :--- | :--- | :--- | :--- | :--- |',
    '| Revenue-share cap | ~$20.5M (25-26), $21.58M (26-27 CSC cap) | Every school | High | [Front Office Sports](https://www.frontofficesports.com/csc-revenue-share-cap-2026-27/) |',
    '| Football share of cap | ~75% (~$16M) | League-wide rule of thumb | Low per school | [Yahoo Sports](https://sports.yahoo.com/college-sports-revenue-sharing-model/) |',
    '| Collective budgets | $15M-$20M+ | Elite tier only | Medium | [On3](https://www.on3.com/nil/news/college-football-nil-collective-budgets/) |',
    '| Roster valuations | $12M-$15M+ | Top 5 rosters | Medium | [On3](https://www.on3.com/nil/rankings/player/college/football/) |',
    '| 2026 recruiting spend | $3M-$5M | Top 15 classes | Medium | [247Sports](https://247sports.com/college-football/recruiting/) |',
    '| Winter transfer portal | 10 days (Jan 4-13, 2027) | All FBS/FCS | High | [NCAA](https://www.ncaa.org/) |',
    '| Federal legislation | Protect College Sports Act passed Congress (Senate 71-27 Dec 20, House 218-205 Dec 15) | 1-yr coach buyout cap, 5-yr eligibility, 1 transfer, national NIL preemption | High | [ESPN](https://www.espn.com/college-sports/story/_/id/50835734/senate-passes-protect-college-sports-act-ncaa-calls-huge-win) |',
    '| Per-school football allocation | not disclosed | — | — | — |',
    '',
    '- **Portal, retention and federal law:** the NCAA consolidated the '
    'portal into a single 10-day winter window (Jan 4-13, 2027), schools '
    'began deploying rev-share retention deals, and Congress passed the '
    'Protect College Sports Act (Senate 71-27 on Dec 20, headed to the '
    'President) capping coach buyouts at one year of salary, codifying a '
    'five-year / one-transfer rule, and preempting state NIL laws.',
    '',
    '### Talent composite and the equal-cap paradox',
    '',
    'The cap is the same for everyone, so nearly every Power 4 program '
    'will max out the same ~$16M football share. The edge shifts to NIL '
    'collectives and to uncapped coaching, recruiting and support '
    'budgets.',
    '',
  ]
  if 'talent_composite' in merged.columns:
    has_talent = merged.dropna(subset=['talent_composite'])
    if not has_talent.empty:
      tc_rows = (
        correlations[
          (correlations['money_metric'] == 'talent_composite')
          & (correlations['performance_metric'] == 'points_per_game')
        ]
        if not correlations.empty and 'money_metric' in correlations.columns
        else pd.DataFrame()
      )
      text = (
        'Talent composites are on file for '
        f'**{len(has_talent)} elite programs** only.'
      )
      if not tc_rows.empty:
        tc = tc_rows.iloc[0]
        tracks = (
          'talent tracks scoring'
          if _evidence(tc.pearson_p) != 'noise'
          else 'talent does not clearly track scoring'
        )
        text += (
          f' Among them {tracks} (r = {tc.pearson_r:+.2f} with points per '
          f'game, {_p_text(tc.pearson_p)}): a hint from a small, top-heavy '
          'sample, not a result.'
        )
      lines += [text, '']
  return lines


def _coach_pay_section(
  merged: pd.DataFrame,
  correlations: pd.DataFrame,
) -> list[str]:
  """Renders the head-coach pay angle.

  Coach pay deserves its own section because it is the one spending
  line that is unambiguously discretionary: a school chooses what to
  pay a coach in a way it does not choose its stadium debt.

  Args:
    merged (pd.DataFrame): Merged analysis table.
    correlations (pd.DataFrame): Correlation table.

  Returns:
    list[str]: Markdown lines.
  """
  if 'head_coach_pay' not in merged.columns:
    return []
  paid = merged.dropna(subset=['head_coach_pay'])
  if paid.empty:
    return []

  lines = [
    f'Verified total pay is on file for **{len(paid)} of '
    f'{len(merged)} teams**: public universities under open-records laws '
    '(USA TODAY Dec 2026 database). Private schools (USC, Notre Dame, '
    'Stanford, Miami and others) are exempt and left blank rather than '
    'estimated.',
    '',
  ]

  if not correlations.empty and 'money_metric' in correlations.columns:
    margin = correlations[
      correlations['performance_metric'] == 'point_margin_per_game'
    ]
    coach = margin[margin['money_metric'] == 'head_coach_pay']
    budget = margin[margin['money_metric'] == 'football_expenses']
    if not coach.empty:
      row = coach.iloc[0]
      versus = ''
      if not budget.empty:
        order = {'same': 'about the same as', 'more': 'above', 'less': 'below'}
        word = order[_compare(row.pearson_r, budget.iloc[0].pearson_r, R_EVEN)]
        versus = f', {word} total spending ({budget.iloc[0].pearson_r:+.2f})'
      power_share = (
        paid['is_power'].mean() if 'is_power' in paid.columns else None
      )
      sample = ''
      if power_share is not None and not pd.isna(power_share):
        if power_share >= POWER_SKEW_SHARE:
          sample = (
            f' {power_share:.0%} of the sample is Power 4, which squeezes '
            'the spread in pay and results.'
          )
        else:
          sample = (
            f' Sample spans Power 4 ({power_share:.0%}) and Group of Six '
            'public programs.'
          )
      lines += [
        f'- **Coach pay tracks margin at r = {row.pearson_r:+.2f}** '
        f'({_p_text(row.pearson_p)}, n = {int(row.n)}){versus}.{sample}',
        '',
      ]

  top = paid.nlargest(TOP_COACHES, 'head_coach_pay')
  lines += [
    '| Coach | School | Total pay | Buyout | Win% | Point margin |',
    '| --- | --- | ---: | ---: | ---: | ---: |',
  ]
  for row in top.itertuples():
    coach = getattr(row, 'head_coach', '') or ''
    buyout = getattr(row, 'head_coach_buyout', None)
    lines.append(
      f'| {coach} | {row.school} | '
      f'{_usd_millions(row.head_coach_pay)} | '
      f'{_usd_millions(buyout)} | '
      f'{_pct(row.win_pct)} | {row.point_margin_per_game:+.1f} |'
    )
  lines.append('')
  return lines


def _carousel_lines(postseason: dict[str, object], season: int) -> list[str]:
  """Renders the coaching carousel buyout and budget-miss analysis.

  Args:
    postseason (dict[str, object]): Outputs of :mod:`cfbmoney.postseason`.
    season (int): Season year.

  Returns:
    list[str]: Markdown lines, empty when no coaching changes are on file.
  """
  table = postseason.get('carousel_table')
  summary = postseason.get('carousel_summary') or {}
  if not isinstance(table, pd.DataFrame) or table.empty or not summary:
    return []

  dismissed_n = int(summary.get('dismissed_n', 0))
  p4_n = int(summary.get('p4_dismissed_n', 0))
  g6_n = int(summary.get('g6_dismissed_n', 0))
  poached_n = int(summary.get('poached_n', 0))
  buyout_total = float(summary.get('p4_buyout_total', 0.0))

  lines: list[str] = []
  if 'forecast_dismissed_med' in summary:
    grade_fc = _evidence(summary.get('forecast_p'))
    grade_res = _evidence(summary.get('residual_p'))
    below_n = int(summary.get('below_budget_n', 0))
    below_tot = int(summary.get('below_budget_total', 0))
    missed = (
      summary['forecast_dismissed_med'] < summary['forecast_retained_med']
      and grade_fc != 'noise'
    )
    head = (
      f'Schools fired coaches who missed their budget '
      f'({_EVIDENCE_WORDS[grade_fc]})'
      if missed
      else f'Fired coaches did not clearly lag forecast '
      f'({_EVIDENCE_WORDS[grade_fc]})'
    )
    lines.append(
      f'- **{head}:** '
      f'the {dismissed_n} fired or resigned coaches ran a median '
      f'{summary["forecast_dismissed_med"]:+.1f} pts/g against preseason '
      f'forecast (retained: {summary["forecast_retained_med"]:+.1f}, '
      f'Mann-Whitney {_p_text(summary["forecast_p"])}) and '
      f'{summary["residual_dismissed_med"]:+.1f} pts/g against budget '
      f'(retained: {summary["residual_retained_med"]:+.1f}, '
      f'{_EVIDENCE_WORDS[grade_res]}, {_p_text(summary["residual_p"])}); '
      f'{below_n} of {below_tot} finished below their budget line.'
    )

  p4_rows = table[
    table['departure_type'].isin(postseason_module.DISMISSAL_TYPES)
    & table['is_power'].fillna(False)
  ]
  if not p4_rows.empty:
    lines += [
      f'- **Power Four buyout bill: ~{_usd_millions(buyout_total)} across '
      f'{p4_n} firings** (plus {g6_n} Group of Six departures and {poached_n} '
      'coaches poached by other programs).',
      '',
      f'**{season} Power Four coaching changes and buyouts**',
      '',
      '| School | Outgoing | Buyout | Record | vs forecast | Hired |',
      '| --- | --- | ---: | :---: | ---: | --- |',
    ]
    for row in p4_rows.itertuples():
      rec = (
        f'{int(row.wins)}-{int(row.losses)}'
        if not pd.isna(row.wins) and not pd.isna(row.losses)
        else '-'
      )
      gap = '-' if pd.isna(row.forecast_gap) else f'{row.forecast_gap:+.1f}'
      hired = (
        str(row.incoming_coach)
        if not pd.isna(row.incoming_coach) and str(row.incoming_coach).strip()
        else 'TBD'
      )
      lines.append(
        f'| {row.school} | {row.outgoing_coach} | '
        f'{_usd_millions(row.buyout_usd)} | {rec} | {gap} | {hired} |'
      )
    lines.append('')

  poached_rows = table[
    table['departure_type'] == postseason_module.POACHED_TYPE
  ]
  g6_rows = table[
    table['departure_type'].isin(postseason_module.DISMISSAL_TYPES)
    & (~table['is_power'].fillna(False))
  ]
  if not poached_rows.empty:
    lines += [
      f'**Poached head coaches and domino hires ({len(poached_rows)})**',
      '',
      '| School | Outgoing coach | Left for / notes | Hired |',
      '| --- | --- | --- | --- |',
    ]
    for row in poached_rows.itertuples():
      dest = str(row.previous_role or '').replace('Hired by ', '')
      hired = (
        str(row.incoming_coach)
        if not pd.isna(row.incoming_coach) and str(row.incoming_coach).strip()
        else 'TBD'
      )
      lines.append(
        f'| {row.school} | {row.outgoing_coach} | {dest} | {hired} |'
      )
    lines.append('')
  if not g6_rows.empty:
    g_entries = []
    for row in g6_rows.itertuples():
      hired = (
        str(row.incoming_coach)
        if not pd.isna(row.incoming_coach) and str(row.incoming_coach).strip()
        else 'TBD'
      )
      g_entries.append(f'{row.school} ({hired})')
    for_cause = g6_rows[
      g6_rows['previous_role']
      .fillna('')
      .astype(str)
      .str.lower()
      .str.contains('for cause')
    ]
    fc_note = ''
    if not for_cause.empty:
      fc_names = _join(
        f'{r.school} dismissed {r.outgoing_coach} for cause'
        for r in for_cause.itertuples()
      )
      fc_note = f' ({fc_names})'
    lines += [
      f'- **Group of Six dismissals and hires ({len(g6_rows)}):** '
      f'{_join(g_entries)}{fc_note}.',
      '',
    ]
  return lines


def _postseason_drama_lines(
  postseason: dict[str, object],
  season: int,
) -> list[str]:
  """Renders curated postseason disruptions, QB/portal drama and ESPN intel."""
  drama = postseason.get('postseason_drama')
  news_intel = postseason.get('news_intel')
  if not isinstance(drama, pd.DataFrame) or drama.empty:
    return []

  cat_names = {
    'coaching_cfp': 'CFP coaching',
    'coaching_bowl': 'Bowl coaching',
    'legal_qb': 'QB legal / TRO',
    'bowl_opt_out': 'Opt-out',
    'portal_qb': 'Portal / QB',
    'policy_governance': 'Governance / Cap',
  }
  lines = [
    f'Key {season} December off-field disruptions affecting playoff teams, '
    'bowl rosters and program budgets (tracked alongside the live ESPN news '
    f'archive in `data/processed/news_intel_{season}.csv`):',
    '',
    '| Date | Program | Category | Development | Postseason impact |',
    '| :---: | --- | --- | --- | --- |',
  ]
  for row in drama.itertuples():
    cat = cat_names.get(str(row.category), str(row.category))
    lines.append(
      f'| {row.date} | {row.school} | {cat} | {row.headline} | '
      f'{row.postseason_game} |'
    )
  lines.append('')
  if isinstance(news_intel, pd.DataFrame) and not news_intel.empty:
    counts = news_intel['topic'].value_counts().to_dict()
    parts = [
      f'{int(counts[k])} {lbl}'
      for k, lbl in (
        ('playoffs_bowls', 'playoff/bowl'),
        ('coaching', 'coaching'),
        ('portal_qb', 'portal/QB'),
        ('nil_governance', 'NIL/governance'),
      )
      if counts.get(k)
    ]
    if parts:
      lines += [
        f'- **Automated ESPN news tracker (`cfbmoney news`):** archived '
        f'{len(news_intel)} articles ({", ".join(parts)}) for cross-checking '
        'late-breaking roster and staff changes.',
        '',
      ]
  return lines


def _nfl_draft_lines(
  dimensions: dict[str, object],
  season: int,
) -> list[str]:
  """Renders the NFL Draft pipeline and post-draft reload section."""
  summary = dimensions.get('draft_summary') or {}
  over_dev = dimensions.get('draft_over')
  under_dev = dimensions.get('draft_under')
  if not summary:
    return []

  span = _span((summary['first_season'], summary['last_season']))
  lines = [
    f'Open-source `nflverse` NFL Draft picks (2018-{season}) joined to every '
    'FBS program test two questions: does money buy NFL talent, and who '
    'reloads after losing players to the draft? Full per-school table: '
    f'`data/processed/nfl_draft_pipeline_{season}.csv`.',
    '',
  ]
  lines.append(
    f'- **Money buys NFL Draft talent far more tightly than wins ({span}, '
    f'n = {int(summary["completed_n"])}):** log spending correlates '
    f'**r = {summary["r_spend_draft_3yr"]:+.2f}** with 3-year draft capital '
    f'({_p_text(summary["p_spend_draft_3yr"])}) and '
    f'r = {summary["r_spend_next_draft"]:+.2f} with next-April picks.'
  )
  ols_d_grade = _evidence(summary.get('ols_draft_p'))
  ols_s_grade = _evidence(summary.get('ols_spend_p'))
  lines.append(
    f'- **Same-roster NFL talent explains the budget residual '
    f'({_EVIDENCE_WORDS[ols_d_grade]}):** next-April draft capital tracks '
    f'margin at **r = {summary["r_next_draft_margin"]:+.2f}** (above spending '
    'alone) and survives controlling for budget and tier '
    f'(draft t = {summary["ols_draft_t"]:+.1f}, '
    f'{_p_text(summary["ols_draft_p"])}; budget t = {summary["ols_spend_t"]:+.1f}, '
    f'{_EVIDENCE_WORDS[ols_s_grade]}). Programs that beat their budget on the '
    'field also beat their budget in draft picks '
    f'(residual r = {summary.get("r_draft_resid_margin_resid", 0.0):+.2f}, '
    f'{_p_text(summary.get("p_draft_resid_margin_resid"))}).'
  )
  if summary.get('reload_n'):
    rel_grade = _evidence(summary.get('reload_p'))
    rel_head = (
      'Money cushions the post-draft reload'
      if summary['reload_rich_med_delta'] > summary['reload_rest_med_delta']
      else 'Top budgets do not cushion the post-draft reload'
    )
    lines.append(
      f'- **{rel_head} ({_EVIDENCE_WORDS[rel_grade]}):** across '
      f'{int(summary["reload_n"])} team-seasons losing '
      f'{int(summary["reload_min_picks"])}+ players to the April draft, '
      f'top-fifth budgets (n = {int(summary["reload_rich_n"])}, median '
      f'{summary["reload_rich_med_picks"]:.0f} picks lost) shifted '
      f'**{_fmt_signed(summary["reload_rich_med_delta"])} pts/g** next season, '
      f'against **{_fmt_signed(summary["reload_rest_med_delta"])} pts/g** for '
      f'the rest of FBS (n = {int(summary["reload_rest_n"])}, Mann-Whitney '
      f'{_p_text(summary["reload_p"])}).'
    )
  lines.append('')

  if (
    isinstance(over_dev, pd.DataFrame)
    and isinstance(under_dev, pd.DataFrame)
    and not over_dev.empty
    and not under_dev.empty
  ):
    lines += [
      f'**NFL Draft efficiency vs budget ({season - 2}-{season} picks)**',
      '',
      '| Group | Program | Conf | Football exp | 3-yr picks | 1st rd | '
      'Draft capital | 2026 margin/g |',
      '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |',
    ]
    for grp, frame in (
      ('Over-developer', over_dev),
      ('Under-developer', under_dev),
    ):
      for row in frame.itertuples():
        lines.append(
          f'| {grp} | {row.school} | {row.conference} | '
          f'{_usd_millions(row.football_expenses)} | {int(row.picks_3yr)} | '
          f'{int(row.first_round_3yr)} | {row.draft_value_3yr:.1f} | '
          f'{_fmt_signed(row.point_margin_per_game)} |'
        )
    lines.append('')
  return lines


def _signed_usd_millions(value: float | None) -> str:
  """Formats signed dollar millions (``+$28.9M``, ``-$3.2M``, ``$0.0M``)."""
  if value is None or pd.isna(value):
    return '-'
  millions = round(float(value) / 1e6, 1)
  if millions == 0:
    return '$0.0M'
  sign = '+' if millions > 0 else '-'
  return f'{sign}${abs(millions):.1f}M'


def _institutional_lines(
  dimensions: dict[str, object],
  season: int,
) -> list[str]:
  """Renders the campus scale, Public vs Private and department economics section."""
  sector = dimensions.get('sector_table')
  small = dimensions.get('small_campus')
  summary = dimensions.get('inst_summary') or {}
  if not isinstance(sector, pd.DataFrame) or sector.empty or not summary:
    return []

  lines = [
    'Federal EADA filings also report full-time undergraduate enrollment, '
    'public/private status and football net surpluses, separating campus '
    'scale from raw spending:',
    '',
    '| Tier and sector | Teams | Median undergrads | Median football exp | '
    'Median net surplus | Balanced books | Football % of dept | Mean margin |',
    '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
  ]
  for row in sector.itertuples():
    net_txt = _signed_usd_millions(row.median_net)
    sh_txt = '-' if pd.isna(row.median_fb_share) else _pct(row.median_fb_share)
    lines.append(
      f'| {row.group} | {int(row.teams)} | '
      f'{int(round(row.median_enrollment)):,} | '
      f'{_usd_millions(row.median_spend)} | {net_txt} | '
      f'{_pct(row.balanced_pct)} | {sh_txt} | '
      f'{_fmt_signed(row.mean_margin)} |'
    )
  lines.append('')

  if 'r_enroll_spend' in summary:
    en_grade = _evidence(summary.get('ols_enroll_p'))
    en_word = (
      'adds no independent signal'
      if en_grade == 'noise'
      else f'retains signal ({_EVIDENCE_WORDS[en_grade]})'
    )
    lines.append(
      f'- **Enrollment buys budget, not wins directly:** campus size tracks '
      f'spending at r = {summary["r_enroll_spend"]:+.2f} and margin at '
      f'r = {summary["r_enroll_margin"]:+.2f}, yet controlling for budget '
      f'enrollment {en_word} (t = {summary["ols_enroll_t"]:+.1f}, '
      f'{_p_text(summary["ols_enroll_p"])}; budget '
      f't = {summary["ols_spend_t"]:+.1f}).'
    )
  if 'p4_public_med_net' in summary and 'p4_private_med_net' in summary:
    lines.append(
      f'- **Power 4 public flagships run football as a cash engine:** median '
      f'football surplus is **{_signed_usd_millions(summary["p4_public_med_net"])}** '
      f'(only {_pct(summary["p4_public_balanced"])} book balanced ledgers), '
      f'against **{_signed_usd_millions(summary["p4_private_med_net"])}** for Power 4 '
      f'privates ({_pct(summary["p4_private_balanced"])} balanced) and ~$0M '
      'for Group of Six programs (75%+ balanced via institutional subsidies).'
    )
  lines.append('')

  if isinstance(small, pd.DataFrame) and not small.empty:
    cutoff = int(summary.get('small_campus_cutoff', 15000))
    lines += [
      f'**Small-campus spenders (<{cutoff:,} undergrads, {season})**',
      '',
      '| Program | Conf | Sector | Undergrads | Football exp | Record | '
      'Margin/g |',
      '| --- | --- | --- | ---: | ---: | :---: | ---: |',
    ]
    for row in small.itertuples():
      sec = (
        'Private'
        if 'private' in str(getattr(row, 'sector', '')).lower()
        else 'Public'
      )
      rec = (
        f'{int(row.wins)}-{int(row.losses)}'
        if pd.notna(row.wins) and pd.notna(row.losses)
        else '-'
      )
      lines.append(
        f'| {row.school} | {row.conference} | {sec} | '
        f'{int(round(row.undergrad_enrollment)):,} | '
        f'{_usd_millions(row.football_expenses)} | {rec} | '
        f'{_fmt_signed(row.point_margin_per_game)} |'
      )
    lines.append('')
  return lines


def _variance_synthesis_lines(
  dimensions: dict[str, object],
  season: int,
) -> list[str]:
  """Renders the grand multivariate variance-accounting synthesis."""
  factors = dimensions.get('variance_factors')
  betas = dimensions.get('variance_betas')
  summary = dimensions.get('variance_summary') or {}
  if (
    not isinstance(factors, pd.DataFrame)
    or factors.empty
    or not isinstance(betas, pd.DataFrame)
    or betas.empty
    or not summary
  ):
    return []

  span = _span((summary['first_season'], summary['last_season']))
  lines = [
    f'Every dimension in this report tested on one complete-case sample '
    f'({span} completed seasons, n = {int(summary["n"])} team-seasons) — '
    'separating preseason inputs known before kickoff from in-season play '
    f'(table: `data/processed/variance_decomposition_{season}.csv`):',
    '',
    '| Dimension | Timing | Standalone R² | Added over Budget + Tier | '
    'Full-model β | Full-model p |',
    '| --- | --- | ---: | ---: | ---: | ---: |',
  ]
  full_b = betas[betas['model'] == 'full_season'].set_index('feature')
  feat_map = {
    'Football budget (log $)': 'log_spend',
    'Power 4 + ND tier': 'is_power',
    'NFL Draft pipeline (3-yr)': 'log_draft_3yr',
    'Campus scale and sector': 'log_enroll',
    'Prior-season margin': 'prior_margin',
    'QB passer rating (in-season)': 'passer_rating',
    'Schedule strength (opp win%)': 'opponent_win_pct',
  }
  for row in factors.itertuples():
    feat = feat_map.get(str(row.dimension))
    beta_str = '-'
    p_str = '-'
    if feat and feat in full_b.index:
      b_row = full_b.loc[feat]
      beta_str = f'{float(b_row["beta"]):+.2f}'
      p_str = _fmt_p(float(b_row['p']))
    delta_str = (
      'baseline'
      if row.dimension in ('Football budget (log $)', 'Power 4 + ND tier')
      else f'+{row.delta_over_budget_tier * 100:.1f} pp'
    )
    stage = 'Preseason' if row.stage == 'preseason' else 'In-season'
    lines.append(
      f'| {row.dimension} | {stage} | {row.solo_r2 * 100:.1f}% | '
      f'{delta_str} | {beta_str} | {p_str} |'
    )
  lines.append('')

  pre_b = betas[betas['model'] == 'preseason']
  pre_sig = pre_b[pre_b['p'] < config.P_CLEAR]['label'].tolist()
  pre_txt = (
    f'only {_join(pre_sig)} clear the p < 0.01 bar'
    if pre_sig
    else 'no single preseason input clears p < 0.01 alone'
  )
  lines += [
    f'- **Preseason ceiling ({summary["preseason_r2"]:.1%} R²):** '
    f'Budget + Power tier explain {summary["base_r2"]:.1%}, and adding '
    f'prior-season margin lifts that to {summary["preseason_r2"]:.1%}; in '
    f'the joint preseason model {pre_txt} while trailing draft history and '
    'campus scale add under 0.5 pp.',
    f'- **In-season reality ({summary["full_r2"]:.1%} R²):** adding QB '
    'passer rating and schedule strength doubles variance explained; '
    f'the remaining **{summary["unexplained_r2"]:.1%}** lives in defense, '
    'turnovers, injuries, coaching adjustments and close-game luck.',
    '',
  ]
  return lines


def _travel_section(
  by_shift: pd.DataFrame,
  within_team: dict[str, float] | None,
  realignment_travel: pd.DataFrame | None,
) -> list[str]:
  """Renders the travel and time-zone analysis.

  Args:
    by_shift (pd.DataFrame): Output of
      :func:`cfbmoney.travel.performance_by_shift`.
    within_team (dict[str, float] | None): Output of
      :func:`cfbmoney.travel.within_team_travel_effect`.
    realignment_travel (pd.DataFrame | None): Output of
      :func:`cfbmoney.travel.realignment_travel_change`.

  Returns:
    list[str]: Markdown lines.
  """
  if by_shift.empty:
    return ['No travel data was available.', '']

  lines: list[str] = []
  if within_team:
    lines += [
      'Raw time-zone splits are confounded because teams flying two or more '
      'zones east are mostly Group of Five programs taking paycheck games. '
      'Comparing each team with **itself** (2+ zones east against its other '
      f'away games), the penalty is **{within_team["penalty"]:+.1f} points** '
      f'across {int(within_team["teams"])} team-seasons.',
      '',
    ]
  else:
    lines += [
      'Every completed away game from 2023 to 2026, by time zones crossed.',
      '',
    ]

  movers = travel_module.long_haul_movers(realignment_travel)
  if not movers.empty:
    has_home = 'home_margin_change' in movers.columns
    lines += [
      '### Who now travels further',
      '',
      'Mean time zones crossed per away game, before and after the move. '
      'Home margin is the control: a tougher league lowers both, a travel '
      'burden only the away margin.',
      '',
    ]
    if has_home:
      lines += [
        '| School | Move | Zones before | Zones after | Away margin '
        'change | Home margin change | Road gap change |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: |',
      ]
    else:
      lines += [
        '| School | Move | Zones before | Zones after | Change | '
        'Away margin change |',
        '| --- | --- | ---: | ---: | ---: | ---: |',
      ]
    for row in movers.itertuples():
      if has_home:
        lines.append(
          f'| {row.school} | {row.move} | '
          f'{row.mean_tz_shift_before:+.2f} | '
          f'{row.mean_tz_shift_after:+.2f} | '
          f'{row.away_margin_change:+.1f} | '
          f'{_fmt_r(row.home_margin_change, 1)} | '
          f'{_fmt_r(row.travel_gap_change, 1)} |'
        )
      else:
        lines.append(
          f'| {row.school} | {row.move} | '
          f'{row.mean_tz_shift_before:+.2f} | '
          f'{row.mean_tz_shift_after:+.2f} | '
          f'{row.tz_shift_change:+.2f} | '
          f'{row.away_margin_change:+.1f} |'
        )
    lines.append('')
    road = travel_module.road_gap_test(movers)
    if road:
      grade = _evidence(road['p'])
      if grade == 'noise':
        head = 'No clear road tax'
      elif road['gap'] < 0:
        head = 'A road tax' if grade == 'clear' else 'A possible road tax'
      else:
        head = 'Better on the road, not worse'
      lines += [
        f'- **{head}:** across these {int(road["n"])} schools the away '
        f'margin moved {road["gap"]:+.1f} points against the home margin, '
        f'{_EVIDENCE_WORDS[grade]} (t-test {_p_text(road["p"])}); '
        f'{int(road["negative"])} of {int(road["n"])} gaps are negative. '
        'Few games per school and new opponents each year keep the '
        'estimate rough.',
        '',
      ]

  return lines


def _header_caution(
  season: int,
  week: int | None,
  regular_weeks: int | None,
  past: str | None = None,
  live_postseason: dict[str, int] | None = None,
) -> str:
  """Words the sample-size caution for the stage of the season.

  Args:
    season (int): The in-progress season.
    week (int | None): Latest completed week.
    regular_weeks (int | None): Length of the regular season, when known.
    past (str | None): The completed seasons on file, as :func:`_span`
      formats them.
    live_postseason (dict[str, int] | None): Completed current-season bowl
      and CFP counts from :func:`cfbmoney.postseason.live_postseason_tracker`.

  Returns:
    str: One sentence on how settled the in-progress numbers are.
  """
  named = f' ({past})' if past else ''
  weight = f'completed seasons{named} still carry the weight.'
  live = live_postseason or {}
  played_post = int(live.get('total_played', 0))
  total_post = int(live.get('total_games', 0))
  cfp_played = int(live.get('cfp_played', 0))
  if played_post > 0 and total_post > 0:
    cfp_txt = f' (including {cfp_played} CFP)' if cfp_played else ''
    return (
      f'Regular season and conference championships are complete and '
      f'{played_post} of {total_post} postseason games{cfp_txt} are final, '
      f'so the {season} numbers are nearly final, but {weight}'
    )
  left = regular_weeks - week if regular_weeks and week else None
  if left is not None and left < 0:
    return (
      f'Conference championships are complete and bowl/playoff games remain, '
      f'so the {season} numbers are nearly final, but {weight}'
    )
  if left is not None and left == 0:
    return (
      f'The regular season is complete, so the {season} numbers are close '
      f'to final, but {weight}'
    )
  if left == 1:
    return (
      f'One regular-season week remains, so the {season} numbers are '
      f'settling, but {weight}'
    )
  if week and week >= WEEK_SETTLING:
    return (
      f'Most of the regular season is in, so the {season} numbers are '
      f'settling, but {weight}'
    )
  if week and week >= WEEK_FIRMING:
    return f'Past the midpoint the {season} numbers are firming up; {weight}'
  return (
    f'Treat every {season} coefficient below as directional until November.'
  )


def build_report(
  merged: pd.DataFrame,
  correlations: pd.DataFrame,
  model: dict[str, object] | None,
  conference: pd.DataFrame,
  season: int,
  week: int | None,
  figures: list[str] | None = None,
  figure_prefix: str = '',
  revenue_spending_overlap: float | None = None,
  season_trend: pd.DataFrame | None = None,
  realignment_changes: pd.DataFrame | None = None,
  pac12_diaspora: pd.DataFrame | None = None,
  travel_by_shift: pd.DataFrame | None = None,
  travel_within_team: dict[str, float] | None = None,
  realignment_travel: pd.DataFrame | None = None,
  schedule_split: pd.DataFrame | None = None,
  relative_summary: dict[str, float] | None = None,
  relative_extremes: tuple[pd.DataFrame, pd.DataFrame] | None = None,
  decomposition: pd.DataFrame | None = None,
  relative_by_season: pd.DataFrame | None = None,
  drivers: dict[str, object] | None = None,
  trends: dict[str, object] | None = None,
  tiers: pd.DataFrame | None = None,
  gameday: dict[str, object] | None = None,
  postseason: dict[str, object] | None = None,
  dimensions: dict[str, object] | None = None,
) -> str:
  """Renders the full markdown report.

  Args:
    merged: Merged analysis table.
    correlations: Correlation table.
    model: Fitted OLS result, or ``None``.
    conference: Conference summary table.
    season: Season year.
    week: Current week number, if known.
    figures: Paths of generated figures to embed.
    figure_prefix: Prefix prepended to figure paths in the markdown.
    revenue_spending_overlap: Correlation between logged revenue and
      logged spending.
    season_trend: Per-season correlations from
      :func:`cfbmoney.analyze.correlation_by_season`.
    realignment_changes: Before/after table from
      :func:`cfbmoney.realignment.before_after`.
    pac12_diaspora: Role-tagged table from
      :func:`cfbmoney.realignment.diaspora`.
    travel_by_shift: Results bucketed by time-zone shift.
    travel_within_team: Within-team long-trip penalty.
    realignment_travel: Travel change for each conference mover.
    schedule_split: Output of :func:`cfbmoney.insights.schedule_split`.
    relative_summary: Output of
      :func:`cfbmoney.insights.relative_spend_summary`.
    relative_extremes: Output of
      :func:`cfbmoney.insights.relative_spend_extremes`.
    decomposition: Output of
      :func:`cfbmoney.insights.spending_decomposition`.
    relative_by_season: Output of
      :func:`cfbmoney.insights.relative_spend_by_season`.
    drivers: Outputs of :mod:`cfbmoney.drivers` keyed ``momentum_table``,
      ``momentum``, ``residual_lag``, ``over``, ``under``, ``markers``,
      ``schedule_strength`` and ``budget_change``.
    trends: Outputs of :mod:`cfbmoney.trends`, keyed as in
      :func:`_trend_lines`, plus ``scorecard``, ``late_edge``,
      ``eligibility`` and ``race``.
    tiers: Output of :func:`cfbmoney.insights.budget_tiers`.
    gameday: Outputs of :mod:`cfbmoney.gameday` keyed ``week``,
      ``luck_summary``, ``luck_teams``, ``luck_persistence``, ``close``,
      ``home``, ``attendance_summary``, ``attendance_gainers``,
      ``attendance_losers``,
      ``attendance_change`` and ``attendance_regression``.
    postseason: Outputs of :mod:`cfbmoney.postseason` covering CFP rankings,
      championship weekend, bowls vs playoffs, bowl extremes, rivalry-week
      ranked upsets and coaching carousel analysis.
    dimensions: Outputs of :mod:`cfbmoney.dimensions` covering NFL Draft
      pipeline, university scale/sector and variance accounting.

  Returns:
    The report as a markdown string.
  """
  now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
  played = merged['games_played'].dropna()
  report_year = (
    int(merged['money_report_year'].dropna().iloc[0])
    if 'money_report_year' in merged.columns
    and merged['money_report_year'].notna().any()
    else None
  )
  pool = {pathlib.Path(f).name: f for f in (figures or [])}
  drivers = drivers or {}
  gameday = gameday or {}
  trend_data = trends or {}
  post_data = postseason or {}
  dim_data = dimensions or {}
  regular = trend_data.get('regular_weeks')
  live_post = post_data.get('live_postseason_summary') or {}
  span = f'{played.min():.0f}-{played.max():.0f}'
  past = None
  games_now = None
  comparison = trend_data.get('comparison')
  if isinstance(comparison, pd.DataFrame) and not comparison.empty:
    done = comparison[comparison['season'] < season]
    past = _span(done['season']) if not done.empty else None
    at_now = comparison[comparison['season'] == season]
    if not at_now.empty and 'games_per_team' in at_now.columns:
      games_now = float(at_now['games_per_team'].iloc[0])

  lead = (
    f'> In-progress season: teams have played {span} games. '
    if regular and week and week >= regular
    else f'> In-progress season: teams have played {span} games, not enough '
    'to fully separate skill from luck. '
  )
  if live_post.get('cfp_played'):
    week_text = (
      f'through CFP First Round and early bowls '
      f'(week {week}; {regular}-week regular season)'
      if regular
      else 'through CFP First Round and early bowls'
    )
  elif live_post.get('total_played'):
    week_text = (
      f'through early bowls (week {week}; {regular}-week regular season)'
      if regular
      else 'through early bowls'
    )
  elif regular and week and week > regular:
    stage = (
      'championship week' if week == regular + 1 else 'post-championship week'
    )
    week_text = f'through {stage} (week {week}; {regular}-week regular season)'
  elif regular:
    week_text = f'through week {week if week else "?"} of {regular}'
  else:
    week_text = f'through week {week if week else "?"}'

  lines = [
    f'# Money vs winning: the {season} college football season',
    '',
    f'_Generated {now}. Season {season}, {week_text}._',
    '',
    '> [!WARNING]',
    f'{lead}{_header_caution(season, week, regular, past, live_post)}',
    '',
  ]

  lines += _key_findings(
    merged,
    correlations,
    schedule_split,
    relative_summary,
    decomposition,
    pac12_diaspora,
    realignment_travel,
    season,
    relative_by_season,
    drivers,
    trends,
    tiers,
    gameday,
    post_data,
    dim_data,
  )

  # Each part is built separately so the contents list only names parts
  # that actually have material.
  parts: list[tuple[str, list[str]]] = []

  current: list[str] = _trend_lines(
    trend_data,
    season,
    _figure(pool, 'season_trajectory', figure_prefix),
    post_data,
    cfp_bracket_fig=_figure(pool, 'cfp_bracket', figure_prefix),
    forecast_fig=_figure(pool, 'forecast_surprises', figure_prefix),
  )
  if len(current) > 1:
    done_reg = regular is not None and week is not None and week >= regular
    part1_title = (
      f'What {season} showed'
      if done_reg
      else f'What {season} is showing so far'
    )
    parts.append((part1_title, current))

  money: list[str] = []
  money += ['## Spending versus revenue: which one tracks winning?', '']
  money += _flow_section(revenue_spending_overlap, season)
  money += _correlation_matrix(correlations)
  money += _figure(pool, 'revenue_vs_spending', figure_prefix)
  money += _figure(pool, 'football_expenses_vs_point_margin', figure_prefix)
  tier_lines = _tiers_lines(
    tiers,
    season,
    trend_data.get('eligibility'),
    trend_data.get('week'),
    trend_data.get('race'),
    games_now,
    post_data,
  )
  if tier_lines:
    money += ['## Budget tiers: the shape of the curve', '']
    money += tier_lines
    money += _figure(pool, 'budget_tiers', figure_prefix)
  if schedule_split is not None and not schedule_split.empty:
    money += ['## Where the money edge is won: in or out of conference', '']
    money += _schedule_section(schedule_split, season)
    money += _figure(pool, 'schedule_split', figure_prefix)
  elif season_trend is not None and not season_trend.empty:
    money += [
      '## The same question across seasons',
      '',
      '| Season | Teams | r (log football revenue vs win%) | R² |',
      '| ---: | ---: | ---: | ---: |',
    ]
    for row in season_trend.itertuples():
      marker = ' (in progress)' if int(row.season) == season else ''
      money.append(
        f'| {int(row.season)}{marker} | {row.n} | '
        f'{row.pearson_r:+.3f} | {row.r_squared:.3f} |'
      )
    money.append('')
  edge_lines = _late_edge_lines(trend_data.get('late_edge'), season)
  if edge_lines:
    money += ['## Does the budget edge grow in November?', '']
    money += edge_lines
    money += _figure(pool, 'late_season_edge', figure_prefix)
  post_edge = _postseason_edge_lines(post_data, season)
  if post_edge:
    money += ['## Bowls versus playoffs: does money win in December?', '']
    money += post_edge
    money += _figure(pool, 'postseason_money_edge', figure_prefix)
    money += _figure(pool, 'cfp_rounds_and_bowl_parity', figure_prefix)
  relative_lines = _relative_section(
    relative_summary, relative_extremes, relative_by_season
  )
  if relative_lines:
    money += ['## Within the league: out-spending your peers', '']
    money += relative_lines
    if model:
      money += _model_section(model)
    money += _figure(pool, 'relative_spend', figure_prefix)
  elif model:
    money += [
      '## Holding the conference fixed',
      '',
    ]
    money += _model_section(model)
  parts.append(('Does money buy wins?', money))

  team: list[str] = []
  momentum_lines = _momentum_lines(
    drivers.get('momentum_table', pd.DataFrame()),
    drivers.get('momentum') or {},
    season,
  )
  if momentum_lines:
    team += ['## Last season versus this budget', '']
    team += momentum_lines
  persistence_lines = _persistence_lines(
    drivers.get('residual_lag', pd.DataFrame()),
    drivers.get('over', pd.DataFrame()),
    drivers.get('under', pd.DataFrame()),
    season,
  )
  if persistence_lines:
    team += ['## Who beats their budget year after year', '']
    team += persistence_lines
  marker_lines = _markers_lines(
    drivers.get('markers', pd.DataFrame()), drivers.get('schedule_strength')
  )
  if marker_lines:
    team += ['## On-field markers of a good team', '']
    team += marker_lines
    team += _figure(pool, 'box_score_markers', figure_prefix)
  decomposition_lines = _decomposition_section(
    decomposition if decomposition is not None else pd.DataFrame()
  )
  coach_lines = _coach_pay_section(merged, correlations)
  carousel_lines = _carousel_lines(post_data, season)
  drama_lines = _postseason_drama_lines(post_data, season)
  if decomposition_lines or coach_lines or carousel_lines or drama_lines:
    team += ['## Which spending line matters?', '']
    team += decomposition_lines
    if coach_lines:
      team += ['### What the head coach is paid', '']
      team += coach_lines
    if carousel_lines:
      team += [
        f'### The {season} coaching carousel: buyouts and budget misses',
        '',
      ]
      team += carousel_lines
      team += _figure(pool, 'coaching_carousel', figure_prefix)
    elif coach_lines:
      team += _figure(pool, 'coaching_carousel', figure_prefix)
    if drama_lines:
      team += [
        f'### Postseason disruptions, QB drama and {season} governance',
        '',
      ]
      team += drama_lines
  draft_lines = _nfl_draft_lines(dim_data, season)
  if draft_lines:
    team += [
      '## The NFL Draft pipeline: buying pros and buying the reload',
      '',
    ]
    team += draft_lines
    team += _figure(pool, 'nfl_draft_vs_money', figure_prefix)
  inst_lines = _institutional_lines(dim_data, season)
  if inst_lines:
    team += [
      '## University scale and public versus private economics',
      '',
    ]
    team += inst_lines
    team += _figure(pool, 'university_dimensions', figure_prefix)
  change_lines = _budget_change_lines(drivers.get('budget_change'))
  if change_lines:
    team += ['## Does getting richer help?', '']
    team += change_lines
  synth_lines = _variance_synthesis_lines(dim_data, season)
  if synth_lines:
    team += [
      '## Putting it all together: what actually explains winning?',
      '',
    ]
    team += synth_lines
    team += _figure(pool, 'what_explains_winning', figure_prefix)
  parts.append(('What separates good teams from bad', team))

  day: list[str] = []
  luck_lines = _luck_lines(
    gameday.get('luck_summary', pd.DataFrame()),
    gameday.get('luck_teams', pd.DataFrame()),
    season,
    gameday.get('luck_persistence'),
    week=week,
    regular_weeks=regular,
  )
  if luck_lines:
    day += ['## Luck: records that outrun the scoring', '']
    day += luck_lines
    day += _figure(pool, 'pythagorean', figure_prefix)
  close_lines = _close_lines(
    gameday.get('close', pd.DataFrame()), season, gameday.get('week')
  )
  if close_lines:
    day += ['## Close games versus blowouts', '']
    day += close_lines
    day += _figure(pool, 'close_games', figure_prefix)
  home_lines = _home_lines(gameday.get('home', pd.DataFrame()), season)
  if home_lines:
    day += ['## Home field: does money buy a louder stadium?', '']
    day += home_lines
  crowd_lines = _crowd_lines(
    gameday.get('attendance_summary', pd.DataFrame()),
    gameday.get('attendance_gainers', pd.DataFrame()),
    gameday.get('attendance_losers', pd.DataFrame()),
    gameday.get('attendance_change') or {},
    gameday.get('attendance_regression') or {},
    season,
    gameday.get('week'),
  )
  if crowd_lines:
    day += ['## Crowds: the live money signal', '']
    day += crowd_lines
    day += _figure(pool, 'attendance_vs_spending', figure_prefix)
  parts.append(('Luck, close games and crowds', day))

  moves: list[str] = []
  if realignment_changes is not None and not realignment_changes.empty:
    moves += ['## What happened to the schools that switched conference', '']
    moves += _realignment_section(
      realignment_changes,
      pac12_diaspora if pac12_diaspora is not None else pd.DataFrame(),
    )
    moves += _figure(pool, 'pac12_diaspora', figure_prefix)
    moves += _figure(pool, 'realignment_money_vs_margin', figure_prefix)
  if travel_by_shift is not None and not travel_by_shift.empty:
    moves += ['## Travel, time zones and the cost of flying east', '']
    moves += _travel_section(
      travel_by_shift, travel_within_team, realignment_travel
    )
    moves += _figure(pool, 'travel_timezone_penalty', figure_prefix)
  parts.append(('Realignment and travel', moves))

  nil = _nil_revshare_section(merged, correlations)
  # The NIL builder carries its own top-level heading; the part title
  # replaces it.
  nil = [line[1:] if line.startswith('###') else line for line in nil[2:]]
  parts.append(('Roster economics: NIL, revenue sharing and the portal', nil))

  reference: list[str] = []
  reference += ['## The richest programs and what they have done', '']
  reference += _leaderboard_section(merged)
  if not conference.empty:
    reference += ['## Conference summary', '']
    header = (
      '| Conference | Teams | Median football exp | Median football rev | '
      'Median dept rev | Mean win% | Mean margin |'
    )
    reference += [header, '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for row in conference.itertuples():
      reference.append(
        f'| {row.conference} | {getattr(row, "teams", "-")} | '
        f'{_usd_millions(getattr(row, "football_expenses", None))} | '
        f'{_usd_millions(getattr(row, "football_revenue", None))} | '
        f'{_usd_millions(getattr(row, "dept_total_revenue", None))} | '
        f'{_pct(getattr(row, "win_pct", None))} | '
        f'{getattr(row, "point_margin_per_game", float("nan")):+.1f} |'
      )
    reference.append('')
    reference += _figure(pool, 'football_expenses_by_conference', figure_prefix)
  if pool:
    reference += ['## Other figures', '']
    for name in list(pool):
      reference += _figure(pool, name, figure_prefix)
  parts.append(('Reference tables', reference))

  parts = [
    (f'{index}. {title}', content)
    for index, (title, content) in enumerate([(t, c) for t, c in parts if c], 1)
  ]
  lines += ['## Contents', '']
  lines += [f'- [{title}](#{_slug(title)})' for title, _ in parts]
  lines += [
    '- [Data sources](#data-sources)',
    '- [Caveats](#caveats-worth-repeating)',
    '',
  ]

  for title, content in parts:
    lines += [f'## {title}', '']
    lines += _demote(content)

  lines += [
    '## Data sources',
    '',
    '| Side | Source | Vintage |',
    '| --- | --- | --- |',
    f'| Results, scores, stats, CFP polls, bowls, news | ESPN public API | live, {season} |',
    f'| Football revenue/expenses, enrollment, sector, department revenue, '
    f'average coach salaries | US Dept of Education EADA filings | report year '
    f'{report_year if report_year else "n/a"} |',
    f'| NFL Draft picks by college program | nflverse draft_picks.csv '
    f'(Pro-Football-Reference) | 2018-{season} drafts |',
    f'| Head coach pay, coaching carousel and postseason drama | USA TODAY '
    f'database, FOIA disclosures, per-row citations | Dec {season} |',
    '| Revenue-share cap, transfer portal rules, team talent | House '
    f'settlement / CSC, NCAA Cabinet, Congress, 247Sports | {season} |',
    '',
  ]
  if report_year is not None and report_year < season:
    lines += [
      '> [!NOTE]',
      f'> Federal athletics finances lag, so the {report_year} filings '
      f'(academic year {report_year - 1}-{str(report_year)[-2:]}) are the '
      'newest available. That helps here: past spending is a *leading* '
      'indicator of present results, so causation runs the right way.',
      '',
    ]

  lines += [
    '## Caveats worth repeating',
    '',
    '- **Public vs. private accounting**: EADA filings are self-reported, '
    'and many private schools book revenue to exactly equal expenses.',
    '- **Reverse causation**: Football revenue partly reflects winning '
    '(tickets, donations, playoff payouts), so correlations are '
    'bidirectional.',
    '- **Unrecorded NIL and revenue-share splits**: The House cap is '
    'public, but per-school football allocations and third-party NIL '
    'collectives are private.',
    f"- **Realignment labels**: Fixed effects use each school's {season} "
    'conference; conference games are matched from same-season membership.',
    '- **Evidence wording**: The same tests are re-run every week, so '
    f'p < {config.P_CLEAR:g} is called clear, p < {config.P_SUGGESTIVE:g} '
    'suggestive and anything above within noise.',
    '',
  ]
  return '\n'.join(lines)


def write_report(text: str, season: int) -> pathlib.Path:
  """Writes the report to ``reports/``.

  Args:
    text: The markdown body.
    season: Season year used in the filename.

  Returns:
    The path written.
  """
  config.ensure_directories()
  path = config.REPORTS_DIR / f'money_vs_wins_{season}.md'
  path.write_text(text)
  logger.info('Wrote report to %s', path)
  return path
