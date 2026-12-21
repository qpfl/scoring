"""Per-team stat breakdowns for the playoff newsletters.

The newsletter template (api/newsletter_export.py) runs on Vercel, which can't
import qpfl or read every past season cheaply, so the numbers are computed here,
in the same pass that writes the pregame notes (scripts/export_pregame.py) and
the weekly facts (scripts/export_weekly_facts.py), and the newsletter only lays
them out.

Everything is pure: it takes the flattened `TeamGame`/`PlayerGame` rows those
exporters already build and counts only games before the week being previewed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping

from qpfl.constants import STARTER_SLOTS
from qpfl.weekly_facts import PLAYOFFS, REGULAR, PlayerGame, TeamGame

POSITIONS = tuple(STARTER_SLOTS)
LAST_N = 3
MVP_COUNT = 3
MVP_MIN_STARTS = 3
# A position gap smaller than this is noise, not an edge.
EDGE_MIN_POINTS = 1.0
EDGES_PER_SIDE = 3


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _stdev(values: list[float]) -> float | None:
    """Population standard deviation: how far a typical week strays from the average."""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def _result(game: TeamGame) -> str:
    if game.won:
        return 'W'
    if game.lost:
        return 'L'
    return 'T' if game.decided else '-'


def _game(game: TeamGame) -> dict:
    return {
        'week': game.week,
        'opponent': game.opp_abbrev,
        'score': game.score,
        'opp_score': game.opp_score,
        'result': _result(game),
    }


def _tally(games: Iterable[TeamGame]) -> dict:
    games = [g for g in games if g.decided]
    wins = sum(1 for g in games if g.won)
    losses = sum(1 for g in games if g.lost)
    return {'wins': wins, 'losses': losses, 'ties': len(games) - wins - losses}


def _rank(value: float, population: Iterable[float], higher: bool = True) -> int:
    """1-based competition rank: ties share the better rank."""
    if higher:
        return 1 + sum(1 for other in population if other > value + 1e-9)
    return 1 + sum(1 for other in population if other < value - 1e-9)


class SeasonView:
    """One season's games before a target week, indexed for per-team stats."""

    def __init__(
        self,
        team_games: Iterable[TeamGame],
        player_games: Iterable[PlayerGame],
        season: int,
        before: tuple[int, int],
    ):
        self.season = season
        self.games = sorted(
            (g for g in team_games if g.season == season and g.order < before and g.score > 0),
            key=lambda g: g.order,
        )
        self.by_team: dict[str, list[TeamGame]] = defaultdict(list)
        for g in self.games:
            self.by_team[g.abbrev].append(g)
        self.starters = [
            p for p in player_games if p.season == season and p.order < before and p.starter
        ]
        # Each week's scores league-wide, for top-half finishes.
        self.week_scores: dict[int, list[float]] = defaultdict(list)
        for g in self.games:
            self.week_scores[g.week].append(g.score)
        self.positions = self._position_averages()

    def ppg(self, abbrev: str) -> float | None:
        return _mean([g.score for g in self.by_team.get(abbrev, [])])

    def _position_averages(self) -> dict[str, dict[str, float]]:
        """Average weekly starter points by position, over the weeks each team played."""
        weekly: dict[tuple[str, int], dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for p in self.starters:
            if p.position in STARTER_SLOTS:
                weekly[(p.abbrev, p.week)][p.position] += p.score
        averages: dict[str, dict[str, float]] = {}
        for abbrev, games in self.by_team.items():
            weeks = [g.week for g in games]
            averages[abbrev] = {
                pos: sum(weekly.get((abbrev, w), {}).get(pos, 0.0) for w in weeks) / len(weeks)
                for pos in POSITIONS
            }
        return averages

    def top_half_weeks(self, abbrev: str) -> int:
        count = 0
        for g in self.by_team.get(abbrev, []):
            scores = self.week_scores[g.week]
            if _rank(g.score, scores) <= len(scores) // 2:
                count += 1
        return count


def _pedigree(team_games: Iterable[TeamGame], franchise: str, before: tuple[int, int]) -> dict:
    """The franchise's playoff history before the target week: championship
    bracket games only (consolation and toilet bowls don't count)."""
    playoff = [
        g
        for g in team_games
        if g.bracket == PLAYOFFS and franchise in g.franchises and g.order < before and g.decided
    ]
    titles = sorted({g.season for g in playoff if g.title_game and g.won})
    finals = sorted({g.season for g in playoff if g.title_game})
    seasons = sorted({g.season for g in playoff})
    return {
        **_tally(playoff),
        'appearances': len(seasons),
        'finals': len(finals),
        'titles': len(titles),
        'title_seasons': titles,
    }


def _mvps(view: SeasonView, abbrev: str) -> list[dict]:
    totals: dict[str, list[float]] = defaultdict(list)
    names: dict[str, tuple[str, str]] = {}
    for p in view.starters:
        if p.abbrev == abbrev:
            totals[p.player_key].append(p.score)
            names[p.player_key] = (p.name, p.position)
    qualified = sorted(
        (key for key, scores in totals.items() if len(scores) >= MVP_MIN_STARTS),
        key=lambda key: (-sum(totals[key]) / len(totals[key]), -sum(totals[key]), names[key][0]),
    )
    rows = [
        {
            'name': names[key][0],
            'position': names[key][1],
            'starts': len(totals[key]),
            'points': round(sum(totals[key]), 1),
            'ppg': round(sum(totals[key]) / len(totals[key]), 1),
        }
        for key in qualified
    ]
    return rows[:MVP_COUNT]


def team_profile(
    view: SeasonView,
    team_games: Iterable[TeamGame],
    abbrev: str,
    before: tuple[int, int],
    seed: int | None = None,
) -> dict:
    """One team's season coming into the target week."""
    games = view.by_team.get(abbrev, [])
    scores = [g.score for g in games]
    ppg = _mean(scores)
    league_ppg = [v for t in view.by_team if (v := view.ppg(t)) is not None]
    regular = [g for g in games if g.bracket == REGULAR]
    last = games[-LAST_N:]
    last_avg = _mean([g.score for g in last])
    high = max(games, key=lambda g: (g.score, -g.week), default=None)
    low = min(games, key=lambda g: (g.score, g.week), default=None)

    rated = [g for g in games if g.optimal is not None and g.optimal > 0]
    optimal_total = sum(g.optimal or 0 for g in rated)
    efficiency = sum(g.score for g in rated) / optimal_total if optimal_total else None
    bench = _mean([max((g.optimal or 0) - g.score, 0.0) for g in rated])

    position_avgs = view.positions.get(abbrev, {})
    positions = {
        pos: {
            'avg': round(avg, 1),
            'rank': _rank(avg, [a[pos] for a in view.positions.values()]),
        }
        for pos, avg in position_avgs.items()
    }

    franchise = games[0].franchises[0] if games and games[0].franchises else abbrev
    return {
        'abbrev': abbrev,
        'seed': seed,
        'games': len(games),
        'record': _tally(regular),
        'ppg': _round(ppg),
        'ppg_rank': _rank(ppg, league_ppg) if ppg is not None else None,
        'pa_pg': _round(_mean([g.opp_score for g in games])),
        'last': [_game(g) for g in last],
        'last_avg': _round(last_avg),
        'last_delta': _round(last_avg - ppg) if last_avg is not None and ppg is not None else None,
        'high': _game(high) if high else None,
        'low': _game(low) if low else None,
        'stdev': _round(_stdev(scores)),
        'top_half': view.top_half_weeks(abbrev),
        'efficiency': _round(efficiency * 100) if efficiency is not None else None,
        'bench_pg': _round(bench),
        'mvps': _mvps(view, abbrev),
        'positions': positions,
        'pedigree': _pedigree(team_games, franchise, before),
    }


def position_edges(a: Mapping[str, dict], b: Mapping[str, dict]) -> dict:
    """Per-position gap (team1 minus team2) and each side's biggest edges."""
    gaps = {
        pos: round(a[pos]['avg'] - b[pos]['avg'], 1) for pos in POSITIONS if pos in a and pos in b
    }
    ordered = sorted(gaps.items(), key=lambda item: -abs(item[1]))
    team1 = [{'position': p, 'edge': g} for p, g in ordered if g >= EDGE_MIN_POINTS]
    team2 = [{'position': p, 'edge': -g} for p, g in ordered if -g >= EDGE_MIN_POINTS]
    return {'gaps': gaps, 'team1': team1[:EDGES_PER_SIDE], 'team2': team2[:EDGES_PER_SIDE]}


def head_to_head(series: list[TeamGame], season: int) -> dict:
    """The owners' series from team1's side (`series` as `weekly_facts._series` gives it)."""
    decided = [g for g in series if g.decided and g.score > 0]
    scored = [g for g in series if g.score > 0 and g.single_game]
    last = decided[-1] if decided else None
    return {
        'this_season': [_game(g) for g in series if g.season == season and g.score > 0],
        'all_time': _tally(decided),
        'playoffs': _tally(g for g in decided if g.bracket == PLAYOFFS),
        'avg_for': _round(_mean([g.score for g in scored])),
        'avg_against': _round(_mean([g.opp_score for g in scored])),
        'last_meeting': {**_game(last), 'season': last.season} if last else None,
    }


def carry_in(view: SeasonView, abbrev: str, opp: str) -> float | None:
    """Team1's lead from the first leg of a two-week matchup with this opponent."""
    leg = next(
        (
            g
            for g in reversed(view.by_team.get(abbrev, []))
            if g.two_week and g.opp_abbrev == opp and g.result_score is None
        ),
        None,
    )
    return round(leg.score - leg.opp_score, 1) if leg else None


def matchup_breakdown(
    view: SeasonView,
    team_games: Iterable[TeamGame],
    a: TeamGame,
    b: TeamGame,
    series: list[TeamGame],
    before: tuple[int, int],
    seeds: Mapping[str, int] | None = None,
) -> dict:
    """Both teams' profiles plus what's between them, from team1 (`a`)'s side."""
    team_games = list(team_games)
    seeds = seeds or {}
    one = team_profile(view, team_games, a.abbrev, before, seeds.get(a.abbrev))
    two = team_profile(view, team_games, b.abbrev, before, seeds.get(b.abbrev))
    return {
        'team1': one,
        'team2': two,
        'head_to_head': head_to_head(series, view.season),
        'position_edges': position_edges(one['positions'], two['positions']),
        'carry_in': carry_in(view, a.abbrev, b.abbrev),
    }


def final_places(week_entry: Mapping | None, final_games: Iterable[TeamGame]) -> dict[str, int]:
    """Final finish for every team decided by the last week's `determines` games:
    the winner takes the better place."""
    places: dict[str, int] = {}
    games = {(g.abbrev, g.opp_abbrev): g for g in final_games}
    for matchup in (week_entry or {}).get('matchups', []):
        determines = matchup.get('determines') or []
        t1, t2 = matchup.get('team1'), matchup.get('team2')
        game = games.get((t1, t2))
        if len(determines) != 2 or game is None or not game.decided:
            continue
        if game.won:
            places[t1], places[t2] = determines
        elif game.lost:
            places[t2], places[t1] = determines
    return places


def season_profiles(
    team_games: list[TeamGame],
    player_games: list[PlayerGame],
    season: int,
    through_week: int,
    seeds: Mapping[str, int] | None = None,
    places: Mapping[str, int] | None = None,
) -> dict:
    """Every team's full season through the final week, for the season wrap-up."""
    before = (season, through_week + 1)
    view = SeasonView(team_games, player_games, season, before)
    seeds = seeds or {}
    places = places or {}
    teams = []
    for abbrev in view.by_team:
        profile = team_profile(view, team_games, abbrev, before, seeds.get(abbrev))
        postseason = [g for g in view.by_team[abbrev] if g.week > _last_regular_week(view)]
        profile['place'] = places.get(abbrev)
        profile['postseason'] = [_game(g) for g in postseason]
        profile['postseason_avg'] = _round(_mean([g.score for g in postseason]))
        teams.append(profile)
    teams.sort(key=lambda t: (t['place'] or 99, t['seed'] or 99, t['abbrev']))
    return {'season': season, 'through_week': through_week, 'teams': teams}


def _last_regular_week(view: SeasonView) -> int:
    regular = [g.week for g in view.games if g.bracket == REGULAR]
    return max(regular, default=0)
