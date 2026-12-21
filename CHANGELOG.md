# Changelog

All notable changes to this project are documented here. Versions use
`X.Y.Z` where `X = 0` for the 2026–27 season, `Y` is the official CFB
season week (`0` for preseason, `2`–`15` for Weeks 2–15), and `Z` is used
for small point fixes (`0` otherwise). Weeks with no release are skipped.

## [0.15.0] - 2026-12-20

### Added
- **Live terminal broadcast console (`src/cfbmoney/live.py`, `cfbmoney live`,
  `make live*`)**: general-purpose near-realtime (5s polling) Rich TUI for any
  regular-season, bowl, or CFP game, featuring a responsive 100-yard ASCII
  field, 2D Unicode Braille Win Probability and Cumulative Yards plots,
  per-play `ΔWP` / Top 4 Momentum Swings, Box Score tug-of-war bars, NCAA
  passer ratings, color-coded Drive Timeline, Money-vs-Wins overlay, and
  multi-game (`--multi`, `--cycle`, `--team`, `--conference`, `--cfp`,
  `--ranked`, `--date`, `--event`, `--list`, `--once`) modes.
- **Reusable NFL Draft fetcher (`src/cfbmoney/sources/draft.py`, `cfbmoney draft`,
  `make draft`)**: downloads and aggregates open-source `nflverse` NFL Draft
  picks (2018–2026, zero API key) with verified PFR-to-ESPN college crosswalk
  matching 134 FBS programs into `data/finance/nfl_draft_picks.csv`.
- **Reusable ESPN live news intel tracker (`espn.get_news`,
  `src/cfbmoney/sources/news.py`, `cfbmoney news`, `make news`)**: fetches
  live ESPN CFB news, tags matched FBS schools and classifies articles into
  coaching, portal/QB, playoff/bowl, NIL/governance, and NFL Draft topics,
  accumulating a deduplicated archive in `data/processed/news_intel_2026.csv`.
- **Multi-dimensional analysis module (`src/cfbmoney/dimensions.py`)** plus
  three signature figures and processed CSVs:
  - **NFL Draft pipeline and post-draft reload**
    (`nfl_draft_pipeline_2026.csv`, `reports/figures/nfl_draft_vs_money.png`):
    spending correlates `r = +0.77` with 3-year NFL Draft capital; same-roster
    next-April draft output tracks margin at `r = +0.56` (`t = +8.8`,
    `p < 0.01`), explains the repeatable budget residual (`r = +0.39`,
    `p < 0.01`), and after losing 5+ April draft picks top-fifth budgets move
    `-0.8 pts/g` vs `-9.8 pts/g` for the rest of FBS (suggestive, `p = 0.07`).
  - **University scale and public vs private economics**
    (`institutional_profile_2026.csv`,
    `reports/figures/university_dimensions.png`): extracts federal EADA
    undergraduate enrollment (`EFTotalCount`), student aid, and athlete counts;
    shows enrollment works through budget (`r = +0.50` with spending,
    `t = -1.6`, `p = 0.11` once budget is controlled), 18 private schools
    spend `$41.7M` median on 8,876 undergrads (led by `#3` Notre Dame, `#7`
    Miami and `#4` Wake Forest at 5,413 undergrads), and Power 4 public
    flagships book a `+$28.9M` median football surplus (`18.5%` balanced) vs
    `+$4.8M` for Power 4 privates (`42.9%` balanced) and `$0.0M` for G6.
  - **Grand multivariate variance accounting**
    (`variance_decomposition_2026.csv`,
    `reports/figures/what_explains_winning.png`): tests 7 dimensions on one
    complete-case `2024–25` sample (`n = 260`), separating Preseason inputs
    (`36.7% R²`, where only budget and prior-season margin hold independent
    signal) from Full-season play (`74.2% R²` after adding QB passer rating
    `β = +0.51` and schedule strength `β = -0.35`, leaving `25.8%` to defense,
    turnovers, injuries and game-day noise).
