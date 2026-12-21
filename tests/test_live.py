"""Synthetic offline unit tests for the live CFB broadcast console."""

from __future__ import annotations

from rich.console import Console

from cfbmoney import live


def _synthetic_events() -> list[dict]:
  return [
    {
      'id': '101',
      'date': '2026-12-20T00:30Z',
      'competitions': [
        {
          'status': {'type': {'state': 'in', 'shortDetail': '2:00 - 2nd'}},
          'notes': [{'headline': 'College Football Playoff First Round Game'}],
          'competitors': [
            {
              'homeAway': 'home',
              'score': '14',
              'curatedRank': {'current': 7},
              'team': {
                'id': '1',
                'location': 'Alpha',
                'displayName': 'Alpha Cats',
                'abbreviation': 'ALP',
              },
            },
            {
              'homeAway': 'away',
              'score': '10',
              'curatedRank': {'current': 10},
              'team': {
                'id': '2',
                'location': 'Beta',
                'displayName': 'Beta Dogs',
                'abbreviation': 'BET',
              },
            },
          ],
        }
      ],
    },
    {
      'id': '102',
      'date': '2026-12-20T01:00Z',
      'competitions': [
        {
          'status': {'type': {'state': 'in', 'shortDetail': '9:12 - 3rd'}},
          'notes': [{'headline': 'Holiday Bowl'}],
          'competitors': [
            {
              'homeAway': 'home',
              'score': '21',
              'curatedRank': {'current': 99},
              'team': {
                'id': '3',
                'location': 'Gamma',
                'displayName': 'Gamma Bears',
                'abbreviation': 'GAM',
              },
            },
            {
              'homeAway': 'away',
              'score': '17',
              'curatedRank': {'current': 99},
              'team': {
                'id': '4',
                'location': 'Delta',
                'displayName': 'Delta Owls',
                'abbreviation': 'DEL',
              },
            },
          ],
        }
      ],
    },
  ]


