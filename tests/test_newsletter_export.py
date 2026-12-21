"""Tests for the commissioner's weekly newsletter template (.docx)."""

import base64
import re
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO

from api.newsletter_export import (
    WEBSITE_CODE_PATHS,
    _nfl_lines,
    build_newsletter_document,
    load_newsletter_sources,
    newsletter_filename,
    website_update_lines,
    website_updates_window,
)
from tests.test_api import FakeRepo, transaction

BASE = 'web/data/seasons/2026'


def _player(nfl_team, opponent=None, home=False, kickoff=None, on_bye=False):
    return {
        'name': f'{nfl_team} Guy',
        'nfl_team': nfl_team,
        'nfl_opponent': opponent,
        'nfl_is_home': home,
        'kickoff': kickoff,
        'on_bye': on_bye,
    }


def _team(abbrev, score, rank, roster=()):
    return {'abbrev': abbrev, 'total_score': score, 'score_rank': rank, 'roster': list(roster)}


def _files():
    meta = {
        'current_week': 4,
        'teams': [
            {'abbrev': 'GSA', 'owner': 'Griffin Ansel'},
            {'abbrev': 'CGK', 'owner': 'Connor Kaminska'},
            {'abbrev': 'S/T', 'owner': 'Spencer Yoder & Tim Grazier'},
            {'abbrev': 'NEW', 'owner': 'Pat Doe & Sam Roe'},
        ],
        'schedule': [
            {
                'week': 3,
                'matchups': [{'team1': 'GSA', 'team2': 'S/T'}, {'team1': 'CGK', 'team2': 'NEW'}],
            },
            {
                'week': 4,
                'is_rivalry': True,
                'matchups': [{'team1': 'GSA', 'team2': 'CGK'}, {'team1': 'S/T', 'team2': 'NEW'}],
            },
        ],
    }
    standings = {
        'standings': [
            {
                'name': 'Drunk Darts & Co',
                'abbrev': 'S/T',
                'rank_points': 4.5,
                'wins': 3,
                'top_half': 3.0,
                'points_for': 353.0,
                'points_against': 271.0,
            },
            {
                'name': 'Extra CroMahomes',
                'abbrev': 'GSA',
                'rank_points': 3.0,
                'wins': 2,
                'top_half': 2.0,
                'points_for': 340.0,
                'points_against': 278.0,
            },
        ]
    }
    week_3 = {
        'week': 3,
        'has_scores': True,
        'games_final': True,
        'teams': [],
        'matchups': [
            {'team1': _team('GSA', 112, 2), 'team2': _team('S/T', 122, 1)},
            {'team1': _team('CGK', 60, 4), 'team2': _team('NEW', 68, 3)},
        ],
    }
    week_3['teams'] = [side for m in week_3['matchups'] for side in (m['team1'], m['team2'])]
    week_4 = {
        'week': 4,
        'has_scores': False,
        'games_final': False,
        'teams': [
            _team(
                'GSA',
                0,
                0,
                [
                    # Thursday 8:15 PM ET
                    _player('PIT', 'CLE', False, '2026-10-02T00:15:00+00:00'),
                    _player('CLE', 'PIT', True, '2026-10-02T00:15:00+00:00'),
                    # Sunday 9:30 AM ET abroad
                    _player('IND', 'WAS', False, '2026-10-04T13:30:00+00:00'),
                    # Sunday 1 PM ET - not called out
                    _player('KC', 'LV', False, '2026-10-04T17:00:00+00:00'),
                    # Sunday night, Monday night
                    _player('DET', 'CAR', False, '2026-10-05T00:20:00+00:00'),
                    _player('NO', 'ATL', True, '2026-10-06T00:15:00+00:00'),
                    _player('JAX', on_bye=True),
                ],
            )
        ],
    }
    return {
        f'{BASE}/meta.json': meta,
        f'{BASE}/standings.json': standings,
        f'{BASE}/weeks/week_3.json': week_3,
        f'{BASE}/weeks/week_4.json': week_4,
    }


def _text(content: bytes) -> tuple[str, str]:
    xml = zipfile.ZipFile(BytesIO(content)).read('word/document.xml').decode('utf-8')
    text = re.sub(r'<[^>]+>', '', re.sub(r'</w:p>', '\n', xml))
    return xml, text


def _sources(files=None):
    files = _files() if files is None else files
    return load_newsletter_sources(files.get, 2026)