- **Live 2026 postseason tracker and off-field drama dataset**
  (`postseason.live_postseason_tracker`, `data/finance/postseason_drama_2026.csv`):
  logs all four completed 2026 CFP First-Round results (`#5 Texas 44-18
  #12 Boise State` `2.73x`, `#7 Miami 35-33 2OT #10 Texas Tech` `2.22x`,
  `#8 BYU 31-21 #9 Indiana` `1.13x`, `#11 Iowa 25-24 #6 Tennessee` `1.20x` —
  `2-2` richer overall, `5-0` all-time in `2x+` CFP mismatches), all four
  locked CFP Quarterfinals (`Dec 30 – Jan 1` Eastern dates, `1.81x` median
  gap, with two lower-seeded winners outspending bye teams: Fiesta Bowl
  `#2 Utah` vs `#7 Miami` `2.13x` and Rose Bowl `#4 Wake Forest` under interim
  HC vs `#5 Texas` `1.79x`, plus Peach Bowl `#1 Georgia` vs `#8 BYU` `1.60x`
  and Cotton Bowl `#3 Notre Dame` vs `#11 Iowa` `1.83x`), 5 completed
  opening-wave bowls (`5-0` richer so far) plus live status tracking in the
  biggest bowl-mismatch watchlist, and curated Dec 2026 QB/portal/legal/
  governance developments (Wake Forest–Michigan Dickert Zoom fallout & Matt
  Entz hire, Texas Tech QB Thomas Castellanos TRO after CFP forfeit threat,
  Ohio State & Michigan bowl declines since 1967, major bowl QB opt-outs/
  portal exits, CSC `$21.58M` 2026–27 rev-share cap, and Congressional passage
  of the Protect College Sports Act — Senate `71-27` Dec 20, House `218-205`
  Dec 15 — capping coach buyouts at one year of salary and codifying a 5-year /
  1-transfer framework).

### Changed
- **Coaching carousel expanded to 22 Fall/December 2026 moves**
  (`data/finance/coaching_changes_2026.csv`): added Michigan hiring Jake
  Dickert (`6-yr ~$64M`), Wake Forest losing Dickert mid-CFP and hiring Matt
  Entz (Dec 19), Fresno State losing Entz, Louisiana Tech losing Sonny Cumbie
  to New Mexico and promoting Luke Olson, Western Michigan hiring Brian Kelly,
  FAU hiring Shannon Dawson, plus all 7 G6 hires (Brent Vigen, Bobby Petrino,
  Donté Williams, Matt Powledge, Colby Carthel, Philip Vigil, Tim Tyrrell).
- **Updated `nil_revshare_2026.csv`** to the official CSC `$21.58M` 2026–27
  revenue-sharing cap and added Congressional passage of the Protect College
  Sports Act (Senate `71-27` Dec 20, House `218-205` Dec 15) to Part 6.
- **Upgraded `cfp_bracket_2026.png`, `postseason_money_edge.png`, and
  `cfp_rounds_and_bowl_parity.png`** with all four completed First-Round
  results and `2023–26` completed postseason counts (`108` bowls, `12` CFP
  First Round, `29` total CFP).
- **Fixed US Eastern calendar dates for prime-time bowls/CFP** (eliminating UTC
  midnight day shifts on Fiesta Bowl `Dec 30` and Rose Bowl `Jan 1`), removed
  duplicate `week 15 (week 15)` alignment wording, added Wake Forest (`5,413`
  undergrads) to the small-campus spenders table, and made `cfbmoney live`
  height-aware with a top countdown bar.
- **`cfbmoney money` defaults to keeping all NCAA divisions** (added optional
  `--fbs-only`) so newly promoted FBS schools (Delaware, Missouri State, North
  Dakota State, Sacramento State, James Madison, Kennesaw State) always retain
  their federal EADA match on refresh (`135 of 138` matched).
- Week 15 regular/Army-Navy (`1,677 of 1,677` completed), live postseason
  (9 of 44 final, all 4 CFP First-Round games final), EADA institutional
  fields, NFL Draft CSV, news intel (72 articles), 18 figures, report, and
  README regenerated (`165 passed`).

