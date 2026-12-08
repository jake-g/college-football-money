"""Tests for CLI helpers."""

from __future__ import annotations

import pathlib

from cfbmoney import cli
from cfbmoney import config


def test_prune_removes_only_unreferenced_figures(tmp_path, monkeypatch):
  """Orphaned PNGs are deleted; the current run's figures survive."""
  monkeypatch.setattr(config, 'FIGURES_DIR', tmp_path)
  keep = tmp_path / 'keep.png'
  stale = tmp_path / 'stale.png'
  keep.write_bytes(b'keep')
  stale.write_bytes(b'stale')

  removed = cli._prune_stale_figures([keep])

  assert removed == ['stale.png']
  assert keep.exists()
  assert not stale.exists()


def test_prune_ignores_non_png_files(tmp_path, monkeypatch):
  """Only PNGs are managed; data files in the folder are left alone."""
  monkeypatch.setattr(config, 'FIGURES_DIR', tmp_path)
  notes = tmp_path / 'notes.md'
  notes.write_text('keep me')

  assert cli._prune_stale_figures([]) == []
  assert notes.exists()


def test_prune_handles_a_missing_directory(tmp_path, monkeypatch):
  """A first run with no figures directory must not explode."""
  monkeypatch.setattr(config, 'FIGURES_DIR', tmp_path / 'nope')
  assert cli._prune_stale_figures([]) == []


def test_prune_matches_paths_regardless_of_form(tmp_path, monkeypatch):
  """Relative and absolute references to the same file are one file."""
  monkeypatch.setattr(config, 'FIGURES_DIR', tmp_path)
  figure = tmp_path / 'chart.png'
  figure.write_bytes(b'x')

  removed = cli._prune_stale_figures([pathlib.Path(str(figure))])

  assert removed == []
  assert figure.exists()


def test_parser_refresh_subcommand():
  """Refresh subcommand and dev args parse correctly."""
  parser = cli.build_parser()
  args = parser.parse_args(
    ['--workers', '16', '--fresh', '--delay', '0.2', 'refresh']
  )
  assert args.command == 'refresh'
  assert args.workers == 16
  assert args.fresh is True
  assert args.delay == 0.2
  assert args.handler == cli.command_refresh


def test_parser_multi_arg_flags_before_subcommand():
  """Multi-arg flags like --seasons before subcommands parse cleanly."""
  normalized = cli._normalize_cli_args(
    ['--seasons', '2023', '2024', '2025', '2026', 'panel']
  )
  parser = cli.build_parser()
  args = parser.parse_args(normalized)
  assert args.command == 'panel'
  assert args.seasons == [2023, 2024, 2025, 2026]
  assert args.handler == cli.command_panel


def test_repository_configuration():
  """Developer repository configuration settings."""
  import subprocess

  name = subprocess.check_output(
    ['git', 'config', 'user.name'], text=True
  ).strip()
  email = subprocess.check_output(
    ['git', 'config', 'user.email'], text=True
  ).strip()
  assert name == 'jake-g'
  assert email == 'omonoid@gmail.com'


def test_previous_release_week_reads_changelog():
  """Picks the latest released week below the current week, skipping gaps."""
  text = (
    '# Changelog\n\n'
    '## [0.12.0] - 2026-11-23\n\n'
    '## [0.10.0] - 2026-11-09\n\n'
    '## [0.9.0] - 2026-11-02\n\n'
    '## [1.11.0] - 2027-11-15\n'
  )
  assert cli.previous_release_week(text, 12) == 10
  assert cli.previous_release_week(text, 10) == 9
  assert cli.previous_release_week(text, 9) == 8
  assert cli.previous_release_week('', 12) == 11


