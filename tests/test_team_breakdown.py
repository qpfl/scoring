"""Tests for the playoff newsletter's per-team stat breakdowns."""

import pytest

from qpfl import team_breakdown as tb
from qpfl import weekly_facts as wf


def _pair(season, week, a, sa, b, sb, bracket=wf.REGULAR, **extra):
    label = f'Week {week}'
    opt_a = extra.pop('optimal_a', None)
    opt_b = extra.pop('optimal_b', None)
    return [
        wf.TeamGame(season, week, label, bracket, a, (a,), sa, b, (b,), sb, optimal=opt_a, **extra),
        wf.TeamGame(season, week, label, bracket, b, (b,), sb, a, (a,), sa, optimal=opt_b, **extra),
    ]


def _start(season, week, abbrev, position, score, name=None):
    name = name or f'{abbrev} {position}'
    return wf.PlayerGame(
        season, week, f'Week {week}', wf.REGULAR, name.lower(), name, position, abbrev,
        (abbrev,), score, True,
    )  # fmt: skip


def _league():
    """Four teams, four weeks: GSA 80/100/120/140, CGK flat 100."""
    games = []
    games += _pair(2026, 1, 'GSA', 80, 'CGK', 100, optimal_a=100)
    games += _pair(2026, 1, 'S/T', 90, 'SLS', 70)
    games += _pair(2026, 2, 'GSA', 100, 'S/T', 90, optimal_a=110)
    games += _pair(2026, 2, 'CGK', 100, 'SLS', 60)
    games += _pair(2026, 3, 'GSA', 120, 'SLS', 50)  # no optimal: skipped for efficiency
    games += _pair(2026, 3, 'CGK', 100, 'S/T', 110)
    games += _pair(2026, 4, 'GSA', 140, 'CGK', 100)
    games += _pair(2026, 4, 'S/T', 95, 'SLS', 65)
    players = []
    for week in range(1, 5):
        players += [
            _start(2026, week, 'GSA', 'QB', 30),
            _start(2026, week, 'GSA', 'RB', 10, 'GSA RB1'),
            _start(2026, week, 'GSA', 'RB', 5, 'GSA RB2'),
            _start(2026, week, 'CGK', 'QB', 20),
            _start(2026, week, 'CGK', 'RB', 25),
        ]
    # A bench score never counts toward a position average.
    players.append(
        wf.PlayerGame(2026, 1, 'Week 1', wf.REGULAR, 'b', 'B', 'QB', 'CGK', ('CGK',), 50, False)
    )
    return games, players


def _profile(abbrev, before=(2026, 5), seed=None):
    games, players = _league()
    view = tb.SeasonView(games, players, 2026, before)
    return tb.team_profile(view, games, abbrev, before, seed)


def test_season_average_last_three_and_range():
    gsa = _profile('GSA', seed=3)

    assert gsa['seed'] == 3
    assert gsa['games'] == 4
    assert gsa['record'] == {'wins': 3, 'losses': 1, 'ties': 0}
    assert gsa['ppg'] == 110
    assert gsa['ppg_rank'] == 1
    assert gsa['pa_pg'] == 85
    assert [g['score'] for g in gsa['last']] == [100, 120, 140]
    assert gsa['last_avg'] == 120
    assert gsa['last_delta'] == 10
    assert gsa['high']['score'] == 140 and gsa['high']['week'] == 4
    assert gsa['low']['score'] == 80 and gsa['low']['opponent'] == 'CGK'
    assert gsa['stdev'] == pytest.approx(22.4, abs=0.05)
    # Weeks 2-4 were top-two of four; week 1 (80 behind 100 and 90) wasn't.
    assert gsa['top_half'] == 3


def test_only_games_before_the_target_week_count():
    gsa = _profile('GSA', before=(2026, 3))
    assert gsa['games'] == 2
    assert gsa['ppg'] == 90


def test_lineup_efficiency_skips_games_without_an_optimal_lineup():
    gsa = _profile('GSA')
    # Only weeks 1-2 carry an optimal lineup: 180 scored of 210 possible.
    assert gsa['efficiency'] == pytest.approx(180 / 210 * 100, abs=0.05)
    assert gsa['bench_pg'] == 15
    assert _profile('CGK')['efficiency'] is None


def test_positions_average_weekly_starters_and_rank_the_league():
    gsa, cgk = _profile('GSA'), _profile('CGK')

    assert gsa['positions']['QB'] == {'avg': 30, 'rank': 1}
    assert gsa['positions']['RB'] == {'avg': 15, 'rank': 2}  # two starters summed
    assert cgk['positions']['QB'] == {'avg': 20, 'rank': 2}  # bench 50 ignored
    assert cgk['positions']['RB'] == {'avg': 25, 'rank': 1}
    assert set(gsa['positions']) == set(tb.POSITIONS)

    edges = tb.position_edges(gsa['positions'], cgk['positions'])
    assert edges['gaps']['QB'] == 10
    assert edges['team1'] == [{'position': 'QB', 'edge': 10}]
    assert edges['team2'] == [{'position': 'RB', 'edge': 10}]