## [0.14.1] - 2026-12-07

### Added
- **Preseason forecast vs 2026 reality chart** (`plots.forecast_surprises_chart`,
  `reports/figures/forecast_surprises_2026.png`): scatters preseason expected
  margin against actual 2026 FBS point margin (`r = +0.58`, `n = 133`),
  highlighting the 12-team CFP field and 15 fired/resigned coaches.
- **CFP round funnel and 2026 bowl parity chart**
  (`postseason.matchup_budget_ratios`, `plots.cfp_rounds_and_bowl_parity_chart`,
  `reports/figures/cfp_rounds_and_bowl_parity.png`): pairs the shrinking
  2023–25 CFP richer-team win rate (`87.5%` -> `0.0%`) and median budget gap
  (`1.61x` -> `1.05x`) against 2026 matchup budget-ratio distributions across
  non-conference FBS (`2.06x`, `51% >= 2x`), CFP First Round (`1.71x`,
  `50% >= 2x`), non-playoff bowls (`1.33x`, `15% >= 2x`), and conference play
  (`1.24x`, `5% >= 2x`).

### Changed
- **End-of-season report polish and de-duplication** (`src/cfbmoney/report.py`):
  - Retires the degenerate `Projected final r` scorecard row and collapses the
    11-column weekly forecast tracking table into a single wrap-up bullet once
    `week > regular_weeks`.
  - Retires the `One-loss teams from the richest fifth` scorecard row and
    one-loss dropout bullet once the actual 12-team CFP bracket is locked
    (`1 of 2` active headline tests suggestive).
  - Eliminates duplicate Week 14 ranked-upset summary bullet and 1-row
    sub-table when all ranked upsets are already covered by completed
    championship games and fresh 2x budget-mismatch upsets.
  - Consolidates the two overlapping 2023–26 CFP poll and bracket tables in
    Part 1 into one unified multi-season table.
  - Normalizes `-0.0` formatting to `+0.0` (`report._fmt_signed`) and switches
    Pythagorean luck prose to next-season framing once `week > regular_weeks`.
- **Scatter label leader-line avoidance** (`plots._pick_label_offset`):
  penalizes leader lines that cross neighboring data points so point callouts
  never slice across another team's marker.

### Removed
- Redundant `reports/figures/schedule_split.png` chart (the underlying
  `data/processed/schedule_split.csv` table and report section remain; its
  non-conference vs conference visual contrast is now carried by
  `postseason_money_edge.png` and `cfp_rounds_and_bowl_parity.png`).

## [0.14.0] - 2026-12-07

### Added
- **2026 12-team CFP bracket and First-Round matchup economics**
  (`postseason.cfp_bracket_analysis`, `plots.cfp_bracket_chart`,
  `data/processed/cfp_bracket_2026.csv`, `reports/figures/cfp_bracket_2026.png`):
  tracks the actual 12-team CFP bracket against Final Selection Sunday Top 12
  polls across 2024–26, showing how automatic bids broke the committee's
  budget wall (unranked Pac-12 champion Boise State at `$25.8M` displaced
  `#12 USC` at `$74.0M`, dropping the 2026 bracket median to `$50.6M` and
  6 of 12 from the richest fifth — the cheapest 12-team field yet). Compares
  bye seeds (`$56.3M` median) against `#5–#8` campus hosts (`$65.8M`) and
  `#9–#12` visitors (`$45.0M`), and charts all four Dec 19–20 First-Round
  campus matchups (`#5 Texas vs #12 Boise State` `2.73x`, `#7 Miami vs #10
  Texas Tech` `2.22x`, `#6 Tennessee vs #11 Iowa` `1.20x`, `#8 BYU vs #9
  Indiana` `1.13x`).