def test_results_week_is_the_latest_final_week_and_preview_is_the_next():
    sources = _sources()
    assert sources['results_week'] == 3
    assert sources['upcoming_week'] == 4
    assert newsletter_filename(sources) == '2026 Standings Week 3.docx'

    files = _files()
    files[f'{BASE}/weeks/week_4.json'].update(has_scores=True, games_final=True)
    sources = _sources(files)
    assert sources['results_week'] == 4
    assert sources['upcoming'] is None  # week 5 not published yet


def test_newsletter_lays_out_standings_results_schedule_and_nfl():
    content = build_newsletter_document(
        _sources(), generated_at=datetime(2026, 9, 29, 14, tzinfo=timezone.utc)
    )
    xml, text = _text(content)

    assert 'QUARANTINE PERENNIAL FOOTBALL LEAGUE STANDINGS' in text
    assert 'Vol. VII, No. 3 - 9/29/2026' in text
    assert 'Drunk Darts &amp; Co - S/T\n4.5\n3\n3\n353\n271' in text  # still XML-escaped
    assert 'Extra CroMahomes - GSA\n3\n2\n2\n340\n278' in text

    # Winner first; nickname overrides, with owner first names as the fallback.
    assert 'Results, Week 3:\nSpencer/Tim 122, Griff 112\nPat/Sam 68, Kaminska 60\n' in text
    assert 'Rivalry Week 4: Griff vs Kaminska, Spencer/Tim vs Pat/Sam' in text

    assert 'Thursday Night Football: Pittsburgh Steelers at Cleveland Browns' in text
    assert 'International: Indianapolis Colts at Washington Commanders' in text
    assert 'Sunday Night Football: Detroit Lions at Carolina Panthers' in text
    assert 'Monday Night Football: Atlanta Falcons at New Orleans Saints' in text
    assert 'Kansas City' not in text
    assert 'Bye Weeks: Jacksonville Jaguars' in text

    for heading in ('Reminders and Requests', 'Week 3 Recap', 'Website Updates'):
        assert heading in text


def test_results_bold_the_winner_and_italicize_top_half_scores():
    xml, _ = _text(build_newsletter_document(_sources()))

    def run_props(name):
        runs = [run for run in xml.split('<w:r>') if f'>{name}</w:t>' in run]
        assert len(runs) == 1, name
        return runs[0].split('<w:t ')[0]

    assert '<w:b/>' in run_props('Spencer/Tim') and '<w:i/>' in run_props('Spencer/Tim')
    assert '<w:b/>' not in run_props('Griff') and '<w:i/>' in run_props('Griff')
    assert '<w:b/>' in run_props('Pat/Sam') and '<w:i/>' not in run_props('Pat/Sam')
    assert run_props('Kaminska') == ''


def test_missing_preview_week_leaves_nfl_placeholders():
    files = _files()
    del files[f'{BASE}/weeks/week_4.json']
    _, text = _text(build_newsletter_document(_sources(files)))

    assert 'Thursday Night Football: \nMonday Night Football: \nBye Weeks: \n' in text


def test_by_the_numbers_lists_headline_facts_with_newsletter_names():
    files = _files()
    files[f'{BASE}/facts/week_3.json'] = {
        'season': 2026,
        'week': 3,
        'headline': [
            {'template': "{team:S/T}'s 122 was the most points since Week 9, 2024."},
            {'template': '{team:GSA} {has:GSA} lost 4 straight to {team:CGK}.'},
            {'template': '{team:S/T} {is:S/T} 3-0 and {has:S/T} won 5 straight.'},
        ],
        'all': [],
    }
    sources = _sources(files)
    assert sources['facts']['week'] == 3
    xml, text = _text(build_newsletter_document(sources))

    assert (
        "By the Numbers\nSpencer/Tim's 122 was the most points since Week 9, 2024.\n"
        'Griff has lost 4 straight to Kaminska.\n'
        'Spencer/Tim are 3-0 and have won 5 straight.\n'
    ) in text
    assert text.index('Week 3 Recap') < text.index('By the Numbers') < text.index('Website Updates')
    assert xml.count('<w:numId w:val="1"/>') == 5  # three facts + two template bullets


def test_missing_facts_file_leaves_a_placeholder():
    sources = _sources()
    assert sources['facts'] is None
    _, text = _text(build_newsletter_document(sources))

    assert 'By the Numbers\nNo notes generated this week.\n' in text


def test_newsletter_is_a_valid_word_package():
    archive = zipfile.ZipFile(BytesIO(build_newsletter_document(_sources())))
    names = set(archive.namelist())
    assert {'[Content_Types].xml', '_rels/.rels', 'word/document.xml', 'word/styles.xml'} <= names
    assert 'wordprocessingml.document.main+xml' in archive.read('[Content_Types].xml').decode()


