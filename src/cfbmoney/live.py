"""General-purpose live college football terminal broadcast console.

Streams live ESPN game summaries in near-realtime (default 5-second polling)
with a Rich TUI featuring:

* Quarter-by-quarter linescore, Vegas spread/O-U/moneyline, and live status.
* Responsive 100-yard ASCII football field with yard ruler, drive-start
  marker, shaded drive progress, live ball, first-down line and red-zone flag.
* High-resolution 2D Unicode Braille plots for Win Probability (with Vegas
  pregame implied delta) and dual-line Cumulative Yards play-by-play.
* Per-play Win Probability Added (WPA / delta-WP) engine highlighting the
  biggest momentum swings and flashing newly arrived plays.
* Box score tug-of-war bars, computed Yards/Play and explosive plays,
  NCAA passer efficiency ratings, multi-player leaders and defensive stats.
* Color-coded Drive Timeline and Money-vs-Wins dossier loaded gracefully from
  ``data/processed/`` and ``data/finance/`` when present.
* Multi-game support: ``--multi`` side-by-side grid, ``--cycle`` auto-rotation
  for busy Saturdays, plus ``--team``, ``--conference``, ``--ranked`` and
  ``--cfp`` filters.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import time
from typing import Any

import pandas as pd
import requests
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import config
from . import espn
from . import postseason as postseason_module

logger = logging.getLogger(__name__)

#: Default seconds between live ESPN summary polls.
DEFAULT_INTERVAL_SEC = 5

#: Minimum allowed poll interval to avoid hammering ESPN's edge.
MIN_INTERVAL_SEC = 3

#: Refresh the full scoreboard every Nth summary tick during live streaming.
SCOREBOARD_EVERY_N_TICKS = 4

#: HTTP request timeout in seconds for live polling.
REQUEST_TIMEOUT_SEC = 10

#: Maximum events requested from ESPN scoreboard endpoint.
ESPN_SCOREBOARD_LIMIT = 150

#: Layout geometry constants for field, Braille plots and tables.
DEFAULT_TERM_WIDTH = 160
DEFAULT_TERM_HEIGHT = 68
TIGHT_TERM_HEIGHT = 64
MAX_FIELD_WIDTH = 100
MIN_FIELD_WIDTH = 44
MAX_BRAILLE_COLS = 64
MIN_BRAILLE_COLS = 32
WP_PLOT_ROWS = 7
WP_PLOT_ROWS_TIGHT = 5
YARDS_PLOT_ROWS = 5
YARDS_PLOT_ROWS_TIGHT = 4
COMPACT_BRAILLE_COLS = 36
COMPACT_BRAILLE_ROWS = 4
MIN_YARDS_AXIS = 50.0
TUG_BAR_WIDTH = 14
RECENT_PLAYS_COUNT = 8
RECENT_PLAYS_TIGHT = 5
RECENT_DRIVES_COUNT = 8
RECENT_DRIVES_TIGHT = 5
SCORING_SUMMARY_COUNT = 6
SCORING_SUMMARY_TIGHT = 4
LEADERS_PER_UNIT = 2
LEADERS_PER_UNIT_TIGHT = 1
TICKER_MAX_GAMES = 10
TICKER_MAX_GAMES_TIGHT = 6
MULTI_MAX_GAMES = 4

#: Analytics thresholds for explosive plays, WPA swings and new-play flash.
EXPLOSIVE_PASS_YDS = 15
EXPLOSIVE_RUSH_YDS = 10
TOP_WPA_SWINGS = 4
MIN_SWING_WP_PCT = 1.5
MIN_DISPLAY_WP_PCT = 0.5
RED_ZONE_YARDS = 20.0
NEW_PLAY_FLASH_SEC = 12.0
ESPN_UNRANKED_RANK = 99

#: Unicode Braille pixel bitmask: (dx in {0, 1}, dy in {0..3}) -> bit offset.
_BRAILLE_BITS: dict[tuple[int, int], int] = {
  (0, 0): 0x01,
  (0, 1): 0x02,
  (0, 2): 0x04,
  (1, 0): 0x08,
  (1, 1): 0x10,
  (1, 2): 0x20,
  (0, 3): 0x40,
  (1, 3): 0x80,
}


def _safe_float(val: Any) -> float | None:
  """Converts ``val`` to float or returns ``None`` when missing/invalid."""
  try:
    out = float(val)
    return None if pd.isna(out) else out
  except (TypeError, ValueError):
    return None


def _fmt_money(val: float | None) -> str:
  """Formats a USD figure in millions (e.g. ``$88.1M``)."""
  if val is None or pd.isna(val):
    return 'n/a'
  return f'${val / 1e6:.1f}M'


def moneyline_to_prob(ml: float | None) -> float | None:
  """Converts American moneyline odds into raw implied win probability.

  Args:
    ml (float | None): American moneyline (e.g. ``-305`` or ``+245``).

  Returns:
    float | None: Implied probability in ``(0, 1)``, or ``None``.
  """
  if ml is None or ml == 0:
    return None
  if ml < 0:
    return (-ml) / (-ml + 100.0)
  return 100.0 / (ml + 100.0)


def ncaa_passer_rating(
  comp: int,
  att: int,
  yds: int,
  td: int,
  ints: int,
) -> float | None:
  """Computes the official NCAA FBS passing efficiency rating.

  Args:
    comp (int): Completions.
    att (int): Pass attempts.
    yds (int): Passing yards.
    td (int): Passing touchdowns.
    ints (int): Interceptions thrown.

  Returns:
    float | None: NCAA efficiency rating, or ``None`` when ``att <= 0``.
  """
  if att <= 0:
    return None
  return (8.4 * yds + 330.0 * td + 100.0 * comp - 200.0 * ints) / att


def _resolve_season_csv(prefix: str, season: int) -> Any:
  """Returns the requested season CSV or falls back to the latest available."""
  exact = config.PROCESSED_DIR / f'{prefix}_{season}.csv'
  if exact.exists():
    return exact
  if config.PROCESSED_DIR.exists():
    candidates = sorted(config.PROCESSED_DIR.glob(f'{prefix}_*.csv'))
    if candidates:
      return candidates[-1]
  return exact


def load_repo_context(season: int) -> dict[str, dict[str, Any]]:
  """Loads local budget, coach pay, NFL Draft, campus and drama context.

  Gracefully falls back to the latest available season's financial/draft
  tables when ``season`` has not been generated yet, and returns an empty
  dict if no local CSV outputs exist so the console works out of the box.

  Args:
    season (int): Season year for local processed/finance tables.

  Returns:
    dict[str, dict[str, Any]]: Per-school context dictionary keyed by ESPN
    school name.
  """
  ctx: dict[str, dict[str, Any]] = {}
  analysis_path = _resolve_season_csv('analysis_table', season)
  if analysis_path.exists():
    df = pd.read_csv(analysis_path)
    if 'football_expenses' in df.columns:
      df['budget_rank'] = df['football_expenses'].rank(
        ascending=False, method='min'
      )
    for row in df.itertuples():
      school = str(getattr(row, 'school', '') or '')
      if not school:
        continue
      ctx[school] = {
        'conference': str(getattr(row, 'conference', '') or ''),
        'spend': _safe_float(getattr(row, 'football_expenses', None)),
        'budget_rank': _safe_float(getattr(row, 'budget_rank', None)),
        'recruiting': _safe_float(
          getattr(row, 'recruiting_expenses_men', None)
        ),
        'coach_pay': _safe_float(getattr(row, 'head_coach_pay', None)),
        'coach_name': str(getattr(row, 'head_coach', '') or ''),
        'margin': _safe_float(getattr(row, 'point_margin_per_game', None)),
        'enroll': _safe_float(getattr(row, 'undergrad_enrollment', None)),
        'sector': (
          'Private'
          if 'private' in str(getattr(row, 'sector', '')).lower()
          else 'Public'
        ),
        'drama': [],
      }

  draft_path = _resolve_season_csv('nfl_draft_pipeline', season)
  if draft_path.exists():
    ddf = pd.read_csv(draft_path)
    for row in ddf.itertuples():
      school = str(getattr(row, 'school', '') or '')
      if school in ctx:
        ctx[school]['picks_3yr'] = int(getattr(row, 'picks_3yr', 0) or 0)
        ctx[school]['first_round_3yr'] = int(
          getattr(row, 'first_round_3yr', 0) or 0
        )

  drama_path = config.FINANCE_DIR / f'postseason_drama_{season}.csv'
  if drama_path.exists():
    dr = pd.read_csv(drama_path)
    for row in dr.itertuples():
      school = str(getattr(row, 'espn_school', '') or '')
      headline = str(getattr(row, 'headline', '') or '')
      if school in ctx and headline:
        ctx[school]['drama'].append(headline)

  changes_path = config.FINANCE_DIR / f'coaching_changes_{season}.csv'
  if changes_path.exists():
    ch = pd.read_csv(changes_path)
    for row in ch.itertuples():
      school = str(getattr(row, 'espn_school', '') or '')
      dep = str(getattr(row, 'departure_type', '') or '')
      out_c = str(getattr(row, 'outgoing_coach', '') or '')
      if school in ctx and dep:
        note = f'Coach {dep}: {out_c}'
        if note not in ctx[school]['drama']:
          ctx[school]['drama'].append(note)
  return ctx


class LiveEspnFetcher:
  """Persistent-session ESPN client tailored for low-latency live polling."""

  def __init__(self, season: int = config.DEFAULT_SEASON) -> None:
    """Initialises a pooled HTTP session respecting ESPN UA defaults."""
    self.season = season
    self._session = requests.Session()
    if config.USER_AGENT:
      self._session.headers.update({'User-Agent': config.USER_AGENT})
    self._cached_events: list[dict[str, Any]] = []
    self._tick = 0

  def get_scoreboard(
    self,
    force: bool = False,
    date: str | None = None,
  ) -> list[dict[str, Any]]:
    """Fetches current FBS scoreboard (or a specific ``YYYYMMDD`` date).

    Throttles scoreboard polls to every ``SCOREBOARD_EVERY_N_TICKS`` calls
    so 5-second summary refreshes stay lightweight.

    Args:
      force (bool): Bypass throttle when ``True``.
      date (str | None): Optional ESPN date string (``YYYYMMDD`` or
        ``YYYYMMDD-YYYYMMDD`` range) to inspect any past or future slate.

    Returns:
      list[dict[str, Any]]: Deduplicated list of ESPN event dicts.
    """
    if (
      not force
      and self._cached_events
      and (self._tick % SCOREBOARD_EVERY_N_TICKS != 0)
    ):
      self._tick += 1
      return self._cached_events
    self._tick += 1
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    if date:
      queries: tuple[dict[str, Any], ...] = (
        {
          'groups': config.FBS_GROUP_ID,
          'dates': date,
          'limit': ESPN_SCOREBOARD_LIMIT,
        },
      )
    else:
      queries = (
        {'groups': config.FBS_GROUP_ID, 'limit': ESPN_SCOREBOARD_LIMIT},
        {
          'seasontype': config.POSTSEASON_TYPE,
          'groups': config.FBS_GROUP_ID,
          'limit': ESPN_SCOREBOARD_LIMIT,
        },
      )
    for params in queries:
      try:
        resp = self._session.get(
          f'{espn.SITE_API}/scoreboard',
          params=params,
          timeout=REQUEST_TIMEOUT_SEC,
        )
        resp.raise_for_status()
        for ev in resp.json().get('events', []):
          eid = str(ev.get('id', ''))
          if eid and eid not in seen:
            seen.add(eid)
            events.append(ev)
      except requests.RequestException:
        continue
    if events:
      self._cached_events = events
    return self._cached_events

  def get_summary(self, event_id: str) -> dict[str, Any]:
    """Fetches full live game summary (box score, win prob, drives, players)."""
    resp = self._session.get(
      f'{espn.SITE_API}/summary',
      params={'event': event_id},
      timeout=REQUEST_TIMEOUT_SEC,
    )
    resp.raise_for_status()
    return resp.json()


def _event_state(ev: dict[str, Any]) -> str:
  """Returns ESPN state string (``'in'``, ``'post'``, or ``'pre'``)."""
  return str(
    ev.get('competitions', [{}])[0]
    .get('status', {})
    .get('type', {})
    .get('state', '')
  )


def _event_is_cfp(ev: dict[str, Any]) -> bool:
  """Returns ``True`` when an ESPN scoreboard event is a CFP game."""
  notes = ev.get('competitions', [{}])[0].get('notes') or []
  text = ' '.join(str(n.get('headline', '')) for n in notes)
  return any(kw in text for kw in ('Playoff', 'CFP', 'National Championship'))


def _event_is_ranked(ev: dict[str, Any]) -> bool:
  """Returns ``True`` when either competitor holds a Top-25 rank."""
  comps = ev.get('competitions', [{}])[0].get('competitors') or []
  for comp in comps:
    rk = (comp.get('curatedRank') or {}).get('current')
    if rk is not None and 0 < int(rk) < ESPN_UNRANKED_RANK:
      return True
  return False


def _event_matches_conference(
  ev: dict[str, Any],
  conference_query: str,
  repo_ctx: dict[str, dict[str, Any]] | None,
) -> bool:
  """Returns ``True`` when an event involves the requested conference."""
  cq = conference_query.lower()
  comp = ev.get('competitions', [{}])[0]
  grp = comp.get('groups') or {}
  grp_text = f'{grp.get("name", "")} {grp.get("shortName", "")}'.lower()
  if cq in grp_text:
    return True
  if repo_ctx:
    comps = comp.get('competitors') or []
    schools = [str((c.get('team') or {}).get('location', '')) for c in comps]
    if any(
      cq in str(repo_ctx.get(s, {}).get('conference', '')).lower()
      for s in schools
    ):
      return True
  return False


def _team_match_priority(
  ev: dict[str, Any], team_query: str
) -> tuple[int, int] | None:
  """Scores how well an event matches ``team_query`` (lower is better)."""
  q = team_query.lower().strip()
  comps = ev.get('competitions', [{}])[0].get('competitors') or []
  exact = False
  partial = False
  for c in comps:
    team = c.get('team') or {}
    loc = str(team.get('location', '')).lower()
    abbr = str(team.get('abbreviation', '')).lower()
    disp = str(team.get('displayName', '')).lower()
    if q in (loc, abbr, disp):
      exact = True
    elif q in f'{loc} {disp} {abbr}':
      partial = True
  if not (exact or partial):
    return None
  state_rank = {'in': 0, 'pre': 1, 'post': 2}.get(_event_state(ev), 3)
  return (0 if exact else 1, state_rank)


def filter_events(
  events: list[dict[str, Any]],
  repo_ctx: dict[str, dict[str, Any]] | None = None,
  team_query: str | None = None,
  conference: str | None = None,
  cfp_only: bool = False,
  ranked_only: bool = False,
) -> list[dict[str, Any]]:
  """Applies user-requested filters to an ESPN scoreboard event list."""
  pool = list(events)
  if cfp_only:
    pool = [e for e in pool if _event_is_cfp(e)]
  if ranked_only:
    pool = [e for e in pool if _event_is_ranked(e)]
  if conference:
    pool = [
      e for e in pool if _event_matches_conference(e, conference, repo_ctx)
    ]
  if team_query:
    scored = []
    for ev in pool:
      prio = _team_match_priority(ev, team_query)
      if prio is not None:
        scored.append((prio, ev))
    scored.sort(key=lambda pair: pair[0])
    pool = [ev for _, ev in scored]
  return pool


def select_events(
  events: list[dict[str, Any]],
  repo_ctx: dict[str, dict[str, Any]] | None = None,
  event_id: str | None = None,
  team_query: str | None = None,
  conference: str | None = None,
  cfp_only: bool = False,
  ranked_only: bool = False,
  multi: bool = False,
  max_games: int = MULTI_MAX_GAMES,
  cycle_offset: int = 0,
) -> list[dict[str, Any]]:
  """Filters and selects game(s) to stream from an ESPN scoreboard list.

  Args:
    events (list[dict[str, Any]]): Raw ESPN scoreboard events.
    repo_ctx (dict[str, dict[str, Any]] | None): Local school context for
      conference filtering.
    event_id (str | None): Explicit ESPN event ID override.
    team_query (str | None): Case-insensitive team name/abbreviation substring.
    conference (str | None): Case-insensitive conference substring filter.
    cfp_only (bool): Keep only College Football Playoff games.
    ranked_only (bool): Keep only games featuring a ranked team.
    multi (bool): Return up to ``max_games`` games for multi-game layout.
    max_games (int): Maximum simultaneous games in ``multi`` mode.
    cycle_offset (int): Rotation offset when cycling through many live games.

  Returns:
    list[dict[str, Any]]: Ordered list of selected ESPN event dicts.
  """
  if not events:
    return []
  if event_id:
    matched = [e for e in events if str(e.get('id')) == str(event_id)]
    if matched:
      return matched

  pool = filter_events(
    events,
    repo_ctx=repo_ctx,
    team_query=team_query,
    conference=conference,
    cfp_only=cfp_only,
    ranked_only=ranked_only,
  )
  if not pool:
    return []
  if team_query:
    return pool[:max_games] if multi else [pool[0]]

  live = [e for e in pool if _event_state(e) == 'in']
  if live:
    if multi:
      n = len(live)
      start = (cycle_offset * max_games) % n if n > max_games else 0
      rotated = live[start:] + live[:start]
      return rotated[:max_games]
    idx = cycle_offset % len(live)
    return [live[idx]]

  finals = [e for e in pool if _event_state(e) == 'post']
  if finals:
    return finals[-max_games:] if multi else [finals[-1]]
  return pool[:max_games] if multi else pool[:1]


# --- High-Resolution 2D Unicode Braille Plotting -------------------------


def _draw_line(
  grid: list[list[int]],
  color_grid: list[list[str]],
  x0: int,
  y0: int,
  x1: int,
  y1: int,
  color: str,
  rows: int,
  cols: int,
) -> None:
  """Rasterizes a pixel line onto a 2x4-dots-per-cell Braille canvas."""
  max_x = cols * 2 - 1
  max_y = rows * 4 - 1
  dx = abs(x1 - x0)
  dy = abs(y1 - y0)
  sx = 1 if x0 < x1 else -1
  sy = 1 if y0 < y1 else -1
  err = dx - dy
  cx, cy = x0, y0
  while True:
    if 0 <= cx <= max_x and 0 <= cy <= max_y:
      cell_c = cx // 2
      cell_r = cy // 4
      grid[cell_r][cell_c] |= _BRAILLE_BITS[(cx % 2, cy % 4)]
      color_grid[cell_r][cell_c] = color
    if cx == x1 and cy == y1:
      break
    e2 = 2 * err
    if e2 > -dy:
      err -= dy
      cx += sx
    if e2 < dx:
      err += dx
      cy += sy


def braille_winprob_plot(
  winprob: list[dict[str, Any]],
  home_abbr: str,
  away_abbr: str,
  vegas_home_wp: float | None = None,
  cols: int = MAX_BRAILLE_COLS,
  rows: int = WP_PLOT_ROWS,
) -> list[Text]:
  """Renders a 2D Braille Win-Probability trajectory chart.

  Args:
    winprob (list[dict[str, Any]]): ESPN ``winprobability`` array.
    home_abbr (str): Home team abbreviation.
    away_abbr (str): Away team abbreviation.
    vegas_home_wp (float | None): Pregame Vegas implied home win probability.
    cols (int): Character column width of the plot canvas.
    rows (int): Character row height of the plot canvas.

  Returns:
    list[Text]: Rich ``Text`` lines forming the plot and header/axis.
  """
  if len(winprob) < 2:
    return [Text('  Waiting for win-probability data...', style='dim')]

  vals = [
    max(0.0, min(1.0, float(p.get('homeWinPercentage', 0.5)))) for p in winprob
  ]
  px_w = cols * 2
  px_h = rows * 4
  grid = [[0] * cols for _ in range(rows)]
  cgrid = [['dim'] * cols for _ in range(rows)]

  mid_py = px_h // 2
  for px in range(0, px_w, 3):
    grid[mid_py // 4][px // 2] |= _BRAILLE_BITS[(px % 2, mid_py % 4)]
    cgrid[mid_py // 4][px // 2] = 'bright_black'

  n = len(vals)
  pts = [
    (
      int(round(i / max(n - 1, 1) * (px_w - 1))),
      int(round((1.0 - v) * (px_h - 1))),
      v,
    )
    for i, v in enumerate(vals)
  ]
  for (x0, y0, v0), (x1, y1, v1) in zip(pts, pts[1:], strict=False):
    clr = 'bright_magenta' if (v0 + v1) / 2.0 >= 0.5 else 'bright_cyan'
    _draw_line(grid, cgrid, x0, y0, x1, y1, clr, rows, cols)

  cur_h = vals[-1] * 100.0
  cur_a = 100.0 - cur_h
  peak_h = max(vals) * 100.0
  low_h = min(vals) * 100.0
  hdr = Text()
  hdr.append(' Win Probability  ', style='bold white')
  hdr.append(f'{home_abbr} {cur_h:4.1f}%', style='bold bright_magenta')
  hdr.append('  vs  ', style='dim')
  hdr.append(f'{away_abbr} {cur_a:4.1f}%', style='bold bright_cyan')
  if vegas_home_wp is not None:
    delta = cur_h - vegas_home_wp * 100.0
    hdr.append(
      f'   (Vegas pre: {home_abbr} {vegas_home_wp * 100:.0f}%, '
      f'{delta:+.1f} pp)',
      style='dim',
    )
  lines: list[Text] = [hdr]

  y_labels = {
    0: f'100% {home_abbr:>3}',
    rows // 2: ' 50%    ',
    rows - 1: f'100% {away_abbr:>3}',
  }
  for r in range(rows):
    row_t = Text()
    lbl = y_labels.get(r, '        ')
    lbl_style = (
      'bright_magenta'
      if r == 0
      else ('bright_cyan' if r == rows - 1 else 'dim')
    )
    row_t.append(f'{lbl} ┤', style=lbl_style)
    for c in range(cols):
      ch = chr(0x2800 + grid[r][c])
      row_t.append(ch, style=cgrid[r][c] if grid[r][c] else 'dim')
    lines.append(row_t)

  foot = Text(
    f'         └{"─" * cols}  '
    f'({n} plays • {home_abbr} range {low_h:.0f}%-{peak_h:.0f}%)',
    style='dim',
  )
  lines.append(foot)
  return lines


def braille_yards_plot(
  all_plays: list[dict[str, Any]],
  home_id: str,
  home_abbr: str,
  away_abbr: str,
  cols: int = MAX_BRAILLE_COLS,
  rows: int = YARDS_PLOT_ROWS,
) -> list[Text]:
  """Renders a dual-line 2D Braille chart of cumulative offensive yards."""
  if len(all_plays) < 2:
    return []
  h_cum, a_cum = [0.0], [0.0]
  for pl in all_plays:
    tid = str(pl.get('team_id', ''))
    yds = float(pl.get('stat_yards', 0.0))
    ptype = str(pl.get('play_type', '')).lower()
    if any(k in ptype for k in ('rush', 'pass', 'sack', 'reception')):
      if tid == home_id:
        h_cum.append(h_cum[-1] + yds)
        a_cum.append(a_cum[-1])
      elif tid:
        h_cum.append(h_cum[-1])
        a_cum.append(a_cum[-1] + yds)
  if len(h_cum) < 3:
    return []

  max_y = max(max(h_cum), max(a_cum), MIN_YARDS_AXIS)
  px_w = cols * 2
  px_h = rows * 4
  grid = [[0] * cols for _ in range(rows)]
  cgrid = [['dim'] * cols for _ in range(rows)]
  n = len(h_cum)
  for series, clr in ((a_cum, 'bright_cyan'), (h_cum, 'bright_magenta')):
    pts = [
      (
        int(round(i / max(n - 1, 1) * (px_w - 1))),
        int(round((1.0 - max(0.0, v) / max_y) * (px_h - 1))),
      )
      for i, v in enumerate(series)
    ]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
      _draw_line(grid, cgrid, x0, y0, x1, y1, clr, rows, cols)

  hdr = Text()
  hdr.append(' Cumulative Yards ', style='bold white')
  hdr.append(
    f'━━ {home_abbr} {int(h_cum[-1])} yds', style='bold bright_magenta'
  )
  hdr.append('   ', style='dim')
  hdr.append(f'━━ {away_abbr} {int(a_cum[-1])} yds', style='bold bright_cyan')
  lines: list[Text] = [hdr]
  y_labels = {0: f'{int(max_y):4d} yd ', rows - 1: '   0 yd '}
  for r in range(rows):
    row_t = Text()
    row_t.append(f'{y_labels.get(r, "        ")}┤', style='dim')
    for c in range(cols):
      ch = chr(0x2800 + grid[r][c])
      row_t.append(ch, style=cgrid[r][c] if grid[r][c] else 'dim')
    lines.append(row_t)
  return lines


# --- Stadium Field, Plays & WPA Extraction -------------------------------


def collect_plays_and_wpa(
  summary: dict[str, Any],
  home_id: str,
  home_abbr: str,
  away_abbr: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """Deduplicates all drives' plays chronologically and computes per-play ΔWP.

  Args:
    summary (dict[str, Any]): Raw ESPN ``summary`` payload.
    home_id (str): ESPN home team ID.
    home_abbr (str): Home team abbreviation.
    away_abbr (str): Away team abbreviation.

  Returns:
    tuple[list[dict[str, Any]], list[dict[str, Any]]]: Full chronological
    plays list and top ``TOP_WPA_SWINGS`` momentum-swing plays.
  """
  drives = summary.get('drives') or {}
  drive_list = list(drives.get('previous') or [])
  cur = drives.get('current')
  if cur:
    cur_id = cur.get('id')
    if not any(d.get('id') == cur_id for d in drive_list):
      drive_list.append(cur)

  wp_list = summary.get('winprobability') or []
  wp_delta: dict[str, float] = {}
  prev_wp: float | None = None
  for entry in wp_list:
    pid = str(entry.get('playId') or '')
    cur_wp = float(entry.get('homeWinPercentage', 0.5))
    if prev_wp is not None and pid:
      wp_delta[pid] = (cur_wp - prev_wp) * 100.0
    prev_wp = cur_wp

  seen: set[str] = set()
  plays: list[dict[str, Any]] = []
  for drv in drive_list:
    drv_tid = str((drv.get('team') or {}).get('id') or '')
    for pl in drv.get('plays') or []:
      pid = str(pl.get('id') or '')
      if not pid or pid in seen:
        continue
      seen.add(pid)
      start_tid = str(
        ((pl.get('start') or {}).get('team') or {}).get('id') or drv_tid
      )
      ptype = str((pl.get('type') or {}).get('text') or '')
      stat_yds = _safe_float(pl.get('statYardage')) or 0.0
      plays.append(
        {
          'id': pid,
          'qtr': (pl.get('period') or {}).get('number', '?'),
          'clock': str((pl.get('clock') or {}).get('displayValue', '')),
          'team_id': start_tid,
          'team_abbr': home_abbr if start_tid == home_id else away_abbr,
          'play_type': ptype,
          'stat_yards': stat_yds,
          'text': str(pl.get('text', '')),
          'dwp_home': wp_delta.get(pid, 0.0),
          'scoring': bool(pl.get('scoringPlay')),
        }
      )

  top_swings = sorted(
    [p for p in plays if abs(p['dwp_home']) >= MIN_SWING_WP_PCT],
    key=lambda p: abs(p['dwp_home']),
    reverse=True,
  )[:TOP_WPA_SWINGS]
  return plays, top_swings


def stadium_field_graphic(
  summary: dict[str, Any],
  home_id: str,
  home_abbr: str,
  away_abbr: str,
  width: int = MAX_FIELD_WIDTH,
) -> list[Text]:
  """Draws a responsive 100-yard stadium field with ruler and drive markers."""
  cur_drive = (summary.get('drives') or {}).get('current') or {}
  plays = cur_drive.get('plays') or []
  if not plays:
    return []
  last = plays[-1]
  end_i = last.get('end') or {}
  start_i = last.get('start') or {}
  info = end_i if end_i.get('down') else start_i
  tid = str(
    (info.get('team') or {}).get('id')
    or (cur_drive.get('team') or {}).get('id')
    or ''
  )
  is_home = tid == home_id
  poss = home_abbr if is_home else away_abbr
  opp = away_abbr if is_home else home_abbr
  yte = _safe_float(info.get('yardsToEndzone'))
  if yte is None:
    return []
  ball_yd = max(0.0, min(100.0, 100.0 - yte))
  dist = _safe_float(info.get('distance'))
  fd_yd = min(100.0, ball_yd + dist) if (dist and dist > 0) else None
  drv_start_yte = _safe_float(
    (cur_drive.get('start') or {}).get('yardsToEndzone')
  )
  drv_start_yd = (
    max(0.0, min(100.0, 100.0 - drv_start_yte))
    if drv_start_yte is not None
    else None
  )

  ball_idx = max(0, min(width - 1, int(round(ball_yd / 100.0 * (width - 1)))))
  fd_idx = (
    max(0, min(width - 1, int(round(fd_yd / 100.0 * (width - 1)))))
    if fd_yd is not None
    else None
  )
  ds_idx = (
    max(0, min(width - 1, int(round(drv_start_yd / 100.0 * (width - 1)))))
    if drv_start_yd is not None
    else None
  )
  red_zone = yte <= RED_ZONE_YARDS

  ruler = [' '] * width
  for yd, lbl in (
    (0, 'G'),
    (10, '10'),
    (20, '20'),
    (30, '30'),
    (40, '40'),
    (50, '50'),
    (60, '40'),
    (70, '30'),
    (80, '20'),
    (90, '10'),
    (99, 'G'),
  ):
    pos = min(width - len(lbl), int(round(yd / 100.0 * (width - 1))))
    for k, ch in enumerate(lbl):
      if 0 <= pos + k < width:
        ruler[pos + k] = ch
  ruler_txt = Text(f'       {"".join(ruler)}', style='dim')

  turf = Text()
  turf.append(f' {poss:<4} ', style='bold white on dark_blue')
  turf.append('┃', style='bold white')
  lo_drv = min(ds_idx, ball_idx) if ds_idx is not None else -1
  hi_drv = max(ds_idx, ball_idx) if ds_idx is not None else -1
  for i in range(width):
    in_drv = ds_idx is not None and lo_drv <= i <= hi_drv
    if i == ball_idx:
      turf.append(
        '●',
        style='bold bright_yellow on red'
        if red_zone
        else 'bold bright_yellow on dark_green',
      )
    elif fd_idx is not None and i == fd_idx:
      turf.append('│', style='bold bright_yellow on dark_green')
    elif ds_idx is not None and i == ds_idx:
      turf.append('○', style='bold cyan on dark_green')
    elif i == width // 2:
      turf.append('┼', style='bold white on dark_green')
    elif in_drv:
      turf.append('═', style='bold bright_cyan on dark_green')
    elif i % 10 == 0:
      turf.append('┆', style='bright_black on dark_green')
    else:
      turf.append('─', style='green on dark_green')
  turf.append('┃', style='bold white')
  turf.append(
    f' {opp:>4} ',
    style='bold white on dark_red' if red_zone else 'bold white on grey23',
  )
  if red_zone:
    turf.append('  RED ZONE!', style='bold bright_red')

  dd = str(
    info.get('downDistanceText') or info.get('shortDownDistanceText') or ''
  )
  drv_desc = str(cur_drive.get('description') or '')
  info_line = Text('       ')
  if dd:
    info_line.append(f'{poss} {dd}', style='bold cyan')
  if drv_desc:
    info_line.append(f'   •   Current drive: {drv_desc}', style='dim')
  info_line.append('   (○ start  ═ gained  ● ball  │ 1st down)', style='dim')
  return [ruler_txt, turf, info_line]


def _tug_bar(a_val: float | None, h_val: float | None) -> Text:
  """Draws a proportional cyan-vs-magenta tug-of-war bar."""
  txt = Text()
  if a_val is None or h_val is None or (a_val <= 0 and h_val <= 0):
    txt.append('─' * TUG_BAR_WIDTH, style='dim')
    return txt
  a_pos = max(0.0, a_val)
  h_pos = max(0.0, h_val)
  tot = a_pos + h_pos
  if tot <= 0:
    txt.append('─' * TUG_BAR_WIDTH, style='dim')
    return txt
  a_n = int(round(a_pos / tot * TUG_BAR_WIDTH))
  h_n = TUG_BAR_WIDTH - a_n
  txt.append('▓' * a_n, style='cyan')
  txt.append('▓' * h_n, style='bright_magenta')
  return txt


def _parse_ratio_num(val: str) -> float | None:
  """Extracts a comparable float from ESPN stat strings."""
  if not val or val == '-':
    return None
  if ':' in val:
    parts = val.split(':')
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
      return float(int(parts[0]) * 60 + int(parts[1]))
  if '-' in val and not val.startswith('-'):
    left, right = val.split('-', 1)
    lf, rf = _safe_float(left), _safe_float(right)
    if lf is not None and rf is not None and rf > 0:
      return lf / rf
  if '/' in val:
    left, right = val.split('/', 1)
    lf, rf = _safe_float(left), _safe_float(right)
    if lf is not None and rf is not None and rf > 0:
      return lf / rf
  return _safe_float(val)


def _compute_advanced_splits(
  all_plays: list[dict[str, Any]],
  home_id: str,
) -> dict[str, dict[str, Any]]:
  """Computes play counts, yards/play, explosive plays and sacks."""
  out = {
    'home': {'plays': 0, 'yds': 0.0, 'explosive': 0},
    'away': {'plays': 0, 'yds': 0.0, 'explosive': 0},
  }
  for pl in all_plays:
    side = 'home' if pl['team_id'] == home_id else 'away'
    pt = pl['play_type'].lower()
    yds = pl['stat_yards']
    if any(k in pt for k in ('rush', 'pass', 'sack', 'reception')):
      out[side]['plays'] += 1
      out[side]['yds'] += yds
    if ('pass' in pt or 'reception' in pt) and yds >= EXPLOSIVE_PASS_YDS:
      out[side]['explosive'] += 1
    elif 'rush' in pt and yds >= EXPLOSIVE_RUSH_YDS:
      out[side]['explosive'] += 1
  return out


def _build_player_table(
  summary: dict[str, Any],
  home_abbr: str,
  away_abbr: str,
  leaders_limit: int = LEADERS_PER_UNIT,
) -> Table:
  """Builds multi-player Passing (with NCAA rating), Rush, Rec & Defense table."""
  ptbl = Table(box=box.SIMPLE, expand=True, padding=(0, 1))
  ptbl.add_column('Unit', style='bold dim', width=9)
  ptbl.add_column(f'{away_abbr} Leaders', style='cyan')
  ptbl.add_column(f'{home_abbr} Leaders', style='bright_magenta')

  by_abbr: dict[str, dict[str, list[str]]] = {away_abbr: {}, home_abbr: {}}
  for tp in (summary.get('boxscore') or {}).get('players') or []:
    abbr = str((tp.get('team') or {}).get('abbreviation') or '')
    if abbr not in by_abbr:
      continue
    for cat in tp.get('statistics') or []:
      cname = str(cat.get('name') or '')
      athletes = cat.get('athletes') or []
      entries: list[str] = []
      if cname == 'passing':
        for a in athletes[:leaders_limit]:
          nm = str((a.get('athlete') or {}).get('displayName', ''))
          st = a.get('stats') or []
          if len(st) >= 5 and '/' in str(st[0]):
            c_s, a_s = str(st[0]).split('/', 1)
            rtg = ncaa_passer_rating(
              int(c_s), int(a_s), int(st[1]), int(st[3]), int(st[4])
            )
            r_txt = f' [dim]RTG {rtg:.0f}[/dim]' if rtg is not None else ''
            entries.append(
              f'[bold]{nm}[/bold] {st[0]}, {st[1]}y {st[3]}TD/{st[4]}INT{r_txt}'
            )
      elif cname == 'rushing':
        for a in athletes[:leaders_limit]:
          nm = str((a.get('athlete') or {}).get('displayName', ''))
          st = a.get('stats') or []
          if len(st) >= 4:
            td = f', {st[3]}TD' if str(st[3]) != '0' else ''
            entries.append(f'[bold]{nm}[/bold] {st[0]}c {st[1]}y ({st[2]}){td}')
      elif cname == 'receiving':
        for a in athletes[:leaders_limit]:
          nm = str((a.get('athlete') or {}).get('displayName', ''))
          st = a.get('stats') or []
          if len(st) >= 4:
            td = f', {st[3]}TD' if str(st[3]) != '0' else ''
            entries.append(f'[bold]{nm}[/bold] {st[0]}r {st[1]}y{td}')
      elif cname == 'defensive':
        ranked = sorted(
          athletes,
          key=lambda a: (
            _safe_float((a.get('stats') or [0] * 6)[2]) or 0.0,
            _safe_float((a.get('stats') or [0] * 6)[3]) or 0.0,
            _safe_float((a.get('stats') or [0] * 6)[0]) or 0.0,
          ),
          reverse=True,
        )
        for a in ranked[:leaders_limit]:
          nm = str((a.get('athlete') or {}).get('displayName', ''))
          st = a.get('stats') or []
          if len(st) >= 4:
            bits = [f'{st[0]} tkl']
            if (_safe_float(st[2]) or 0) > 0:
              bits.append(f'{st[2]} SCK')
            if (_safe_float(st[3]) or 0) > 0:
              bits.append(f'{st[3]} TFL')
            entries.append(f'[bold]{nm}[/bold] {", ".join(bits)}')
      elif cname == 'interceptions' and athletes:
        for a in athletes[:leaders_limit]:
          nm = str((a.get('athlete') or {}).get('displayName', ''))
          st = a.get('stats') or []
          if st:
            by_abbr[abbr].setdefault('defensive', []).append(
              f'[bold bright_yellow]{nm} {st[0]} INT[/bold bright_yellow]'
            )
      if entries:
        by_abbr[abbr].setdefault(cname, []).extend(entries)

  for key, label in (
    ('passing', 'Passing'),
    ('rushing', 'Rushing'),
    ('receiving', 'Receiving'),
    ('defensive', 'Defense'),
  ):
    ptbl.add_row(
      label,
      '\n'.join(by_abbr[away_abbr].get(key, ['-'])),
      '\n'.join(by_abbr[home_abbr].get(key, ['-'])),
    )
  return ptbl


def _build_drive_timeline(
  summary: dict[str, Any],
  home_abbr: str,
  max_drives: int = RECENT_DRIVES_COUNT,
) -> list[Text]:
  """Builds a compact color-coded timeline of the latest drives."""
  drives = summary.get('drives') or {}
  prev = list(drives.get('previous') or [])
  cur = drives.get('current')
  if cur and not any(d.get('id') == cur.get('id') for d in prev):
    prev.append(cur)
  if not prev:
    return []

  lines: list[Text] = [
    Text(
      f'Drive Timeline (latest {min(len(prev), max_drives)})',
      style='bold underline white',
    )
  ]
  start_idx = max(0, len(prev) - max_drives)
  for idx, drv in enumerate(prev[start_idx:], start=start_idx + 1):
    abbr = str((drv.get('team') or {}).get('abbreviation') or '?')
    res = str(drv.get('displayResult') or 'LIVE')
    desc = str(drv.get('description') or '')
    t_style = 'bright_magenta' if abbr == home_abbr else 'bright_cyan'
    r_low = res.lower()
    if 'touchdown' in r_low:
      r_style = 'bold bright_green'
    elif 'field goal' in r_low:
      r_style = 'bold yellow'
    elif any(k in r_low for k in ('interception', 'fumble', 'downs', 'safety')):
      r_style = 'bold bright_red'
    elif res == 'LIVE':
      r_style = 'bold white on red'
    else:
      r_style = 'dim'
    row = Text()
    row.append(f' D{idx:<2} ', style='dim')
    row.append(f'{abbr:<4} ', style=f'bold {t_style}')
    row.append(f'{res:<14} ', style=r_style)
    row.append(desc, style='white' if res == 'LIVE' else 'dim')
    lines.append(row)
  return lines


# --- Main Dashboard Views ------------------------------------------------


def build_game_view(
  summary: dict[str, Any],
  repo_ctx: dict[str, dict[str, Any]],
  last_seen_play_id: str | None = None,
  new_play_ts: float = 0.0,
  term_width: int = DEFAULT_TERM_WIDTH,
  term_height: int = DEFAULT_TERM_HEIGHT,
  compact: bool = False,
) -> tuple[Group, str | None, float]:
  """Builds the full (or compact multi-game) Rich view for one game.

  Args:
    summary (dict[str, Any]): ESPN game summary payload.
    repo_ctx (dict[str, dict[str, Any]]): Local per-school Money-vs-Wins data.
    last_seen_play_id (str | None): Prior latest play ID for flash detection.
    new_play_ts (float): Timestamp of most recent new play.
    term_width (int): Terminal column width for responsive sizing.
    term_height (int): Terminal row height to prevent bottom clipping.
    compact (bool): Render condensed card for ``--multi`` grid.

  Returns:
    tuple[Group, str | None, float]: Renderable group, updated latest play ID,
    and updated new-play timestamp.
  """
  header = summary.get('header') or {}
  hcomp = (header.get('competitions') or [{}])[0]
  comps = hcomp.get('competitors') or []
  if len(comps) < 2:
    return (
      Group(Panel('Incomplete ESPN game summary.', border_style='red')),
      (last_seen_play_id),
      new_play_ts,
    )
  home = next((c for c in comps if c.get('homeAway') == 'home'), comps[0])
  away = next((c for c in comps if c.get('homeAway') == 'away'), comps[-1])

  h_team = home.get('team') or {}
  a_team = away.get('team') or {}
  h_id = str(h_team.get('id') or '')
  h_name = str(h_team.get('location') or h_team.get('displayName') or 'Home')
  a_name = str(a_team.get('location') or a_team.get('displayName') or 'Away')
  h_abbr = str(h_team.get('abbreviation') or h_name[:3].upper())
  a_abbr = str(a_team.get('abbreviation') or a_name[:3].upper())
  h_rank = f'#{home["rank"]} ' if home.get('rank') else ''
  a_rank = f'#{away["rank"]} ' if away.get('rank') else ''
  h_rec = (home.get('record') or [{}])[0].get('displayValue', '')
  a_rec = (away.get('record') or [{}])[0].get('displayValue', '')
  h_score = str(home.get('score', '0'))
  a_score = str(away.get('score', '0'))

  status_t = (hcomp.get('status') or {}).get('type') or {}
  state = str(status_t.get('state', ''))
  detail = str(status_t.get('detail') or status_t.get('description') or '')
  note = str(header.get('gameNote') or '')
  if not note:
    notes = hcomp.get('notes') or []
    note = str(notes[0].get('headline', '')) if notes else 'College Football'

  venue = str(
    ((summary.get('gameInfo') or {}).get('venue') or {}).get('fullName', '')
  )
  pc = (summary.get('pickcenter') or [{}])[0]
  h_ml = _safe_float((pc.get('homeTeamOdds') or {}).get('moneyLine'))
  a_ml = _safe_float((pc.get('awayTeamOdds') or {}).get('moneyLine'))
  vegas_h_wp = moneyline_to_prob(h_ml)
  odds_bits = []
  if pc.get('details'):
    odds_bits.append(f'Line {pc["details"]}')
  if pc.get('overUnder'):
    odds_bits.append(f'O/U {pc["overUnder"]}')
  if h_ml is not None and a_ml is not None:
    odds_bits.append(f'ML {h_abbr} {int(h_ml):+d} / {a_abbr} {int(a_ml):+d}')
  odds_str = ('  |  ' + '  •  '.join(odds_bits)) if odds_bits else ''

  all_plays, top_swings = collect_plays_and_wpa(summary, h_id, h_abbr, a_abbr)
  latest_pid = all_plays[-1]['id'] if all_plays else last_seen_play_id
  now_ts = time.time()
  if (
    latest_pid
    and latest_pid != last_seen_play_id
    and last_seen_play_id is not None
  ):
    new_play_ts = now_ts
  is_fresh_play = (now_ts - new_play_ts) < NEW_PLAY_FLASH_SEC

  # --- Top Banner ---
  h_ls = [str(x.get('displayValue', '-')) for x in home.get('linescores', [])]
  a_ls = [str(x.get('displayValue', '-')) for x in away.get('linescores', [])]
  n_q = max(4, len(h_ls), len(a_ls))
  ls_tbl = Table(box=box.SIMPLE_HEAVY, expand=True, padding=(0, 1))
  ls_tbl.add_column('Team', style='bold', min_width=24)
  for q in range(1, n_q + 1):
    ls_tbl.add_column(
      f'Q{q}' if q <= 4 else f'OT{q - 4}', justify='right', width=4
    )
  ls_tbl.add_column(
    'TOTAL', justify='right', style='bold bright_white', width=6
  )

  for lbl, rec, ls, sc, won, tclr in (
    (
      f'{a_rank}{a_name} ({a_abbr})',
      a_rec,
      a_ls,
      a_score,
      away.get('winner'),
      'bright_cyan',
    ),
    (
      f'{h_rank}{h_name} ({h_abbr})',
      h_rec,
      h_ls,
      h_score,
      home.get('winner'),
      'bright_magenta',
    ),
  ):
    padded = ls + ['-'] * (n_q - len(ls))
    sc_style = 'bold bright_green' if won else f'bold {tclr}'
    ls_tbl.add_row(
      f'[{tclr}]{lbl}[/{tclr}]  [dim]{rec}[/dim]',
      *padded,
      Text(sc, style=sc_style),
    )

  top_items: list[Any] = [ls_tbl]
  status_bar = Text()
  if state == 'in':
    status_bar.append(' LIVE ', style='bold white on red')
    status_bar.append(f'  {detail}', style='bold bright_yellow')
    if is_fresh_play:
      status_bar.append('   ★ NEW PLAY', style='bold black on bright_yellow')
  else:
    bg = 'green' if state == 'post' else 'blue'
    status_bar.append(
      f' {detail.upper() or state.upper()} ', style=f'bold white on {bg}'
    )
  top_items.append(status_bar)

  field_w = min(MAX_FIELD_WIDTH, max(MIN_FIELD_WIDTH, term_width - 28))
  braille_w = min(
    MAX_BRAILLE_COLS, max(MIN_BRAILLE_COLS, (term_width // 2) - 20)
  )
  play_clip = max(56, (term_width // 2) - 30)

  if state == 'in' and not compact:
    top_items.extend(
      stadium_field_graphic(summary, h_id, h_abbr, a_abbr, width=field_w)
    )
  elif compact:
    winprob = summary.get('winprobability') or []
    if winprob:
      top_items.extend(
        braille_winprob_plot(
          winprob,
          h_abbr,
          a_abbr,
          vegas_h_wp,
          cols=COMPACT_BRAILLE_COLS,
          rows=COMPACT_BRAILLE_ROWS,
        )
      )
    a_sp = repo_ctx.get(a_name, {}).get('spend')
    h_sp = repo_ctx.get(h_name, {}).get('spend')
    if a_sp and h_sp and min(a_sp, h_sp) > 0:
      r = max(a_sp, h_sp) / min(a_sp, h_sp)
      richer = h_abbr if h_sp >= a_sp else a_abbr
      top_items.append(
        Text(
          f' Budget: {a_abbr} {_fmt_money(a_sp)} vs {h_abbr} {_fmt_money(h_sp)} '
          f'({r:.2f}x, {richer} richer)',
          style='bold red' if r >= postseason_module.MISMATCH_RATIO else 'dim',
        )
      )
    if all_plays:
      lp = all_plays[-1]
      top_items.append(
        Text(
          f' Last: Q{lp["qtr"]} {lp["clock"]} {lp["text"][:76]}', style='white'
        )
      )

  banner = Panel(
    Group(*top_items),
    title=f'[bold bright_white]{note}[/bold bright_white]',
    subtitle=f'[dim]{venue}{odds_str}[/dim]',
    border_style='bright_red' if state == 'in' else 'cyan',
  )
  if compact:
    return Group(banner), latest_pid, new_play_ts

  tight = term_height <= TIGHT_TERM_HEIGHT
  wp_rows = WP_PLOT_ROWS_TIGHT if tight else WP_PLOT_ROWS
  yds_rows = YARDS_PLOT_ROWS_TIGHT if tight else YARDS_PLOT_ROWS
  swings_lim = 3 if tight else TOP_WPA_SWINGS
  leaders_lim = LEADERS_PER_UNIT_TIGHT if tight else LEADERS_PER_UNIT
  drives_lim = RECENT_DRIVES_TIGHT if tight else RECENT_DRIVES_COUNT
  plays_lim = RECENT_PLAYS_TIGHT if tight else RECENT_PLAYS_COUNT
  scoring_lim = SCORING_SUMMARY_TIGHT if tight else SCORING_SUMMARY_COUNT

  # --- Row 2 Left: 2D Braille Plots & Top WPA Swings ---
  winprob = summary.get('winprobability') or []
  plot_items: list[Any] = []
  plot_items.extend(
    braille_winprob_plot(
      winprob, h_abbr, a_abbr, vegas_h_wp, cols=braille_w, rows=wp_rows
    )
  )
  yds_lines = braille_yards_plot(
    all_plays, h_id, h_abbr, a_abbr, cols=braille_w, rows=yds_rows
  )
  if yds_lines:
    plot_items.append(Text(''))
    plot_items.extend(yds_lines)
  if top_swings:
    plot_items.append(Text(''))
    plot_items.append(
      Text('Biggest Momentum Swings (Live WPA)', style='bold underline white')
    )
    for sw in top_swings[:swings_lim]:
      dwp = sw['dwp_home']
      fav = h_abbr if dwp >= 0 else a_abbr
      clr = 'bright_magenta' if dwp >= 0 else 'bright_cyan'
      line = Text()
      line.append(f' +{abs(dwp):4.1f}% {fav:<3}', style=f'bold {clr}')
      line.append(f' Q{sw["qtr"]} {sw["clock"]:>5}  ', style='dim')
      line.append(sw['text'][:play_clip], style='white')
      plot_items.append(line)

  plots_panel = Panel(
    Group(*plot_items),
    title='[bold]Live Trajectory Plots & Win-Probability Swings[/bold]',
    border_style='magenta',
  )

  # --- Row 2 Right: Box Score Tug-of-War & Full Player Stats ---
  box_teams = (summary.get('boxscore') or {}).get('teams') or []
  stat_map: dict[str, dict[str, str]] = {}
  for bt in box_teams:
    abbr = str((bt.get('team') or {}).get('abbreviation') or '')
    stat_map[abbr] = {
      str(s.get('name')): str(s.get('displayValue', '-'))
      for s in bt.get('statistics') or []
    }
  a_st = stat_map.get(a_abbr, {})
  h_st = stat_map.get(h_abbr, {})
  adv = _compute_advanced_splits(all_plays, h_id)

  btbl = Table(box=box.SIMPLE, expand=True, padding=(0, 1))
  btbl.add_column(a_abbr, justify='right', style='bold bright_cyan', width=9)
  btbl.add_column('Tug-of-War', justify='center', width=TUG_BAR_WIDTH + 2)
  btbl.add_column(h_abbr, justify='left', style='bold bright_magenta', width=9)
  btbl.add_column('Metric', style='dim')

  a_ypp = (
    adv['away']['yds'] / adv['away']['plays'] if adv['away']['plays'] else 0.0
  )
  h_ypp = (
    adv['home']['yds'] / adv['home']['plays'] if adv['home']['plays'] else 0.0
  )
  stat_rows = [
    (a_st.get('totalYards', '-'), h_st.get('totalYards', '-'), 'Total Yards'),
    (f'{a_ypp:.1f}', f'{h_ypp:.1f}', 'Yards / Play'),
    (
      a_st.get('netPassingYards', '-'),
      h_st.get('netPassingYards', '-'),
      'Passing Yards',
    ),
    (
      a_st.get('completionAttempts', '-'),
      h_st.get('completionAttempts', '-'),
      'Comp / Att',
    ),
    (
      a_st.get('rushingYards', '-'),
      h_st.get('rushingYards', '-'),
      'Rushing Yards',
    ),
    (
      str(adv['away']['explosive']),
      str(adv['home']['explosive']),
      f'Explosive ({EXPLOSIVE_PASS_YDS}p/{EXPLOSIVE_RUSH_YDS}r)',
    ),
    (a_st.get('firstDowns', '-'), h_st.get('firstDowns', '-'), 'First Downs'),
    (
      a_st.get('thirdDownEff', '-'),
      h_st.get('thirdDownEff', '-'),
      '3rd Down Eff',
    ),
    (a_st.get('turnovers', '-'), h_st.get('turnovers', '-'), 'Turnovers'),
    (
      a_st.get('possessionTime', '-'),
      h_st.get('possessionTime', '-'),
      'Time of Poss',
    ),
    (
      a_st.get('totalPenaltiesYards', '-'),
      h_st.get('totalPenaltiesYards', '-'),
      'Penalties',
    ),
  ]
  for av, hv, lbl in stat_rows:
    btbl.add_row(
      av, _tug_bar(_parse_ratio_num(av), _parse_ratio_num(hv)), hv, lbl
    )

  box_panel = Panel(
    Group(
      btbl,
      _build_player_table(summary, h_abbr, a_abbr, leaders_limit=leaders_lim),
    ),
    title='[bold]Box Score Tug-of-War & Full Player Stats[/bold]',
    border_style='blue',
  )

  # --- Row 3 Left: Money-vs-Wins Dossier & Drive Timeline ---
  a_ctx = repo_ctx.get(a_name, {})
  h_ctx = repo_ctx.get(h_name, {})
  a_sp, h_sp = a_ctx.get('spend'), h_ctx.get('spend')
  m_items: list[Any] = []
  if a_ctx or h_ctx:
    mtbl = Table(box=box.SIMPLE, expand=True, padding=(0, 1))
    mtbl.add_column('Money / Program', style='dim', width=18)
    mtbl.add_column(a_abbr, justify='right', style='cyan')
    mtbl.add_column(h_abbr, justify='right', style='bright_magenta')
    a_rk = (
      f' (#{int(a_ctx["budget_rank"])})' if a_ctx.get('budget_rank') else ''
    )
    h_rk = (
      f' (#{int(h_ctx["budget_rank"])})' if h_ctx.get('budget_rank') else ''
    )
    mtbl.add_row(
      'Football Budget',
      f'{_fmt_money(a_sp)}{a_rk}',
      f'{_fmt_money(h_sp)}{h_rk}',
    )
    mtbl.add_row(
      'Recruiting / Coach',
      f'{_fmt_money(a_ctx.get("recruiting"))} / {_fmt_money(a_ctx.get("coach_pay"))}',
      f'{_fmt_money(h_ctx.get("recruiting"))} / {_fmt_money(h_ctx.get("coach_pay"))}',
    )
    mtbl.add_row(
      '3-yr NFL Draft',
      f'{a_ctx.get("picks_3yr", 0)} ({a_ctx.get("first_round_3yr", 0)} R1)',
      f'{h_ctx.get("picks_3yr", 0)} ({h_ctx.get("first_round_3yr", 0)} R1)',
    )
    mtbl.add_row(
      'Margin / Campus',
      f'{a_ctx["margin"]:+.1f} | {int(a_ctx["enroll"]) // 1000}k '
      f'{a_ctx.get("sector", "")[:4]}'
      if a_ctx.get('margin') is not None and a_ctx.get('enroll')
      else 'n/a',
      f'{h_ctx["margin"]:+.1f} | {int(h_ctx["enroll"]) // 1000}k '
      f'{h_ctx.get("sector", "")[:4]}'
      if h_ctx.get('margin') is not None and h_ctx.get('enroll')
      else 'n/a',
    )
    m_items.append(mtbl)
    if a_sp and h_sp and min(a_sp, h_sp) > 0:
      ratio = max(a_sp, h_sp) / min(a_sp, h_sp)
      richer = h_name if h_sp >= a_sp else a_name
      is_mis = ratio >= postseason_module.MISMATCH_RATIO
      g_txt = Text()
      g_txt.append(
        f' Budget Gap: {ratio:.2f}x ({richer} richer)',
        style='bold bright_red' if is_mis else 'bold yellow',
      )
      if is_mis:
        g_txt.append('  [2x+ BUDGET MISMATCH]', style='bold red')
      m_items.append(g_txt)
    for s_lbl, s_ctx in ((a_name, a_ctx), (h_name, h_ctx)):
      for item in s_ctx.get('drama', [])[:2]:
        m_items.append(Text(f' ⚠ {s_lbl}: {item}', style='yellow'))
  else:
    m_items.append(
      Text(
        ' Run "make data && make report" to populate budget/draft overlays.',
        style='dim',
      )
    )

  drv_lines = _build_drive_timeline(summary, h_abbr, max_drives=drives_lim)
  if drv_lines:
    m_items.append(Text(''))
    m_items.extend(drv_lines)

  context_panel = Panel(
    Group(*m_items),
    title='[bold]Money vs Wins Dossier & Drive Timeline[/bold]',
    border_style='yellow',
  )

  # --- Row 3 Right: Scoring Summary & Live Play-by-Play with ΔWP ---
  pbp_items: list[Any] = []
  scoring = summary.get('scoringPlays') or []
  if scoring:
    pbp_items.append(Text('Scoring Summary', style='bold underline white'))
    for sp in scoring[-scoring_lim:]:
      qtr = (sp.get('period') or {}).get('number', '?')
      clk = (sp.get('clock') or {}).get('displayValue', '')
      tm = (sp.get('team') or {}).get('abbreviation', '')
      pbp_items.append(
        Text(
          f' Q{qtr} {clk:>5} [{tm}] {str(sp.get("text", ""))[:play_clip]}',
          style='green',
        )
      )
    pbp_items.append(Text(''))

  pbp_items.append(
    Text('Live Play-by-Play (with ΔWP)', style='bold underline white')
  )
  for idx, pl in enumerate(reversed(all_plays[-plays_lim:])):
    row = Text()
    if idx == 0 and is_fresh_play:
      row.append('★ ', style='bold bright_yellow')
    else:
      row.append('  ')
    row.append(f'Q{pl["qtr"]} {pl["clock"]:>5} ', style='dim')
    dwp = pl['dwp_home']
    if abs(dwp) >= MIN_DISPLAY_WP_PCT:
      fav = h_abbr if dwp >= 0 else a_abbr
      wclr = 'bright_magenta' if dwp >= 0 else 'bright_cyan'
      row.append(f'[+{abs(dwp):4.1f}% {fav}] ', style=f'bold {wclr}')
    else:
      row.append('[   —     ] ', style='dim')
    p_style = (
      'bold bright_yellow'
      if (idx == 0 and is_fresh_play)
      else ('bold green' if pl['scoring'] else 'white')
    )
    row.append(pl['text'][:play_clip], style=p_style)
    pbp_items.append(row)

  pbp_panel = Panel(
    Group(*pbp_items),
    title='[bold]Live Play-by-Play & Scoring[/bold]',
    border_style='green',
  )

  mid_row = Columns([plots_panel, box_panel], equal=True, expand=True)
  low_row = Columns([context_panel, pbp_panel], equal=True, expand=True)
  return Group(banner, mid_row, low_row), latest_pid, new_play_ts


def _event_competitors(
  ev: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
  """Extracts ``(away, home)`` competitor dicts from an ESPN scoreboard event."""
  comps = ev.get('competitions', [{}])[0].get('competitors') or []
  if len(comps) < 2:
    return None
  home = next((c for c in comps if c.get('homeAway') == 'home'), comps[0])
  away = next((c for c in comps if c.get('homeAway') == 'away'), comps[-1])
  return away, home


def build_games_list_table(
  events: list[dict[str, Any]],
  repo_ctx: dict[str, dict[str, Any]],
) -> Table:
  """Builds a summary table of scoreboard events for ``--list`` mode."""
  tbl = Table(
    title='College Football Scoreboard & Budget Gaps',
    box=box.SIMPLE_HEAVY,
    expand=True,
  )
  tbl.add_column('Event ID', style='dim', width=10, no_wrap=True)
  tbl.add_column('Status', width=13, no_wrap=True, overflow='ellipsis')
  tbl.add_column('Matchup', ratio=3, no_wrap=True, overflow='ellipsis')
  tbl.add_column('Gap', justify='right', width=6, no_wrap=True)
  tbl.add_column(
    'Event / Bowl', style='dim', ratio=2, no_wrap=True, overflow='ellipsis'
  )

  def _sort_key(ev: dict[str, Any]) -> tuple[int, int, str]:
    st = _event_state(ev)
    prio = {'in': 0, 'pre': 1, 'post': 2}.get(st, 3)
    feat = 0 if (_event_is_cfp(ev) or _event_is_ranked(ev)) else 1
    return (prio, feat, str(ev.get('date', '')))

  for ev in sorted(events, key=_sort_key):
    pair = _event_competitors(ev)
    if pair is None:
      continue
    away, home = pair
    a_loc = str((away.get('team') or {}).get('location', ''))
    h_loc = str((home.get('team') or {}).get('location', ''))
    if a_loc == 'TBD' and h_loc == 'TBD':
      continue
    comp = ev.get('competitions', [{}])[0]
    st = comp.get('status', {}).get('type', {})
    state = str(st.get('state', ''))
    detail = str(st.get('shortDetail') or st.get('detail') or '')
    st_clr = (
      'bold bright_red'
      if state == 'in'
      else ('green' if state == 'post' else 'cyan')
    )
    a_rk = (away.get('curatedRank') or {}).get('current')
    h_rk = (home.get('curatedRank') or {}).get('current')
    a_pfx = f'#{a_rk} ' if a_rk and 0 < int(a_rk) < ESPN_UNRANKED_RANK else ''
    h_pfx = f'#{h_rk} ' if h_rk and 0 < int(h_rk) < ESPN_UNRANKED_RANK else ''
    if state in ('in', 'post'):
      matchup = (
        f'{a_pfx}{a_loc} {away.get("score", "")} @ '
        f'{h_pfx}{h_loc} {home.get("score", "")}'
      )
    else:
      matchup = f'{a_pfx}{a_loc} @ {h_pfx}{h_loc}'

    a_sp = repo_ctx.get(a_loc, {}).get('spend')
    h_sp = repo_ctx.get(h_loc, {}).get('spend')
    gap_cell = Text('—', style='dim')
    if a_sp and h_sp and min(a_sp, h_sp) > 0:
      r = max(a_sp, h_sp) / min(a_sp, h_sp)
      gap_cell = Text(
        f'{r:.2f}x',
        style='bold red' if r >= postseason_module.MISMATCH_RATIO else 'white',
      )
    notes = comp.get('notes') or []
    note = str(notes[0].get('headline', '')) if notes else ''
    tbl.add_row(
      str(ev.get('id', '')),
      Text(detail, style=st_clr),
      matchup,
      gap_cell,
      note,
    )
  return tbl


def build_ticker(
  events: list[dict[str, Any]],
  repo_ctx: dict[str, dict[str, Any]],
  active_ids: set[str],
  max_games: int = TICKER_MAX_GAMES,
) -> Panel:
  """Builds a compact 2-column scoreboard ticker across live/recent games."""

  def _sort_key(ev: dict[str, Any]) -> tuple[int, int, str]:
    st = _event_state(ev)
    prio = {'in': 0, 'post': 1, 'pre': 2}.get(st, 3)
    feat = 0 if (_event_is_cfp(ev) or _event_is_ranked(ev)) else 1
    return (prio, feat, str(ev.get('date', '')))

  items: list[Text] = []
  for ev in sorted(events, key=_sort_key):
    if len(items) >= max_games:
      break
    pair = _event_competitors(ev)
    if pair is None:
      continue
    a, h = pair
    comp = ev.get('competitions', [{}])[0]
    st = comp.get('status', {}).get('type', {})
    state = str(st.get('state', ''))
    detail = str(st.get('shortDetail') or st.get('detail') or '')[:12]
    a_loc = str((a.get('team') or {}).get('location', ''))
    h_loc = str((h.get('team') or {}).get('location', ''))
    if a_loc == 'TBD' and h_loc == 'TBD':
      continue
    a_sc, h_sc = str(a.get('score', '')), str(h.get('score', ''))
    a_sp = repo_ctx.get(a_loc, {}).get('spend')
    h_sp = repo_ctx.get(h_loc, {}).get('spend')
    gap = ''
    is_mis = False
    if a_sp and h_sp and min(a_sp, h_sp) > 0:
      r = max(a_sp, h_sp) / min(a_sp, h_sp)
      gap = f' [{r:.2f}x]'
      is_mis = r >= postseason_module.MISMATCH_RATIO
    focus = str(ev.get('id')) in active_ids
    t = Text()
    st_clr = (
      'bold bright_red'
      if state == 'in'
      else ('green' if state == 'post' else 'dim')
    )
    t.append(('▶ ' if focus else '  ') + f'{detail:<12} ', style=st_clr)
    m_txt = (
      f'{a_loc} {a_sc} @ {h_loc} {h_sc}'
      if state in ('in', 'post')
      else f'{a_loc} vs {h_loc}'
    )
    t.append(f'{m_txt:<32}', style='bold white' if focus else 'white')
    t.append(gap, style='bold red' if is_mis else 'dim')
    items.append(t)

  half = (len(items) + 1) // 2
  left_col = Group(*items[:half])
  right_col = Group(*items[half:]) if len(items) > half else Text('')
  return Panel(
    Columns([left_col, right_col], equal=True, expand=True),
    title='[bold]Live & Recent FBS Scoreboard[/bold]',
    border_style='dim',
  )


def _render_frame(
  fetcher: LiveEspnFetcher,
  repo_ctx: dict[str, dict[str, Any]],
  args: argparse.Namespace,
  last_pid: str | None,
  new_ts: float,
  term_width: int,
  term_height: int,
  cycle_offset: int,
) -> tuple[list[Any], str, str | None, float]:
  """Fetches fresh ESPN state and builds body renderables."""
  now = datetime.datetime.now().strftime('%H:%M:%S')
  date_filter = getattr(args, 'date', None)
  explicit_event = getattr(args, 'event', None)
  events = fetcher.get_scoreboard(date=date_filter)
  parts: list[Any] = []

  if explicit_event and not getattr(args, 'multi', False):
    summ = fetcher.get_summary(str(explicit_event))
    view, last_pid, new_ts = build_game_view(
      summ,
      repo_ctx,
      last_pid,
      new_ts,
      term_width=term_width,
      term_height=term_height,
      compact=False,
    )
    parts.append(view)
    active_ids = {str(explicit_event)}
  else:
    selected = select_events(
      events,
      repo_ctx=repo_ctx,
      event_id=explicit_event,
      team_query=getattr(args, 'team', None),
      conference=getattr(args, 'conference', None),
      cfp_only=bool(getattr(args, 'cfp', False)),
      ranked_only=bool(getattr(args, 'ranked', False)),
      multi=bool(getattr(args, 'multi', False)),
      max_games=int(getattr(args, 'max_games', MULTI_MAX_GAMES)),
      cycle_offset=cycle_offset,
    )
    active_ids = {str(e.get('id')) for e in selected}

    if not selected:
      parts.append(
        Panel(
          'No matching CFB games found for the selected filters. '
          'Try --list or omit filters.',
          border_style='red',
        )
      )
    elif len(selected) == 1 and not getattr(args, 'multi', False):
      summ = fetcher.get_summary(str(selected[0]['id']))
      view, last_pid, new_ts = build_game_view(
        summ,
        repo_ctx,
        last_pid,
        new_ts,
        term_width=term_width,
        term_height=term_height,
        compact=False,
      )
      parts.append(view)
    else:
      cards = []
      for ev in selected:
        try:
          summ = fetcher.get_summary(str(ev['id']))
          v, _, _ = build_game_view(
            summ,
            repo_ctx,
            None,
            0.0,
            term_width=term_width,
            term_height=term_height,
            compact=True,
          )
          cards.append(v)
        except requests.RequestException:
          continue
      if cards:
        parts.append(Columns(cards, equal=True, expand=True))

  if not getattr(args, 'no_ticker', False) and events:
    ticker_lim = (
      TICKER_MAX_GAMES_TIGHT
      if term_height <= TIGHT_TERM_HEIGHT
      else TICKER_MAX_GAMES
    )
    parts.append(
      build_ticker(events, repo_ctx, active_ids, max_games=ticker_lim)
    )

  return parts, now, last_pid, new_ts


def _compose(
  parts: list[Any],
  updated: str,
  interval: int,
  rem: int,
  season: int,
) -> Group:
  """Combines dashboard panels with a live-ticking header & countdown bar."""
  status = 'Polling ESPN...' if rem <= 0 else f'next poll in {rem}s'
  bar = Text(
    f' cfbmoney live ({season})  •  Updated {updated}  •  '
    f'{interval}s stream ({status})  •  Ctrl+C to quit',
    style='dim',
  )
  return Group(bar, *parts)


def run_live(args: argparse.Namespace) -> int:
  """Runs the live terminal dashboard from CLI arguments.

  Args:
    args (argparse.Namespace): Parsed CLI options (``season``, ``team``,
      ``event``, ``conference``, ``cfp``, ``ranked``, ``multi``,
      ``max_games``, ``cycle``, ``interval``, ``no_ticker``, ``once``).

  Returns:
    int: Process exit code (``0`` on clean exit).
  """
  console = Console()
  season = int(getattr(args, 'season', config.DEFAULT_SEASON))
  interval = max(
    MIN_INTERVAL_SEC, int(getattr(args, 'interval', DEFAULT_INTERVAL_SEC))
  )
  cycle_sec = int(getattr(args, 'cycle', 0) or 0)
  fetcher = LiveEspnFetcher(season=season)
  repo_ctx = load_repo_context(season)

  if getattr(args, 'list_games', False):
    events = fetcher.get_scoreboard(
      force=True, date=getattr(args, 'date', None)
    )
    filtered = filter_events(
      events,
      repo_ctx=repo_ctx,
      team_query=getattr(args, 'team', None),
      conference=getattr(args, 'conference', None),
      cfp_only=bool(getattr(args, 'cfp', False)),
      ranked_only=bool(getattr(args, 'ranked', False)),
    )
    if not filtered:
      console.print('[red]No matching CFB games found.[/red]')
      return 0
    console.print(build_games_list_table(filtered, repo_ctx))
    return 0

  cycle_offset = 0
  parts, updated, last_pid, new_ts = _render_frame(
    fetcher,
    repo_ctx,
    args,
    None,
    0.0,
    console.size.width,
    console.size.height,
    cycle_offset,
  )
  if getattr(args, 'once', False):
    console.print(_compose(parts, updated, interval, interval, season))
    return 0

  try:
    with Live(
      _compose(parts, updated, interval, interval, season),
      console=console,
      screen=True,
      refresh_per_second=2,
    ) as live:
      next_poll = time.monotonic() + interval
      next_cycle = (
        time.monotonic() + cycle_sec if cycle_sec > 0 else float('inf')
      )
      while True:
        now_m = time.monotonic()
        rem = max(0, int(round(next_poll - now_m)))
        live.update(_compose(parts, updated, interval, rem, season))
        if rem <= 0:
          if now_m >= next_cycle:
            cycle_offset += 1
            next_cycle = now_m + cycle_sec
          try:
            parts, updated, last_pid, new_ts = _render_frame(
              fetcher,
              repo_ctx,
              args,
              last_pid,
              new_ts,
              console.size.width,
              console.size.height,
              cycle_offset,
            )
          except requests.RequestException as exc:
            parts = [
              Panel(
                f'Temporary ESPN error ({exc}); retrying in {interval}s...',
                border_style='red',
              )
            ]
          next_poll = time.monotonic() + interval
          live.update(_compose(parts, updated, interval, interval, season))
        time.sleep(1.0)
  except KeyboardInterrupt:
    return 0
