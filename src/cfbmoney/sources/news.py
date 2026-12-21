"""Fetches and classifies live ESPN college football news into an intel log.

Designed as a reusable in-season and postseason tracker: every refresh pulls
ESPN's public CFB news feed, tags each article with matched FBS schools and
a structured topic (coaching carousel, portal/QB movement, CFP/bowls,
NIL/governance, NFL Draft), and merges cleanly into
``data/processed/news_intel_<season>.csv`` deduplicated by ESPN article id.
"""

from __future__ import annotations

import logging
import pathlib
from collections.abc import Iterable
from typing import Any

import pandas as pd

from .. import config
from .. import espn as espn_module

logger = logging.getLogger(__name__)

#: Default article count requested from ESPN's news endpoint.
DEFAULT_NEWS_LIMIT = 50

#: Ordered topic classification rules (first match wins).
TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
  (
    'coaching',
    (
      'fired',
      'hires ',
      'hired ',
      'naming ',
      'names ',
      'coach',
      'buyout',
      'interim',
      'coordinator',
      'resign',
      'stepping down',
    ),
  ),
  (
    'portal_qb',
    (
      'transfer portal',
      'portal',
      'opt out',
      'opts out',
      'opt-out',
      'eligibility',
      'restraining order',
      'tro ',
      'quarterback',
      ' qb ',
    ),
  ),
  (
    'nil_governance',
    (
      'nil',
      'revenue-shar',
      'revenue shar',
      'house settlement',
      'protect college sports',
      'salary cap',
      'collective',
      'ncaa',
    ),
  ),
  (
    'nfl_draft',
    (
      'nfl draft',
      'declare for',
      'declares for',
      'mock draft',
      'first-round pick',
    ),
  ),
  (
    'playoffs_bowls',
    (
      'playoff',
      'cfp',
      'bowl',
      'first round',
      'first-round',
      'quarterfinal',
      'semifinal',
      'rose bowl',
      'peach bowl',
      'cotton bowl',
      'fiesta bowl',
    ),
  ),
)

NEWS_COLUMNS = [
  'published_date',
  'article_id',
  'topic',
  'schools',
  'headline',
  'description',
  'url',
]


def classify_topic(headline: str, description: str = '') -> str:
  """Assigns an article to one structured off-field/postseason topic.

  Args:
    headline (str): Article headline.
    description (str): Short ESPN article summary.

  Returns:
    str: One of ``coaching``, ``portal_qb``, ``nil_governance``,
    ``nfl_draft``, ``playoffs_bowls`` or ``general``.
  """
  blob = f' {headline} {description} '.lower()
  for topic, keywords in TOPIC_KEYWORDS:
    if any(kw in blob for kw in keywords):
      return topic
  return 'general'


def _extract_schools(
  article: dict[str, Any],
  fbs_schools: set[str],
) -> list[str]:
  """Extracts matched FBS school names from ESPN category metadata & text."""
  found: list[str] = []
  for cat in article.get('categories') or []:
    if cat.get('type') != 'team':
      continue
    desc = str(cat.get('description') or '')
    team = cat.get('team') or {}
    loc = str(team.get('location') or '')
    for candidate in (loc, desc):
      if candidate in fbs_schools and candidate not in found:
        found.append(candidate)
    if not loc and desc:
      for school in fbs_schools:
        if desc.startswith(f'{school} ') and school not in found:
          found.append(school)
  text = f'{article.get("headline") or ""} {article.get("description") or ""}'
  for school in sorted(fbs_schools, key=len, reverse=True):
    if len(school) >= 4 and school in text and school not in found:
      found.append(school)
  return found[:4]


def parse_news_payload(
  payload: dict[str, Any],
  fbs_schools: Iterable[str],
) -> pd.DataFrame:
  """Converts a raw ESPN news payload into a structured intel DataFrame.

  Args:
    payload (dict[str, Any]): Output of :meth:`EspnClient.get_news`.
    fbs_schools (Iterable[str]): Valid FBS school names.

  Returns:
    pd.DataFrame: Tidy articles frame matching :data:`NEWS_COLUMNS`.
  """
  articles = payload.get('articles') or []
  if not articles:
    return pd.DataFrame(columns=NEWS_COLUMNS)
  school_set = {str(s) for s in fbs_schools if s}
  rows: list[dict[str, str]] = []
  for art in articles:
    art_id = str(art.get('dataSourceIdentifier') or art.get('id') or '')
    headline = str(art.get('headline') or '').strip()
    if not headline:
      continue
    desc = str(art.get('description') or '').strip()
    published = str(art.get('published') or '')[:10]
    links = art.get('links') or {}
    web = links.get('web') or {}
    url = str(web.get('href') or '')
    matched = _extract_schools(art, school_set)
    rows.append(
      {
        'published_date': published,
        'article_id': art_id or headline[:48],
        'topic': classify_topic(headline, desc),
        'schools': '; '.join(matched),
        'headline': headline,
        'description': desc,
        'url': url,
      }
    )
  frame = pd.DataFrame(rows, columns=NEWS_COLUMNS)
  return frame.drop_duplicates('article_id').reset_index(drop=True)


def fetch_and_merge_news(
  client: espn_module.EspnClient,
  fbs_schools: Iterable[str],
  season: int,
  limit: int = DEFAULT_NEWS_LIMIT,
  out_path: pathlib.Path | None = None,
) -> pd.DataFrame:
  """Fetches live ESPN CFB news and merges into the season intel archive.

  Args:
    client (EspnClient): Configured ESPN client.
    fbs_schools (Iterable[str]): FBS school names for entity tagging.
    season (int): Season year for the output filename.
    limit (int): Maximum ESPN articles to fetch per call.
    out_path (pathlib.Path | None): Optional output path override.

  Returns:
    pd.DataFrame: Deduplicated season news archive sorted newest-first.
  """
  payload = client.get_news(limit=limit)
  fresh = parse_news_payload(payload, fbs_schools)
  target = out_path or (config.PROCESSED_DIR / f'news_intel_{season}.csv')
  target.parent.mkdir(parents=True, exist_ok=True)
  if target.exists():
    try:
      prior = pd.read_csv(target)
      combined = pd.concat([fresh, prior], ignore_index=True)
    except (OSError, pd.errors.EmptyDataError):
      combined = fresh
  else:
    combined = fresh
  if combined.empty:
    return pd.DataFrame(columns=NEWS_COLUMNS)
  combined = (
    combined.drop_duplicates('article_id', keep='first')
    .sort_values(['published_date', 'article_id'], ascending=[False, False])
    .reset_index(drop=True)
  )
  combined.to_csv(target, index=False)
  logger.info('Wrote %d news intel rows to %s', len(combined), target)
  return combined


def load_news_intel(season: int) -> pd.DataFrame:
  """Reads the season ESPN news intel CSV if present."""
  target = config.PROCESSED_DIR / f'news_intel_{season}.csv'
  if not target.exists():
    return pd.DataFrame(columns=NEWS_COLUMNS)
  return pd.read_csv(target)
