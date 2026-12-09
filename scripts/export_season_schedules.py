#!/usr/bin/env python3
"""Write each past season's NFL opponent map to web/data/seasons/<year>/game_opponents.json.

The live season gets its schedule from export_current.py on every run. Finished
seasons never re-export, so this one-off fills in the same week -> team ->
{opponent, is_home} shape for them (used by the player game log's Opp column).

Usage: python scripts/export_season_schedules.py [year ...]
"""

import json
import sys
from pathlib import Path

import nflreadpy as nfl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_current import build_full_season_schedule_maps  # noqa: E402

WEB_SEASONS = Path(__file__).resolve().parent.parent / 'web' / 'data' / 'seasons'
DEFAULT_YEARS = range(2020, 2026)


def export_season(season: int) -> int:
    rows = list(nfl.load_schedules(seasons=season).iter_rows(named=True))
    _, opponents = build_full_season_schedule_maps(season, rows)
    path = WEB_SEASONS / str(season) / 'game_opponents.json'
    path.write_text(json.dumps(opponents, separators=(',', ':'), sort_keys=True) + '\n')
    return len(opponents)


def main() -> None:
    years = [int(a) for a in sys.argv[1:]] or list(DEFAULT_YEARS)
    for year in years:
        print(f'{year}: {export_season(year)} weeks')


if __name__ == '__main__':
    main()