- **CFP round-by-round breakdown and 2x+ bowl mismatch collapse**
  (`postseason.cfp_round_breakdown`, extended `postseason.postseason_money_edge`):
  demonstrates a clear collapse of `2x+` budget mismatches in non-playoff
  bowls (`48.0%`, 12 of 25, binomial `p = 1.00`) against `83.5%` (348 of 417)
  in the regular season (Fisher exact `p < 0.01`), contrasted with `87.5%`
  (7 of 8) in CFP First-Round campus games, `62.5%` in Quarterfinals,
  `66.7%` in Semifinals, and `0.0%` (0 of 3, `1.05x` median gap) in
  National Championships.
- **2026 bowl selection audit and mismatch watchlist**
  (`build.build_postseason_frame(..., include_scheduled=True)`,
  `postseason.bowl_selection_audit`, `data/processed/postseason_2026.csv`,
  `data/processed/bowl_mismatches_2026.csv`): resolves the 88-eligible-for-84
  postseason lock (naming the 4 eligible programs absent: Ohio State `$92.4M`
  and Michigan `$61.7M` opt-outs, plus South Florida `$33.4M` and UAB `$13.2M`
  left out of American tie-ins) and profiles the 34 priced 2026 non-playoff
  bowls (`1.33x` median gap, only 5 of 34 crossing `2x`).
- **Completed Conference Championship Weekend results**
  (upgraded `postseason.championship_weekend` and report table): logs all 10
  Week 14 title-game scores and outcomes — richer finalists went `6–4`
  (`60.0%`, `2–2` in Power 4, 6 one-score games; pooled `24 of 37`, `64.9%`
  across 2023–26), headlined by `#7 Wake Forest` (`$39.4M`) upsetting
  `#6 Miami` (`$88.1M`, `2.24x`) 34–31.

### Changed
- **Coaching carousel update** (`data/finance/coaching_changes_2026.csv`):
  added Michigan firing Kyle Whittingham on Dec 6 (`~$24.75M` buyout) and
  UTSA hiring Zach Kittley away from Florida Atlantic on Dec 6, bringing the
  Fall 2026 tally to 19 moves (8 Power 4 firings totaling `~$148.6M`, 7 G6
  departures, 4 poached coaches; 14 of 15 dismissed coaches finished below
  their budget line and all 11 public fired coaches sit below the coach-pay
  trend line).
- **Upgraded `postseason_money_edge.png` and `coaching_carousel_2026.png`**:
  added CFP First Round and 2x+ regular-season vs bowl mismatch bars to the
  September-to-December waterfall, added an unranked CFP auto-bid star marker
  for Boise State on the budget wall, tightened scatter label caps, clarified
  `"public fired coaches"` in the carousel title, and moved the carousel
  chart directly under the coaching carousel subsection.
- **Data-driven prose hygiene** (`src/cfbmoney/report.py`): replaced
  hardcoded directional verdicts and school-specific notes (Colorado State
  for-cause, Indiana 2025 CFP, Zero-G6 assumption, mid-range Top 12 grammar)
  with computed text.
- Week 14 datasets (1,675 of 1,677 regular/CCG team-games completed; 135 of
  138 teams matched; Selection Sunday CFP rankings across 2023–26; 44
  scheduled 2026 postseason games), figures, report, and README regenerated.

### Fixed
- **Final Selection Sunday CFP poll fetching and entering-week alignment**
  (`cli.command_fetch`, `cli._load_cfp_rankings`): now fetches `reg_end + 2`
  across 2023–26 and matches ranked upsets to the exact poll *entering* the
  completed week (fixing a Week 14 bug that read Week 13's stale poll and
  falsely flagged `#11 Indiana` over `#14 UCLA` as a ranked upset).
- **`cfp_budget_wall` poll-week record alignment**: cuts team records at
  `poll_week - 1` so Final Selection Sunday polls include Championship
  Weekend games (`13-0` Utah, `12-1` Georgia/Wake Forest, `11-2` G6 champs).
- **Post-regular-season header, alignment note and bowl surplus**: replaced
  `through week 14 of 13` with `through championship week (week 14; 13-week
  regular season)`, updated `_header_caution` and `_alignment_note` for
  post-regular-season weeks, and cleared the stale `(+1 pending)` Navy count
  once all 84 postseason slots were filled.