def test_admin_newsletter_download_is_commissioner_only_and_read_only(monkeypatch):
    monkeypatch.setenv('TEAM_PASSWORD_GSA', 'pw')
    monkeypatch.setenv('TEAM_PASSWORD_CGK', 'pw')
    repo = FakeRepo(_files())
    repo.install(monkeypatch)
    monkeypatch.setattr(
        transaction,
        'github_list_commits',
        lambda path, since, until: (
            [_commit('abc', 'Add the playoff bracket', '2026-09-28T12:00:00Z')]
            if path == 'web/app.js'
            else []
        ),
    )

    status, body = transaction.handle_admin_adjust(
        {'team': 'CGK', 'password': 'pw', 'admin_action': 'download_newsletter'}
    )
    assert status in (401, 403)
    assert 'content_base64' not in body

    status, body = transaction.handle_admin_adjust(
        {'team': 'GSA', 'password': 'pw', 'admin_action': 'download_newsletter'}
    )
    assert status == 200, body
    assert body['filename'] == '2026 Standings Week 3.docx'
    assert body['mime_type'].endswith('wordprocessingml.document')
    _, text = _text(base64.b64decode(body['content_base64']))
    assert 'Results, Week 3:' in text
    assert 'Website Updates\nAdd the playoff bracket\n' in text
    assert repo.put_log == []


def test_nfl_games_are_listed_once_whichever_team_code_a_roster_uses():
    kickoff = '2026-11-06T01:15:00+00:00'  # a Thursday night, Eastern
    week = {
        'teams': [
            _team('GSA', 0, 1, [_player('BAL', 'JAX', home=True, kickoff=kickoff)]),
            _team('RPA', 0, 2, [_player('JAC', 'BAL', home=False, kickoff=kickoff)]),
        ]
    }

    lines = _nfl_lines(week)

    assert lines[0] == 'Thursday Night Football: Jacksonville Jaguars at Baltimore Ravens'


def _commit(sha, message, date, parents=1):
    return {
        'sha': sha,
        'parents': [{'sha': f'p{i}'} for i in range(parents)],
        'commit': {'message': message, 'committer': {'date': date}},
    }


def test_website_updates_list_each_code_commit_once_oldest_first():
    newer = _commit('b', 'Fix the trade builder overflow\n\nLonger body.', '2026-09-28T10:00:00Z')
    older = _commit('a', 'Show trade conditions in My Team', '2026-09-24T10:00:00Z')
    lint = _commit('l', 'Apply ruff format', '2026-09-27T10:00:00Z')
    merge = _commit('m', 'Merge pull request #54 from qpfl/branch', '2026-09-28T11:00:00Z', 2)
    by_path = {'web/app.js': [newer, older, lint, merge], 'api': [newer]}
    calls = []

    def list_commits(path, since, until):
        calls.append((path, since, until))
        return by_path.get(path, [])

    now = datetime(2026, 9, 29, 14, tzinfo=timezone.utc)
    sources = load_newsletter_sources(_files().get, 2026, list_commits=list_commits, now=now)

    assert sources['website_updates'] == [
        'Show trade conditions in My Team',
        'Fix the trade builder overflow',
    ]
    assert {path for path, _, _ in calls} == set(WEBSITE_CODE_PATHS)
    # Week 3's file has no kickoffs, so the window is the 7 days up to the
    # Wednesday before Week 4's Thursday opener (midnight Eastern = 04:00 UTC).
    window = (
        datetime(2026, 9, 23, 4, tzinfo=timezone.utc),
        datetime(2026, 9, 30, 4, tzinfo=timezone.utc),
    )
    assert all((since, until) == window for _, since, until in calls)

    xml, text = _text(build_newsletter_document(sources))
    assert text.endswith(
        'Website Updates\nShow trade conditions in My Team\nFix the trade builder overflow\n'
    )


def test_website_updates_fall_back_when_github_is_unavailable_or_quiet():
    def broken(path, since, until):
        raise RuntimeError('no token')

    sources = load_newsletter_sources(_files().get, 2026, list_commits=broken)
    assert sources['website_updates'] is None
    assert _sources()['website_updates'] is None  # no lister: blank bullet to fill in

    quiet = load_newsletter_sources(_files().get, 2026, list_commits=lambda path, since, until: [])
    _, text = _text(build_newsletter_document(quiet))
    assert 'Website Updates\nNo website changes this week.\n' in text


