"""Downloads and aggregates NFL Draft picks by college program.

Uses the open-source ``nflverse`` draft picks release (Pro-Football-Reference
draft history, updated after every April NFL Draft with no API key required)
to measure each FBS program's NFL talent production and draft capital.

Each pick is assigned a smooth exponential draft-capital score so Round 1
selections carry appropriately more weight than late-round flyers:

    ``pick_value = 100 * exp(-0.025 * (pick - 1))``

Pick #1 scores ``100.0``, Pick #32 scores ``46.1``, Pick #100 scores ``8.4``,
and Pick #250 scores ``0.2``.
"""

from __future__ import annotations

import argparse
import io
import logging
import math
import pathlib
import re
from collections.abc import Iterable

import numpy as np
import pandas as pd
import requests

from .. import config
from .. import names

logger = logging.getLogger(__name__)

DRAFT_PICKS_URL = (
  'https://github.com/nflverse/nflverse-data/releases/download/'
  'draft_picks/draft_picks.csv'
)
SOURCE_PAGE = (
  'https://github.com/nflverse/nflverse-data/releases/tag/draft_picks'
)

#: Earliest NFL Draft year retained in the tidy per-school output.
DEFAULT_MIN_YEAR = 2018

#: Round and overall pick thresholds for top-tier NFL Draft counts.
FIRST_ROUND = 1
TOP_PICK_CUTOFF = 100

#: Smooth exponential decay parameters for overall pick value.
PICK_VALUE_BASE = 100.0
PICK_VALUE_DECAY = 0.025

#: Verified Pro-Football-Reference / nflverse college name -> ESPN school name.
#: Applied after expanding trailing ``St.`` -> ``State`` and ``Col.`` -> ``College``.
DRAFT_COLLEGE_ALIASES: dict[str, str] = {
  'Ala-Birmingham': 'UAB',
  'Appalachian St.': 'App State',
  'Appalachian State': 'App State',
  'Brigham Young': 'BYU',
  'Central Florida': 'UCF',
  'Connecticut': 'UConn',
  'Florida International': 'Florida International',
  'Hawaii': "Hawai'i",
  'La-Monroe': 'UL Monroe',
  'Louisiana-Lafayette': 'Louisiana',
  'Louisiana-Monroe': 'UL Monroe',
  'Massachusetts': 'Massachusetts',
  'Miami (FL)': 'Miami',
  'Middle Tenn. St.': 'Middle Tennessee',
  'Middle Tennessee State': 'Middle Tennessee',
  'Mississippi': 'Ole Miss',
  'North Carolina St.': 'NC State',
  'North Carolina State': 'NC State',
  'Pittsburgh': 'Pittsburgh',
  'Sam Houston St.': 'Sam Houston',
  'Sam Houston State': 'Sam Houston',
  'Southern California': 'USC',
  'Southern Methodist': 'SMU',
  'Texas Christian': 'TCU',
  'Texas-El Paso': 'UTEP',
  'Texas-San Antonio': 'UTSA',
}

_TRAILING_ST = re.compile(r'\bSt\.?$')
_TRAILING_COL = re.compile(r'\bCol\.?$')


class DraftError(RuntimeError):
  """Raised when NFL Draft data cannot be retrieved or parsed."""


def pick_value(pick: float | int) -> float:
  """Returns the exponential draft-capital score for an overall pick number.

  Args:
    pick (float | int): Overall 1-indexed NFL Draft pick number.

  Returns:
    float: Draft capital score (``100.0`` for pick #1, decaying smoothly).
  """
  if pd.isna(pick) or float(pick) < 1:
    return 0.0
  return PICK_VALUE_BASE * math.exp(-PICK_VALUE_DECAY * (float(pick) - 1.0))


def _normalize_pfr_college(college: str) -> str:
  """Expands common PFR abbreviations (``St.``, ``Col.``) cleanly."""
  text = str(college).strip()
  text = _TRAILING_ST.sub('State', text)
  text = _TRAILING_COL.sub('College', text)
  return text


