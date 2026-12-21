# Plan: stats-rich playoff newsletters (Weeks 15–17)

## Context
The commissioner's newsletter template (`api/newsletter_export.py`, downloaded from the Commissioner tab) currently has standings, results, next week's schedule, NFL slots, and "By the Numbers". For the last three newsletters of 2026, the user wants a stats breakdown for every team:

- **No. 15** (after the regular season, previews the Week 16 semifinals and bowls)
- **No. 16** (previews the Week 17 finals)
- **No. 17** (after the championship): a season wrap-up instead of a preview

Decisions so far:
- All 10 teams get a section, grouped by bracket: Championship, then Consolation Cup, Mid Bowl, Toilet Bowl.
- Every team gets: season average, last 3 weeks, against this opponent, and positional edges based on average starters. The user also picked: range and consistency, lineup efficiency and MVPs, and playoff pedigree. No projection or win odds.
- Only the .docx changes; the site stays as it is.

**Timing:** Week 15 ends with Monday night's game tonight (12/21). Newsletter No. 15 is due Wednesday 12/23, so this should merge by then.

## Approach
Vercel can't import `qpfl` and can't cheaply read every past season. So the numbers are computed in GitHub Actions, where the full history is already loaded, and written into JSON the newsletter already reads (or one more file next to it). The newsletter only lays them out.

- Previews (No. 15 and 16) go into `pregame/week_{16,17}.json`, written by `scripts/export_pregame.py`, as a `breakdown` on each matchup.
- The wrap-up (No. 17) goes into `facts/week_17.json`, written by `scripts/export_weekly_facts.py`, as `season_profiles`.

### 1. New pure module `qpfl/team_breakdown.py`
It takes the `TeamGame`/`PlayerGame` rows the exporters already build (`qpfl/weekly_facts.py`) and uses only games before the target week.

`team_profile(team_games, player_games, season, abbrev, before, *, ranks, titles_by_franchise) -> dict`:
- **Season:** record, seed or rank, points per game and its league rank, points against per game.
- **Last 3:** the last 3 scored games (week, opponent, score, W/L), their average, and the change from the season average.
- **Range:** season high and low (with week and opponent), standard deviation, and top-half weeks. Count top-half weeks by ranking each week's scores across all teams and comparing with `top_half_value(season)`/half, the same rule the standings use.
- **Efficiency:** `sum(score)/sum(optimal)` over games where `TeamGame.optimal` is set, plus average bench points left (`optimal - score`, as in `_left_on_bench` in weekly_facts).
- **MVPs:** the team's top 3 starters this season by points per game (at least 3 starts), from `PlayerGame` rows with `starter=True`.
- **Positions:** for each slot in `STARTER_SLOTS` (`qpfl/constants.py:149`: QB, RB, WR, TE, K, D/ST, HC, OL), the average weekly starter points at that position and its league rank of 10.
- **Pedigree:** the franchise's all-time playoff record (games with `bracket == PLAYOFFS`, matched on `franchises`), championship-game appearances (`title_game`), and titles. Titles come from `hall_of_fame.json` `finishes_by_year[].champion_abbrev`, mapped through the franchise lineage.

`matchup_breakdown(ctx, a_row, b_row, profiles) -> dict`:
- **Head to head:**
  - This season's meetings, as a list of `{week, score, opp_score}`.
  - The all-time owner series, reusing `pregame._series` and `_series_summary` (`qpfl/pregame.py:968`) so the numbers match the existing storylines.
  - The playoff-only record, and average points for and against in the series.
- **Position edges:** the per-position difference between the two teams (A minus B), plus the 2–3 biggest edges for each side above a 1-point floor.
- **Two-week Mid Bowl, leg 2 (Week 17):** the lead carried in from leg 1, taken from the Week 16 `two_week` row.

`season_profiles(...)`: `team_profile` for every team after the final week, plus playoff-only averages and the final finish. The finish comes from the schedule's `determines` places resolved against week 16 and 17 results, or from `standings.json` order if that is already final. Check which one it is during implementation.

### 2. Pregame export: `qpfl/pregame.py`, `scripts/export_pregame.py`
- `generate_pregame` takes new optional `standings_ranks` and `titles` arguments. When `week > regular_season_weeks(season)`, each matchup gets `'breakdown': {'team1': profile, 'team2': profile, 'head_to_head': ..., 'position_edges': ..., 'carry_in': ...}`.
- `upcoming_rows` (`scripts/export_pregame.py:99`) skips `'TBD'` teams. Week 17 is all TBD until the Week 16 results resolve it (`qpfl/schedule.py:316`).
- `main` passes in the ranks it already loads and the titles from the `hall` JSON it already loads.