def test_website_updates_window_is_the_newsletter_week_whenever_it_is_downloaded():
    week_10 = {
        'teams': [_team('GSA', 0, 1, [_player('NYJ', 'NE', True, '2026-11-13T01:15:00+00:00')])]
    }
    week_11 = {
        'teams': [_team('GSA', 0, 1, [_player('NYJ', 'MIA', True, '2026-11-20T01:15:00+00:00')])]
    }

    # Thursday night openers (Nov 12 and Nov 19 Eastern): Wednesday to Wednesday, midnight Eastern.
    window = (
        datetime(2026, 11, 11, 5, tzinfo=timezone.utc),
        datetime(2026, 11, 18, 5, tzinfo=timezone.utc),
    )
    for now in (
        datetime(2026, 11, 17, tzinfo=timezone.utc),
        datetime(2026, 11, 24, tzinfo=timezone.utc),
    ):
        assert website_updates_window(week_10, week_11, now) == window

    # Next week not published: 7 days from this week's start.
    assert website_updates_window(week_10, None) == window
    # No kickoffs at all: the 7 days before the download.
    now = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
    assert website_updates_window(None, None, now) == (now - timedelta(days=7), now)


def test_housekeeping_commits_are_left_out():
    subjects = [
        'Apply ruff formatting',
        'Fix ruff formatting to unblock CI',
        'Satisfy mypy in projections, data_fetcher, and json_scorer',
        'Fix checks that went red on main',
        'Fix mypy errors and stale UI tests so Tests can deploy Pages',
        'Derive the test values that grow with every scored week',
        'Bump astral-sh/setup-uv to 10.3.3',
        'Fix mobile formatting and add top half badges.',
        'Add Playoff Machine and Rooting Guide to Standings',
    ]
    commits = [_commit(str(i), s, f'2026-11-1{i}T00:00:00Z') for i, s in enumerate(subjects)]
    assert website_update_lines(commits) == [
        'Fix mobile formatting and add top half badges.',
        'Add Playoff Machine and Rooting Guide to Standings',
    ]


def _profile(abbrev, ppg, seed=None, qb=20.0, rb=20.0):
    return {
        'abbrev': abbrev,
        'seed': seed,
        'games': 15,
        'record': {'wins': 11, 'losses': 4, 'ties': 0},
        'ppg': ppg,
        'ppg_rank': 1,
        'pa_pg': 88.3,
        'last': [
            {'week': 13, 'opponent': 'NEW', 'score': 91.0, 'opp_score': 94.0, 'result': 'L'},
            {'week': 14, 'opponent': 'NEW', 'score': 134.0, 'opp_score': 72.0, 'result': 'W'},
            {'week': 15, 'opponent': 'NEW', 'score': 120.0, 'opp_score': 90.0, 'result': 'W'},
        ],
        'last_avg': 115.0,
        'last_delta': 14.8,
        'high': {'week': 14, 'opponent': 'S/T', 'score': 134.0, 'opp_score': 72.0, 'result': 'W'},
        'low': {'week': 12, 'opponent': 'NEW', 'score': 52.0, 'opp_score': 60.0, 'result': 'L'},
        'stdev': 21.1,
        'top_half': 11,
        'efficiency': 82.9,
        'bench_pg': 20.6,
        'mvps': [{'name': 'Josh Allen', 'position': 'QB', 'starts': 15, 'points': 390, 'ppg': 26}],
        'positions': {'QB': {'avg': qb, 'rank': 1}, 'RB': {'avg': rb, 'rank': 3}},
        'pedigree': {
            'wins': 5,
            'losses': 4,
            'ties': 0,
            'appearances': 5,
            'finals': 4,
            'titles': 1,
            'title_seasons': [2025],
        },
    }


def _playoff_files(pregame=True):
    files = _files()
    meta = files[f'{BASE}/meta.json']
    meta['schedule'][1] = {
        'week': 4,
        'is_playoffs': True,
        'matchups': [
            {'bracket': 'toilet_bowl', 'game': 'toilet_1', 'team1': 'S/T', 'team2': 'NEW'},
            {
                'bracket': 'playoffs',
                'game': 'semi_1',
                'team1': 'CGK',
                'team2': 'GSA',
                'seed1': 1,
                'seed2': 4,
            },
        ],
    }
    if pregame:
        # Stored from GSA's side: the newsletter flips it to match the schedule.
        files[f'{BASE}/pregame/week_4.json'] = {
            'matchups': [
                {
                    'team1': 'GSA',
                    'team2': 'CGK',
                    'breakdown': {
                        'team1': _profile('GSA', 91.5, 4, qb=30.0, rb=10.0),
                        'team2': _profile('CGK', 100.2, 1, qb=20.0, rb=20.5),
                        'head_to_head': {
                            'this_season': [
                                {'week': 3, 'score': 106.0, 'opp_score': 100.0, 'result': 'W'}
                            ],
                            'all_time': {'wins': 4, 'losses': 9, 'ties': 0},
                            'playoffs': {'wins': 1, 'losses': 0, 'ties': 0},
                            'avg_for': 70.3,
                            'avg_against': 91.9,
                            'last_meeting': None,
                        },
                        'position_edges': {
                            'team1': [{'position': 'QB', 'edge': 10.0}],
                            'team2': [{'position': 'RB', 'edge': 10.5}],
                        },
                        'carry_in': None,
                    },
                }
            ]
        }
    return files