## [0.13.0] - 2026-12-03

### Added
- **Postseason and playoff module** (`src/cfbmoney/postseason.py`) plus live
  ESPN CFP rankings (`espn.get_cfp_rankings`, `build.build_cfp_rankings_frame`,
  `data/processed/cfp_rankings_2023..2026.csv`) and historical bowl/playoff
  game pulls (`espn.get_postseason_scoreboard`, `build.build_postseason_frame`,
  `data/processed/postseason_2023..2025.csv`).
- **CFP budget wall and championship weekend**
  (`postseason.cfp_budget_profile`, `postseason.cfp_budget_wall`,
  `postseason.championship_weekend`, `data/processed/championship_games_2026.csv`):
  compares 2023–26 penultimate CFP Top 12 budgets (2026 is the cheapest at
  `$56.1M` median, yet 0 G6 teams made the Top 25 while 6 with `<=2` losses
  went unranked), tests the league-level budget wall (`t = +11.8`, `p < 0.01`
  overall; `p = 0.82` inside Power 4 + Notre Dame), and previews all 10
  championship games against the `66.7%` (18/27) historical richer-finalist
  win rate.
- **Bowls versus playoffs** (`postseason.postseason_money_edge`,
  `postseason.bowl_extremes`, `plots.postseason_money_edge_chart`): shows
  non-playoff bowls are a coin flip for money (`52.4%` across 103 games in
  2023–25, binomial `p = 0.69`) versus `64.0%` (16/25) in CFP games, plus the
  2026 bowl surplus (88 eligible FBS teams, +1 pending, for 84 spots) and
  richest-out / cheapest-in extremes.
- **2026 coaching carousel and buyouts** (`data/finance/coaching_changes_2026.csv`,
  `postseason.coaching_carousel_analysis`, `plots.coaching_carousel_chart`,
  `data/processed/coaching_carousel_2026.csv`): tracks 17 Fall 2026 moves (7
  Power 4 firings totaling `~$123.8M` in buyouts, 7 G6 departures, 3 G6
  coaches poached to Power 4); dismissed coaches ran a median `-8.0 pts/g`
  behind forecast (`p < 0.01`) with 13 of 14 finishing below their budget line.
- **Rivalry Week ranked upsets** (`postseason.rivalry_week_upsets`): surfaces
  Week 13 CFP-ranked upsets alongside both budgets (3 of 4 won by the richer
  program; zero 2x budget mismatches).
- **Transfer portal update**: documents the NCAA's elimination of the December
  window in favor of a single 10-day winter portal window (Jan 4–13, 2027) and
  the in-person advance scouting ban.

### Changed
- **Refreshed 2026 head coach pay** (`data/finance/coach_pay_2026.csv`):
  expanded from stale n = 52 (92% P4) to Dec 2026 USA TODAY and FOIA coverage
  (138 rows, 101 verified public salaries, 99 matched to EADA, 53% P4).
  `r(log coach pay, margin)` moved from `+0.24` to `+0.44` (`p < 0.01`), still
  collinear with total budget (`r = 0.95`, added `t = +1.9`).
- **Report and chart pruning**: removed the confounded raw time-zone bucket
  table from the travel section, trimmed top-programs (20 to 15) and upsets
  (8 to 6) reference tables, auto-collapsed identical completed/final columns
  in the bowl-eligibility table once the regular season finishes, and gave
  `attendance_vs_spending_2026.png` extra top breathing room.
- Week 13 datasets (regular season complete, 135 of 138 teams matched),
  figures, report, and README regenerated.

### Fixed
- **NCAA one-FCS-win bowl rule** (`trends.MAX_COUNTABLE_FCS_WINS = 1`,
  `trends.countable_bowl_wins`): caps countable FCS wins at one when computing
  bowl eligibility, removing 6-6 UMass (two FCS wins) and historical two-FCS-win
  6-win seasons from eligible counts.