def test_mvps_rank_starters_by_points_per_week():
    mvps = _profile('GSA')['mvps']
    assert [m['name'] for m in mvps] == ['GSA QB', 'GSA RB1', 'GSA RB2']
    assert mvps[0] == {'name': 'GSA QB', 'position': 'QB', 'starts': 4, 'points': 120, 'ppg': 30}


def test_pedigree_counts_championship_bracket_games_and_titles():
    games = []
    games += _pair(2024, 16, 'GSA', 100, 'CGK', 90, wf.PLAYOFFS)
    games += _pair(2024, 17, 'GSA', 110, 'S/T', 100, wf.PLAYOFFS, title_game=True)
    games += _pair(2025, 16, 'GSA', 80, 'S/T', 90, wf.PLAYOFFS)
    games += _pair(2025, 16, 'CGK', 70, 'SLS', 60, wf.CONSOLATION)  # bowls don't count
    pedigree = tb._pedigree(games, 'GSA', (2026, 16))

    assert pedigree == {
        'wins': 2,
        'losses': 1,
        'ties': 0,
        'appearances': 2,
        'finals': 1,
        'titles': 1,
        'title_seasons': [2024],
    }
    assert tb._pedigree(games, 'S/T', (2026, 16))['finals'] == 1
    assert tb._pedigree(games, 'SLS', (2026, 16))['appearances'] == 0


def test_head_to_head_this_season_all_time_and_playoffs():
    series = [
        g
        for g in _pair(2024, 16, 'GSA', 100, 'CGK', 90, wf.PLAYOFFS)
        + _pair(2026, 2, 'GSA', 80, 'CGK', 120)
        + _pair(2026, 9, 'GSA', 110, 'CGK', 100)
        if g.abbrev == 'GSA'
    ]
    h2h = tb.head_to_head(series, 2026)

    assert [(g['week'], g['result']) for g in h2h['this_season']] == [(2, 'L'), (9, 'W')]
    assert h2h['all_time'] == {'wins': 2, 'losses': 1, 'ties': 0}
    assert h2h['playoffs'] == {'wins': 1, 'losses': 0, 'ties': 0}
    assert h2h['avg_for'] == pytest.approx(96.7, abs=0.05)
    assert h2h['avg_against'] == pytest.approx(103.3, abs=0.05)
    assert h2h['last_meeting']['season'] == 2026 and h2h['last_meeting']['week'] == 9


def test_two_week_matchup_carries_the_first_leg_lead():
    games = _pair(2026, 16, 'SLS', 90, 'RPA', 78.5, wf.CONSOLATION, two_week=True)
    view = tb.SeasonView(games, [], 2026, (2026, 17))
    assert tb.carry_in(view, 'SLS', 'RPA') == 11.5
    assert tb.carry_in(view, 'RPA', 'SLS') == -11.5
    assert tb.carry_in(view, 'SLS', 'GSA') is None


def test_final_places_follow_each_finals_game():
    entry = {
        'matchups': [
            {'team1': 'CGK', 'team2': 'S/T', 'determines': [1, 2]},
            {'team1': 'CWR', 'team2': 'WJK', 'determines': [3, 4]},
            {'team1': 'TBD', 'team2': 'TBD', 'determines': [9, 10]},
        ]
    }
    finals = _pair(2026, 17, 'CGK', 90, 'S/T', 100) + _pair(2026, 17, 'CWR', 80, 'WJK', 70)
    assert tb.final_places(entry, finals) == {'S/T': 1, 'CGK': 2, 'CWR': 3, 'WJK': 4}


def test_season_profiles_sort_by_final_place_with_postseason_scores():
    games, players = _league()
    games += _pair(2026, 16, 'CGK', 105, 'GSA', 95, wf.PLAYOFFS)
    wrap = tb.season_profiles(games, players, 2026, 16, seeds={'GSA': 1}, places={'CGK': 1})

    assert [t['abbrev'] for t in wrap['teams']][:2] == ['CGK', 'GSA']
    gsa = wrap['teams'][1]
    assert gsa['place'] is None and gsa['seed'] == 1
    assert [g['week'] for g in gsa['postseason']] == [16]
    assert gsa['postseason_avg'] == 95
    # The regular-season record leaves the playoff game out.
    assert gsa['record'] == {'wins': 3, 'losses': 1, 'ties': 0}