### 3. Weekly facts export: `scripts/export_weekly_facts.py`
When the week is the last playoff week (`max(meta.playoff_format.playoff_weeks)`), it adds `facts['season_profiles'] = season_profiles(...)`. `write_facts` already skips no-op rewrites.

### 4. Newsletter: `api/newsletter_export.py`
- `load_newsletter_sources` also reads `pregame/week_{upcoming_week}.json` into `sources['pregame']`. That is one more GitHub read.
- Refactor `_cell` and `_standings_table` into a generic `_table(columns, rows, header_style)`. The standings table keeps its current output.
- **New "Playoff Breakdown" section**, after the NFL lines and before "Reminders and Requests". It is rendered when the upcoming schedule entry has `is_playoffs`.
  - Matchups come from the meta schedule entry, in bracket order (championship/semis → consolation_cup → mid_bowl → toilet_bowl). Each one is joined to its pregame matchup by team pair.
  - **Heading line:** `Semifinal: (1) Kaminska vs (4) Bill`, labeled from the `bracket`/`game`/`seed` fields.
  - **Comparison table** (Stat | Team A | Team B):
    - Record and seed
    - PPG (rank)
    - PA/G
    - Last 3 (average, change, and scores)
    - High and low
    - Std dev
    - Top-half weeks
    - Lineup efficiency
    - Bench points per week
    - Playoff record
    - Titles
  - **Head-to-head bullets:** this season's meetings, the all-time series and its averages, the playoff record, and the Mid Bowl carry-in lead.
  - **Position table** (Pos | A avg (rank) | B avg (rank) | Edge), followed by an "Edges" bullet per team.
  - **MVPs bullet** for each team.
- **"Season in Review" section:** when the results week is the final playoff week and `facts.season_profiles` exists, one block per team in finish order. Each block has a compact stat table, MVPs, and positional strengths and weaknesses (best and worst league ranks).
- **Fallback:** if the pregame file or a breakdown is missing, write one line ("Breakdown not generated yet") so the template still builds.
- All names go through `short_names()`/`_team_label`, the same as the rest of the newsletter.

### 5. Save the plan
After approval, copy this plan to `docs/PLAN_playoff_newsletter_breakdowns.md`, following the repo's convention.

## Files
- **New:** `qpfl/team_breakdown.py`, `tests/test_team_breakdown.py`
- **Changed:**
  - `qpfl/pregame.py`
  - `scripts/export_pregame.py`
  - `scripts/export_weekly_facts.py`
  - `api/newsletter_export.py`
  - `tests/test_pregame.py`
  - `tests/test_newsletter_export.py`
- **Reused:**
  - `_series` and `_series_summary` (`qpfl/pregame.py`)
  - `top_half_value`, `regular_season_weeks`, `PLAYOFFS`, `TeamGame`/`PlayerGame` (`qpfl/weekly_facts.py`)
  - `franchises_for`, `load_history`, `write_facts` (`scripts/export_weekly_facts.py`)
  - `STARTER_SLOTS` (`qpfl/constants.py`)
  - `short_names`, `_schedule_entry`, `_paragraph`/`_run` (`api/newsletter_export.py`)

## Verification
1. **Unit tests:**
   - `team_breakdown`: averages, last 3, std dev, top-half count, efficiency with missing `optimal`, position averages and ranks, edges, pedigree.
   - Pregame: there is a breakdown only in playoff weeks, and TBD rows are skipped.
   - Newsletter:
     - The breakdown section renders from a pregame fixture in bracket order.
     - There is no section in regular-season newsletters.
     - A missing file gets the placeholder.
     - Week 17 renders "Season in Review" from `season_profiles`.
     - The .docx is still a valid package (the existing test).
2. **Real data:**
   - Run `uv run python scripts/export_pregame.py --season 2026 --week 16`, then check the numbers in `web/data/seasons/2026/pregame/week_16.json` against the standings (PPG matches `points_for/games`).
   - Build the .docx locally with `load_newsletter_sources(local_reader, 2026)` and `build_newsletter_document`, then open it in Word or Pages to check the tables and layout.
   - For the wrap-up path, pass a synthetic facts file with `season_profiles`.
3. **CI (per memory):** run `ruff check`, `ruff format --check`, `pytest`, and `node --check web/app.js`. The site JS is unchanged.
4. **After merge:**
   - Once Week 15 is final, confirm the workflow writes `pregame/week_16.json` with breakdowns. Re-run the export by hand if it ran before seeding settled.
   - Download newsletter No. 15 from the Commissioner tab.