def resolve_draft_college(
  college: str | None,
  lookup: dict[str, str],
) -> str | None:
  """Maps an nflverse/PFR college name to an ESPN FBS school name.

  Args:
    college (str | None): Raw college label from ``draft_picks.csv``.
    lookup (dict[str, str]): Canonical lookup from
      :func:`cfbmoney.names.build_lookup`.

  Returns:
    str | None: Matched ESPN school name, or ``None`` for non-FBS schools.
  """
  if not college or pd.isna(college):
    return None
  raw = str(college).strip()
  if not raw:
    return None
  if raw in DRAFT_COLLEGE_ALIASES:
    alias = DRAFT_COLLEGE_ALIASES[raw]
    resolved = names.resolve(alias, lookup)
    return resolved or alias
  direct = names.resolve(raw, lookup)
  if direct:
    return direct
  expanded = _normalize_pfr_college(raw)
  if expanded in DRAFT_COLLEGE_ALIASES:
    alias = DRAFT_COLLEGE_ALIASES[expanded]
    resolved = names.resolve(alias, lookup)
    return resolved or alias
  return names.resolve(expanded, lookup)


def download_draft_picks(
  cache_path: pathlib.Path | None = None,
  fresh: bool = False,
  timeout: int = 60,
) -> pd.DataFrame:
  """Downloads and caches the raw nflverse NFL Draft picks CSV.

  Args:
    cache_path (pathlib.Path | None): Local cache path; defaults to
      ``data/raw/nfl_draft_picks.csv``.
    fresh (bool): When ``True``, bypasses the cached file.
    timeout (int): HTTP request timeout in seconds.

  Returns:
    pd.DataFrame: Raw nflverse draft picks table.

  Raises:
    DraftError: If the CSV cannot be downloaded or parsed.
  """
  path = cache_path or (config.RAW_DIR / 'nfl_draft_picks.csv')
  path.parent.mkdir(parents=True, exist_ok=True)
  if not fresh and path.exists() and path.stat().st_size > 0:
    logger.info('Using cached NFL draft picks %s', path.name)
    return pd.read_csv(path)

  logger.info('Downloading nflverse NFL draft picks from %s', DRAFT_PICKS_URL)
  try:
    response = requests.get(DRAFT_PICKS_URL, timeout=timeout)
    response.raise_for_status()
    frame = pd.read_csv(io.BytesIO(response.content))
  except (requests.RequestException, ValueError, pd.errors.ParserError) as exc:
    raise DraftError(f'Could not fetch NFL draft picks: {exc}') from exc
  path.write_bytes(response.content)
  return frame