- `build._competitor_score` now parses string scores returned by ESPN's
  scoreboard endpoints.

### Removed
- Pruned four redundant or confounded figures (`revenue_vs_spending_point_margin_per_game_2026.png`,
  `relative_spend_by_season.png`, `realignment_money_vs_margin.png`,
  `travel_timezone_penalty.png`) in favor of `postseason_money_edge.png` and
  `coaching_carousel_2026.png`.

## [0.12.0] - 2026-11-23

### Added
- **Games-played alignment** (`trends.regular_season_weeks`,
  `trends.season_clock`, `trends.matched_weeks`, `trends.week_cut`): seasons
  are now matched on games played per team rather than raw week number. Because
  2024 and 2025 had an extra bye week, Week 12 of 2026 (~11.0 games/team) is
  compared with Week 12 of 2023 and Week 13 of 2024–25; `week_by_week.csv`
  gains `games_per_team` and `regular_season`, and `season_trajectory.png`
  plots against games played per team.
- **Release-over-release scorecard** (`trends.scorecard`,
  `cli.previous_release_week`, `data/processed/scorecard.csv`): opens the
  Summary by replaying the headline metrics at the previous released report
  (Week 10) and now under one method, with computed verdicts (`held`,
  `weakening`, `steady`, `within noise`).
- **Bowl-eligibility race** (`trends.eligibility_race`, expanded
  `trends.tier_eligibility`, `data/processed/bowl_eligibility.csv`): tracks
  eligible teams (82 of 135), teams one win short with a game left (15),
  historical conversion rate (41.7%, n = 60), and per-tier Fisher exact tests
  with Bonferroni correction.
- **Half-season luck persistence** (`gameday.luck_persistence`): tests
  first-half against second-half Pythagorean luck across completed seasons
  (r = +0.04, p = 0.45, n = 403), grounding the regression-to-scoring claim.
- **Unified test suite & evidence grades** (`config.P_CLEAR = 0.01`,
  `config.P_SUGGESTIVE = 0.10`, `analyze.pooled_correlation`,
  `trends.conf_rate_test`, `trends.contender_share_test`,
  `trends.late_edge_test`, `travel.long_haul_movers`, `travel.road_gap_test`,
  `insights.tier_shape`): replaces bare `0.05` cut-offs and fixed percentage
  bands with Fisher exact, Fisher-z pooled, and one-sample t-tests.

### Changed
- **Report conciseness pass**: tightened prose by ~21% (3,806 to 3,022
  non-table words) while adding the new sections; removed redundant numbers
  from summary bullets, hid the tautological contender-survival column when
  one regular-season week remains, and made every section verdict and chart
  title data-driven.
- **Charts**: fixed clipped 0%/100% points and corner captions on
  `pythagorean_2026.png`, added label halos and white value-label boxes on
  `travel_timezone_penalty.png` and scatters, reserved label slots for axis
  extremes on `revenue_vs_spending_point_margin_per_game_2026.png`, added
  corner margin on `attendance_vs_spending_2026.png`, and highlighted the
  in-progress season on `close_games.png`.
- Week 12 datasets (822 completed games, 135 of 138 teams matched), figures,
  report, and README regenerated.

### Fixed
- Eliminated grammar and stale-branch bugs exposed by Week 12 data (including
  the ungrammatical "as rich than usual" contender branch, stale "New test"
  label, and hardcoded `(suggestive)` road-tax copy).
- `report._flow_section` now prints the actual season filename
  (`correlations_2026.csv`) instead of `<season>`.

## [0.10.0] - 2026-11-09

### Added
- `AGENTS.md`: owner preferences for the report (tables and charts over
  prose, bullets over paragraphs, computed verdicts, same-week comparisons)
  and the step-by-step weekly update procedure.
- `trends.late_season_edge` and `plots.late_season_edge_chart`: the richer
  team's conference win rate by stage of season (weeks 1-4, 5-8, 9-12, 13+),
  testing the "depth wins November" claim. Verdict: no late-season surge.