def test_playoff_newsletter_breaks_down_each_matchup_in_bracket_order():
    _, text = _text(build_newsletter_document(_sources(_playoff_files())))

    assert 'Playoff Breakdown' in text
    semi = text.index('Semifinal: (1) Kaminska vs (4) Griff')
    toilet = text.index('Toilet Bowl: Spencer/Tim vs Pat/Sam')
    assert semi < toilet < text.index('Reminders and Requests')
    # The toilet bowl had no breakdown stored.
    assert 'Breakdown not generated yet.' in text[toilet:]

    section = text[semi:toilet]
    assert '(1) Kaminska\n(4) Griff\nRecord\n11-4\n11-4' in section
    assert 'Points per week\n100.2 (1st)\n91.5 (1st)' in section
    assert 'Last 3 scores\n91 L, 134 W, 120 W' in section
    assert 'Season high\n134 (Wk 14 vs Spencer/Tim)' in section
    assert 'Top-half weeks\n11 of 15' in section
    assert 'Lineup efficiency\n82.9%' in section
    assert 'Playoff record\n5-4 (5 trips)' in section
    assert 'Titles\n1 (2025)' in section

    # Flipped to Kaminska's side, the schedule's team1.
    assert 'This season: Griff won 106-100 (Wk 3)' in section
    assert 'All-time: Kaminska leads 9-4; average score Kaminska 91.9, Griff 70.3' in section
    assert 'In the playoffs: Kaminska 0-1 against Griff' in section
    assert 'QB\n20 (1st)\n30 (1st)\nGriff +10' in section
    assert 'RB\n20.5 (3rd)\n10 (3rd)\nKaminska +10.5' in section
    assert 'Kaminska edges: RB +10.5' in section
    assert 'Griff edges: QB +10' in section
    assert 'Kaminska MVPs: Josh Allen (QB) 26/wk' in section


def test_playoff_newsletter_without_pregame_notes_leaves_placeholders():
    _, text = _text(build_newsletter_document(_sources(_playoff_files(pregame=False))))
    assert 'Playoff Breakdown' in text
    assert text.count('Breakdown not generated yet.') == 2


def test_regular_season_newsletter_has_no_breakdown_and_skips_the_pregame_read():
    reads = []
    files = _files()

    def read(path):
        reads.append(path)
        return files.get(path)

    sources = load_newsletter_sources(read, 2026)
    _, text = _text(build_newsletter_document(sources))
    assert 'Playoff Breakdown' not in text
    assert 'Season in Review' not in text
    assert not any('/pregame/' in path for path in reads)


def test_final_newsletter_reviews_every_team_in_finish_order():
    files = _files()
    champion = {
        **_profile('CGK', 100.2, 1),
        'place': 1,
        'postseason': [
            {'week': 16, 'opponent': 'GSA', 'score': 106.0, 'opp_score': 70.0, 'result': 'W'},
            {'week': 17, 'opponent': 'S/T', 'score': 102.0, 'opp_score': 92.0, 'result': 'W'},
        ],
        'postseason_avg': 104.0,
    }
    runner_up = {**_profile('S/T', 98.5, 2, qb=5.0), 'place': 2, 'postseason': []}
    files[f'{BASE}/facts/week_3.json'] = {
        'headline': [],
        'season_profiles': {'teams': [champion, runner_up]},
    }
    _, text = _text(build_newsletter_document(_sources(files)))

    review = text[text.index('Season in Review') :]
    assert review.index('1st: (1) Kaminska') < review.index('2nd: (2) Spencer/Tim')
    assert 'Postseason\n106 W, 102 W (avg 104)' in review
    assert 'Last 3' not in review
    assert 'MVPs: Josh Allen (QB) 26/wk' in review
    assert 'Strengths: QB (1st, 20/wk), RB (3rd, 20/wk)' in review