def _synthetic_summary() -> dict:
  return {
    'header': {
      'gameNote': 'College Football Playoff First Round Game',
      'competitions': [
        {
          'status': {'type': {'state': 'in', 'detail': '2:00 - 2nd Quarter'}},
          'competitors': [
            {
              'homeAway': 'home',
              'rank': 7,
              'score': '14',
              'record': [{'displayValue': '11-2'}],
              'linescores': [{'displayValue': '7'}, {'displayValue': '7'}],
              'team': {'id': '1', 'location': 'Alpha', 'abbreviation': 'ALP'},
            },
            {
              'homeAway': 'away',
              'rank': 10,
              'score': '10',
              'record': [{'displayValue': '10-3'}],
              'linescores': [{'displayValue': '3'}, {'displayValue': '7'}],
              'team': {'id': '2', 'location': 'Beta', 'abbreviation': 'BET'},
            },
          ],
        }
      ],
    },
    'gameInfo': {'venue': {'fullName': 'Test Stadium'}},
    'pickcenter': [
      {
        'details': 'ALP -6.5',
        'overUnder': 54.5,
        'homeTeamOdds': {'moneyLine': -240},
        'awayTeamOdds': {'moneyLine': 195},
      }
    ],
    'winprobability': [
      {'playId': 'p1', 'homeWinPercentage': 0.52},
      {'playId': 'p2', 'homeWinPercentage': 0.68},
      {'playId': 'p3', 'homeWinPercentage': 0.61},
      {'playId': 'p4', 'homeWinPercentage': 0.79},
    ],
    'scoringPlays': [
      {
        'period': {'number': 1},
        'clock': {'displayValue': '8:12'},
        'team': {'abbreviation': 'ALP'},
        'text': 'QB One 22 yd pass to WR One (TD)',
      }
    ],
    'boxscore': {
      'teams': [
        {
          'team': {'abbreviation': 'ALP'},
          'statistics': [
            {'name': 'totalYards', 'displayValue': '210'},
            {'name': 'netPassingYards', 'displayValue': '150'},
            {'name': 'completionAttempts', 'displayValue': '12/16'},
            {'name': 'rushingYards', 'displayValue': '60'},
            {'name': 'firstDowns', 'displayValue': '11'},
            {'name': 'thirdDownEff', 'displayValue': '4-7'},
            {'name': 'turnovers', 'displayValue': '0'},
            {'name': 'possessionTime', 'displayValue': '16:10'},
          ],
        },
        {
          'team': {'abbreviation': 'BET'},
          'statistics': [
            {'name': 'totalYards', 'displayValue': '175'},
            {'name': 'netPassingYards', 'displayValue': '110'},
            {'name': 'completionAttempts', 'displayValue': '9/18'},
            {'name': 'rushingYards', 'displayValue': '65'},
            {'name': 'firstDowns', 'displayValue': '9'},
            {'name': 'thirdDownEff', 'displayValue': '3-8'},
            {'name': 'turnovers', 'displayValue': '1'},
            {'name': 'possessionTime', 'displayValue': '11:50'},
          ],
        },
      ],
      'players': [
        {
          'team': {'abbreviation': 'ALP'},
          'statistics': [
            {
              'name': 'passing',
              'athletes': [
                {
                  'athlete': {'displayName': 'QB One'},
                  'stats': ['12/16', '150', '9.4', '2', '0'],
                }
              ],
            },
            {
              'name': 'defensive',
              'athletes': [
                {
                  'athlete': {'displayName': 'LB One'},
                  'stats': ['6', '4', '1.5', '2.0', '0', '1'],
                }
              ],
            },
          ],
        }
      ],
    },
    'drives': {
      'previous': [
        {
          'id': 'd1',
          'team': {'id': '1', 'abbreviation': 'ALP'},
          'displayResult': 'Touchdown',
          'description': '6 plays, 65 yards, 3:10',
          'plays': [
            {
              'id': 'p1',
              'period': {'number': 1},
              'clock': {'displayValue': '9:00'},
              'type': {'text': 'Rush'},
              'statYardage': 14,
              'text': 'RB One rush for 14 yards',
              'start': {'team': {'id': '1'}},
            },
            {
              'id': 'p2',
              'period': {'number': 1},
              'clock': {'displayValue': '8:12'},
              'type': {'text': 'Pass Reception'},
              'statYardage': 22,
              'scoringPlay': True,
              'text': 'QB One pass 22 yds for TD',
              'start': {'team': {'id': '1'}},
            },
          ],
        }
      ],
      'current': {
        'id': 'd2',
        'team': {'id': '1', 'abbreviation': 'ALP'},
        'description': '3 plays, 28 yards, 1:15',
        'start': {'yardsToEndzone': 65},
        'plays': [
          {
            'id': 'p3',
            'period': {'number': 2},
            'clock': {'displayValue': '2:30'},
            'type': {'text': 'Rush'},
            'statYardage': 8,
            'text': 'RB One rush 8 yds',
            'start': {
              'team': {'id': '1'},
              'down': 1,
              'distance': 10,
              'yardsToEndzone': 45,
            },
          },
          {
            'id': 'p4',
            'period': {'number': 2},
            'clock': {'displayValue': '2:00'},
            'type': {'text': 'Pass Reception'},
            'statYardage': 20,
            'text': 'QB One pass 20 yds to WR One',
            'start': {
              'team': {'id': '1'},
              'down': 2,
              'distance': 2,
              'yardsToEndzone': 37,
            },
            'end': {
              'team': {'id': '1'},
              'down': 1,
              'distance': 10,
              'yardsToEndzone': 17,
              'downDistanceText': '1st & 10 at BET 17',
            },
          },
        ],
      },
    },
  }


def test_odds_and_passer_rating_helpers():
  assert round(live.moneyline_to_prob(-300), 2) == 0.75
  assert round(live.moneyline_to_prob(300), 2) == 0.25
  assert live.moneyline_to_prob(0) is None
  rtg = live.ncaa_passer_rating(12, 16, 150, 2, 0)
  assert rtg is not None and 190.0 < rtg < 200.0
  assert live.ncaa_passer_rating(0, 0, 0, 0, 0) is None


def test_select_events_filters_and_multi_mode():
  events = _synthetic_events()
  ctx = {
    'Alpha': {'conference': 'ACC'},
    'Beta': {'conference': 'Big 12'},
    'Gamma': {'conference': 'SEC'},
    'Delta': {'conference': 'Big Ten'},
  }
  assert [e['id'] for e in live.select_events(events, team_query='gamma')] == [
    '102'
  ]
  assert [e['id'] for e in live.select_events(events, cfp_only=True)] == ['101']
  assert [e['id'] for e in live.select_events(events, ranked_only=True)] == [
    '101'
  ]
  assert [
    e['id'] for e in live.select_events(events, repo_ctx=ctx, conference='sec')
  ] == ['102']
  assert live.select_events(events, team_query='nonexistent') == []
  assert live.select_events(events, repo_ctx=ctx, conference='mac') == []
  assert len(live.select_events(events, multi=True)) == 2
  assert [e['id'] for e in live.select_events(events, cycle_offset=1)] == [
    '102'
  ]