- `trends.projection_track`: what the fade forecast projected at each week,
  rendered as a one-row table under the same-week comparison.
- `trends.contender_dropouts`: who fell out of the one-loss group since
  last week, with their record and prior margin.
- `trends.tier_eligibility`: bowl eligibility (6+ wins) by budget fifth at
  the same week, appended to the budget-tiers section.
- A computed "Since week N-1" group at the top of the summary.
- Second-tier plot labels now also apply to hand-picked charts (Pythagorean,
  by-season panels), so `HEADLINE_PROGRAMS` such as Colorado appear wherever
  they fit; headline extras may use a short leader line, popular extras must
  sit snug. `POPULAR_PROGRAMS` gains James Madison, Kansas State,
  Louisville, Missouri, Ole Miss, SMU, Texas Tech and Vanderbilt.

### Changed
- Same-week comparison, budget tiers and contender takeaways rewritten as
  short bullets; the untested "budget pays for depth that wins the back
  half" sentence is gone, replaced by the stage-of-season test.
- Week 10 datasets, figures, report and README regenerated.

## [0.9.0] - 2026-11-01

### Added
- `trends.contenders`: a same-week playoff-contender view. For each season
  it counts teams with at most one loss, how many come from the richest
  fifth of FBS budgets, the median contender budget against everyone
  else, the cheapest contender, and how many past contenders finished the
  regular season with two losses or fewer. Rendered as "Who is still in
  the playoff picture" in part 1, with a summary bullet and
  `data/processed/contenders.csv`.