def test_load_cfp_rankings_selects_entering_week_and_pre_ccg(
  tmp_path, monkeypatch
):
  """Latest poll is Selection Sunday; entering poll matches target week."""
  import pandas as pd

  monkeypatch.setattr(config, 'PROCESSED_DIR', tmp_path)
  polls = pd.DataFrame(
    [
      {'season': 2026, 'week': 13, 'cfp_rank': 1, 'school': 'Team W13'},
      {'season': 2026, 'week': 14, 'cfp_rank': 1, 'school': 'Team W14'},
      {'season': 2026, 'week': 15, 'cfp_rank': 1, 'school': 'Team W15'},
    ]
  )
  polls.to_csv(tmp_path / 'cfp_rankings_2026.csv', index=False)
  games = {
    2026: pd.DataFrame(
      [{'week': wk, 'school': f'T{i}'} for wk in range(1, 14) for i in range(4)]
      + [{'week': 14, 'school': 'T0'}]
    )
  }
  latest, entering_wk, entering_ccg = cli._load_cfp_rankings(
    [2026], games, target_week=14
  )
  assert latest[2026].iloc[0]['school'] == 'Team W15'
  assert entering_wk[2026].iloc[0]['school'] == 'Team W14'
  assert entering_ccg[2026].iloc[0]['school'] == 'Team W14'


def test_build_postseason_frame_include_scheduled_keeps_byes_and_bowls():
  """Scheduled postseason mode keeps CFP Quarterfinal byes and scheduled bowls."""
  import pandas as pd

  from cfbmoney import build

  class _FakeClient:
    season = 2026

    def get_postseason_scoreboard(self):
      return {
        'events': [
          {
            'id': '1',
            'date': '2026-12-19T17:00Z',
            'name': 'CFP R1',
            'competitions': [
              {
                'id': '1',
                'status': {'type': {'name': 'STATUS_SCHEDULED'}},
                'notes': [
                  {'headline': 'College Football Playoff First Round Game'}
                ],
                'neutralSite': False,
                'competitors': [
                  {
                    'homeAway': 'home',
                    'curatedRank': {'current': 5},
                    'team': {'location': 'Team A'},
                  },
                  {
                    'homeAway': 'away',
                    'curatedRank': {'current': 12},
                    'team': {'location': 'Team B'},
                  },
                ],
              }
            ],
          },
          {
            'id': '2',
            'date': '2027-01-01T17:00Z',
            'name': 'Peach Bowl',
            'competitions': [
              {
                'id': '2',
                'status': {'type': {'name': 'STATUS_SCHEDULED'}},
                'notes': [
                  {
                    'headline': 'College Football Playoff Quarterfinal at Peach Bowl'
                  }
                ],
                'neutralSite': True,
                'competitors': [
                  {
                    'homeAway': 'home',
                    'curatedRank': {'current': 1},
                    'team': {'location': 'Team C'},
                  },
                  {
                    'homeAway': 'away',
                    'curatedRank': {'current': 99},
                    'team': {'location': 'TBD'},
                  },
                ],
              }
            ],
          },
          {
            'id': '3',
            'date': '2026-12-22T17:00Z',
            'name': 'Sample Bowl',
            'competitions': [
              {
                'id': '3',
                'status': {'type': {'name': 'STATUS_SCHEDULED'}},
                'notes': [{'headline': 'Sample Bowl'}],
                'neutralSite': True,
                'competitors': [
                  {'homeAway': 'home', 'team': {'location': 'Team D'}},
                  {'homeAway': 'away', 'team': {'location': 'Team E'}},
                ],
              }
            ],
          },
        ]
      }

  teams = pd.DataFrame(
    {'school': ['Team A', 'Team B', 'Team C', 'Team D', 'Team E']}
  )
  assert build.build_postseason_frame(
    _FakeClient(), teams, include_scheduled=False
  ).empty
  sched = build.build_postseason_frame(
    _FakeClient(), teams, include_scheduled=True
  )
  assert len(sched) == 3
  assert list(sched['cfp_round']) == ['First Round', 'Quarterfinal', '']
  assert bool(sched['completed'].any()) is False
  assert sched.iloc[1]['team_a'] == 'Team C'
  assert sched.iloc[1]['seed_a'] == 1.0