def aggregate_draft_picks(
  raw: pd.DataFrame,
  espn_schools: Iterable[str],
  min_year: int = DEFAULT_MIN_YEAR,
) -> pd.DataFrame:
  """Aggregates NFL Draft picks to one row per FBS school and draft year.

  Args:
    raw (pd.DataFrame): Raw nflverse draft picks frame.
    espn_schools (Iterable[str]): ESPN FBS school names to match against.
    min_year (int): Earliest draft year to keep.

  Returns:
    pd.DataFrame: Columns ``draft_year``, ``school``, ``picks``,
    ``first_round``, ``top100``, ``qb_picks`` and ``draft_value``.
  """
  needed = {'season', 'round', 'pick', 'college'}
  if raw.empty or not needed <= set(raw.columns):
    return pd.DataFrame(
      columns=[
        'draft_year',
        'school',
        'picks',
        'first_round',
        'top100',
        'qb_picks',
        'draft_value',
      ]
    )
  lookup = names.build_lookup(list(espn_schools))
  sub = raw[raw['season'] >= min_year].copy()
  sub['school'] = sub['college'].map(lambda c: resolve_draft_college(c, lookup))
  matched = sub[sub['school'].notna()].copy()
  if matched.empty:
    return pd.DataFrame(
      columns=[
        'draft_year',
        'school',
        'picks',
        'first_round',
        'top100',
        'qb_picks',
        'draft_value',
      ]
    )
  matched['pick_num'] = pd.to_numeric(matched['pick'], errors='coerce')
  matched['round_num'] = pd.to_numeric(matched['round'], errors='coerce')
  matched['is_first'] = (matched['round_num'] == FIRST_ROUND).astype(int)
  matched['is_top100'] = (matched['pick_num'] <= TOP_PICK_CUTOFF).astype(int)
  pos_col = (
    matched['position'].astype(str).str.upper()
    if 'position' in matched.columns
    else pd.Series('', index=matched.index)
  )
  matched['is_qb'] = (pos_col == 'QB').astype(int)
  matched['val'] = matched['pick_num'].map(pick_value)

  grouped = (
    matched.groupby(['season', 'school'], as_index=False)
    .agg(
      picks=('pick_num', 'size'),
      first_round=('is_first', 'sum'),
      top100=('is_top100', 'sum'),
      qb_picks=('is_qb', 'sum'),
      draft_value=('val', 'sum'),
    )
    .rename(columns={'season': 'draft_year'})
  )
  grouped['draft_year'] = grouped['draft_year'].astype(int)
  grouped['draft_value'] = np.round(grouped['draft_value'], 2)
  return grouped.sort_values(
    ['draft_year', 'draft_value', 'picks'], ascending=[False, False, False]
  ).reset_index(drop=True)


def fetch_and_write(
  espn_schools: Iterable[str],
  out_path: pathlib.Path | None = None,
  min_year: int = DEFAULT_MIN_YEAR,
  fresh: bool = False,
) -> pd.DataFrame:
  """Downloads, aggregates and saves tidy per-school NFL Draft counts.

  Args:
    espn_schools (Iterable[str]): ESPN FBS school names.
    out_path (pathlib.Path | None): Destination CSV; defaults to
      ``data/finance/nfl_draft_picks.csv``.
    min_year (int): Earliest draft year to keep.
    fresh (bool): Bypass cache when ``True``.

  Returns:
    pd.DataFrame: Aggregated draft picks frame written to disk.
  """
  raw = download_draft_picks(fresh=fresh)
  tidy = aggregate_draft_picks(raw, espn_schools, min_year=min_year)
  destination = out_path or (config.FINANCE_DIR / 'nfl_draft_picks.csv')
  destination.parent.mkdir(parents=True, exist_ok=True)
  tidy.to_csv(destination, index=False)
  logger.info(
    'Wrote %d school-draft rows (%d..%d) to %s',
    len(tidy),
    int(tidy['draft_year'].min()) if not tidy.empty else 0,
    int(tidy['draft_year'].max()) if not tidy.empty else 0,
    destination,
  )
  return tidy


def load_draft_picks(path: pathlib.Path | None = None) -> pd.DataFrame:
  """Reads the tidy NFL Draft picks table if present on disk."""
  target = path or (config.FINANCE_DIR / 'nfl_draft_picks.csv')
  if not target.exists():
    return pd.DataFrame()
  return pd.read_csv(target)


def main(argv: list[str] | None = None) -> int:
  """CLI entry point for standalone draft-data refreshes."""
  parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  parser.add_argument('--season', type=int, default=config.DEFAULT_SEASON)
  parser.add_argument('--min-year', type=int, default=DEFAULT_MIN_YEAR)
  parser.add_argument('--fresh', action='store_true')
  args = parser.parse_args(argv)

  logging.basicConfig(
    level=logging.INFO, format='%(levelname)s %(name)s: %(message)s'
  )
  teams_path = config.PROCESSED_DIR / f'teams_{args.season}.csv'
  if not teams_path.exists():
    raise DraftError(f'{teams_path} missing; run "cfbmoney fetch" first.')
  schools = pd.read_csv(teams_path)['school'].dropna().unique().tolist()
  fetch_and_write(schools, min_year=args.min_year, fresh=args.fresh)
  return 0


if __name__ == '__main__':
  raise SystemExit(main())