- Exact binomial test (`report._conf_rate_test`) of the richer team's
  in-conference win rate against the pooled same-week rate of 2023–25,
  replacing the fixed "a gap under ten points is noise" sentence. When
  significant it is folded into the upsets summary bullet ("Mismatches
  hold, peers are coin flips").
- `config.POPULAR_PROGRAMS`: a second tier of widely followed schools
  (Clemson, Florida, Oklahoma, Tennessee, BYU, Boise State, ...) that
  scatter plots label in a smaller grey font, but only where the label
  fits without touching another label or a neighbouring dot.

### Changed
- Road-tax verdict in the travel section and summary now follows the
  one-sample t-test instead of a hardcoded "suggestive" label.
- Header sample-size caution scales with the week instead of promising
  November.
- `report._momentum_lines` gains the late-season branch where last
  season's margin out-predicts the budget; the sentence had silently
  vanished once that happened.
- Season trajectory chart is embedded directly under the same-week table.
- Week 9 datasets, figures, report, and README regenerated.

## [0.7.0] - 2026-10-19

### Added
- `current_residual` in `drivers.residual_persistence` so the persistent
  over/under-performer table surfaces each program's in-progress `2026 to date`
  margin versus budget alongside its 2023–25 history.
- Median football spending (`football_expenses`) in `analyze.conference_summary`
  and the report's conference summary table to match the conference boxplot.
- Bounding-box and data-point collision avoidance with subtle leader lines in
  `plots._annotate_points` and `plots.pythagorean_chart`.
- Historical min–max range band (`2023–25`), distinct line styles, and direct
  value labels across `season_trajectory_chart`, `budget_tiers_chart`,
  `schedule_split_chart`, `box_score_markers_chart`, `travel_penalty_chart`,
  and `conference_money_box`.

### Changed
- Folded the conference-fixed-effect OLS section into "Within the league:
  out-spending your peers" and tightened redundant prose across the report.
- Standardized table formatting (`Win%` percentages in coach pay, explicit
  quintile labels in budget tiers, `Group` column header in Pythagorean luck,
  and clarified realignment windows).
- Week 7 datasets, figures, report, and README regenerated.

### Fixed
- `sharex=True` clipping bug on `revenue_vs_spending_panel` where `sharex`
  applied the spending panel's narrower x-limits to the revenue panel and
  clipped six $100M+ revenue programs (`Texas`, `Michigan`, `Ohio State`,
  `Alabama`, `Georgia`, `Penn State`).
- Early-season momentum comparison in `report._momentum_lines` when the
  in-progress season's `R²` has not yet surpassed completed seasons.

## [0.6.0] - 2026-10-12

### Added
- `gameday` module built on the game log rather than the season table:
  Pythagorean expectation and luck, the richer team's win rate in one-score
  games vs blowouts, within-team home-field advantage, and home attendance
  (summary, lagged regression against budget, same-week year-over-year
  change), with four matching charts and tests.
- `insights.budget_tiers` for a dose-response view by budget quintile.
- Report: a "Budget tiers" section in part 2 and a new part, "Luck, close
  games and crowds", with a matching summary group. Verdict sentences are
  computed from the data.

### Changed
- `command_report` split into `_history_inputs`, `_trend_inputs`,
  `_gameday_inputs` and `_realignment_inputs` stage helpers.
- Report header uses the latest week with completed games instead of ESPN's
  upcoming week, so it matches every same-week table.
- `season_money` / `played_games` helpers in `trends` promoted to public.
- README refreshed for game-day analyses and current numbers; the
  hard-coded "four weeks old" warning is gone.
- Week 6 datasets, figures and report regenerated.

### Fixed
- NIL alert rendered stray `> ` characters mid-sentence.
- Tiny p-values are floored at `<0.01`.

## [0.5.0] - 2026-10-05

### Added
- Same-week season comparison: each season is replayed week by week so 2026
  is judged against 2023-25 at the same point.
- Upset rate with Fisher exact test.
- In-season forecast fitted on same-week FBS-only margins.

### Changed
- Replaced the win%-based 2026 over/under-performer table with the
  same-week comparison.
- Week 5 datasets, figures and report regenerated.

## [0.4.0] - 2026-09-29

### Added
- `insights.py` and `drivers.py` modules: schedule-split, within-league and
  team-driver analyses with charts.
- Road-gap t-test and a new report part on what separates good teams from
  bad.
- Service-academy time zones and a home-margin control for movers.

### Changed
- Conference games are derived from both teams' conferences, since ESPN
  omits the flag.
- Report restructured into a grouped summary, contents and numbered parts;
  figure count trimmed from 17 to 10.
- Week 4 datasets, figures and report regenerated.

### Fixed
- `nargs='+'` CLI flags swallowing the subcommand.

### Removed
- Duplicate `football_margin_usd` alias.

## [0.3.0] - 2026-09-20

### Added
- Weekly `refresh` CLI command with concurrent ESPN fetching and HTTP
  connection pooling.

### Changed
- Data-integrity pass across finance metrics and charts; EADA 2023-2025
  CSVs and the panel regenerated.
- Week 3 datasets, figures and report regenerated.

## [0.2.0] - 2026-09-14

Initial release (Week 2 of the 2026 season).

### Added
- ESPN API client, game and team dataset builders, school-name crosswalk.
- EADA federal finance ingestion, coach salaries and NIL cap data.
- Econometric modeling: correlations, OLS and a multi-season panel.
- Visualization suite for money vs performance, multi-season panels and
  residuals.
- Conference realignment module with Pac-12 breakup financial analysis.
- Travel and time-zone circadian burden analysis for realignment travel.
- CLI, automated figure pruning and markdown report generator.
- README, metric glossary and research notes.

[0.15.0]: https://github.com/jake-g/college-football-money/compare/v0.14.1...v0.15.0
[0.14.1]: https://github.com/jake-g/college-football-money/compare/v0.14.0...v0.14.1
[0.14.0]: https://github.com/jake-g/college-football-money/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/jake-g/college-football-money/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/jake-g/college-football-money/compare/v0.10.0...v0.12.0
[0.10.0]: https://github.com/jake-g/college-football-money/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/jake-g/college-football-money/compare/v0.7.0...v0.9.0
[0.7.0]: https://github.com/jake-g/college-football-money/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/jake-g/college-football-money/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jake-g/college-football-money/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jake-g/college-football-money/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jake-g/college-football-money/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/jake-g/college-football-money/releases/tag/v0.2.0