def test_exact_team_match_and_games_list_table():
  events = _synthetic_events()
  # Add a completed game whose name is a prefix of another team to verify
  # exact match priority over partial match.
  events.append(
    {
      'id': '103',
      'date': '2026-12-20T00:00Z',
      'competitions': [
        {
          'status': {'type': {'state': 'post', 'shortDetail': 'Final'}},
          'notes': [{'headline': 'Test Bowl'}],
          'competitors': [
            {
              'homeAway': 'home',
              'score': '28',
              'team': {
                'id': '5',
                'location': 'Beta Tech',
                'displayName': 'Beta Tech Engineers',
                'abbreviation': 'BT',
              },
            },
            {
              'homeAway': 'away',
              'score': '14',
              'team': {
                'id': '6',
                'location': 'Omega',
                'displayName': 'Omega Hawks',
                'abbreviation': 'OMG',
              },
            },
          ],
        }
      ],
    }
  )
  assert [e['id'] for e in live.select_events(events, team_query='Beta')] == [
    '101'
  ]
  assert [
    e['id'] for e in live.select_events(events, team_query='Beta Tech')
  ] == ['103']

  console = Console(width=120, record=True)
  tbl = live.build_games_list_table(
    events, {'Alpha': {'spend': 88e6}, 'Beta': {'spend': 40e6}}
  )
  console.print(tbl)
  out = console.export_text()
  assert '101' in out
  assert '2.20x' in out
  assert 'Holiday Bowl' in out


def test_cli_live_argument_parsing():
  from cfbmoney import cli

  parser = cli.build_parser()
  args = parser.parse_args(
    [
      '--season',
      '2026',
      'live',
      '--team',
      'Alpha',
      '--conference',
      'SEC',
      '--date',
      '20261219',
      '--ranked',
      '--multi',
      '--cycle',
      '30',
      '--interval',
      '5',
      '--list',
    ]
  )
  assert args.command == 'live'
  assert args.team == 'Alpha'
  assert args.conference == 'SEC'
  assert args.date == '20261219'
  assert args.ranked is True
  assert args.multi is True
  assert args.cycle == 30
  assert args.list_games is True


def test_braille_plots_wpa_and_full_view_render():
  summary = _synthetic_summary()
  plays, swings = live.collect_plays_and_wpa(summary, '1', 'ALP', 'BET')
  assert len(plays) == 4
  assert swings[0]['id'] == 'p4'
  assert round(swings[0]['dwp_home'], 1) == 18.0

  wp_lines = live.braille_winprob_plot(
    summary['winprobability'], 'ALP', 'BET', vegas_home_wp=0.70, cols=32
  )
  assert len(wp_lines) == live.WP_PLOT_ROWS + 2
  yds_lines = live.braille_yards_plot(plays, '1', 'ALP', 'BET', cols=32)
  assert len(yds_lines) == live.YARDS_PLOT_ROWS + 1

  field_lines = live.stadium_field_graphic(summary, '1', 'ALP', 'BET', width=50)
  assert any('RED ZONE' in line.plain for line in field_lines)

  ctx = {
    'Alpha': {
      'spend': 88e6,
      'budget_rank': 3.0,
      'recruiting': 3.5e6,
      'coach_pay': 8.0e6,
      'margin': 21.0,
      'enroll': 12_000.0,
      'sector': 'Private',
      'picks_3yr': 20,
      'first_round_3yr': 4,
      'drama': [],
    },
    'Beta': {
      'spend': 39e6,
      'budget_rank': 50.0,
      'recruiting': 2.0e6,
      'coach_pay': 5.0e6,
      'margin': 13.0,
      'enroll': 30_000.0,
      'sector': 'Public',
      'picks_3yr': 13,
      'first_round_3yr': 1,
      'drama': ['QB cleared via TRO'],
    },
  }
  console = Console(width=160, record=True)
  view, latest_pid, _ = live.build_game_view(summary, ctx, term_width=160)
  ticker = live.build_ticker(_synthetic_events(), ctx, {'101'})
  console.print(view)
  console.print(ticker)
  rendered = console.export_text()
  assert latest_pid == 'p4'
  assert '2.26x' in rendered
  assert '2x+ BUDGET MISMATCH' in rendered
  assert 'QB cleared via TRO' in rendered
  assert 'Biggest Momentum Swings' in rendered

  # Tight terminal height renders without error and scales down cleanly.
  tight_view, _, _ = live.build_game_view(
    summary, ctx, term_width=160, term_height=58
  )
  tight_console = Console(width=160, record=True)
  tight_console.print(tight_view)
  assert len(tight_console.export_text().splitlines()) < len(
    rendered.splitlines()
  )
