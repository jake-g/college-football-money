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
