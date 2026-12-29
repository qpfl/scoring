import json

from qpfl import name_battles
from scripts import export_hall_of_fame as hof


def _team(abbrev, score):
    return {'abbrev': abbrev, 'total_score': score, 'name': abbrev, 'roster': []}


def _week(number, score_a, score_b):
    team_a = _team('CWR', score_a)
    team_b = _team('CGK', score_b)
    return {
        'week': number,
        'has_scores': True,
        'matchups': [{'team1': team_a, 'team2': team_b}],
    }


def test_live_season_loader_excludes_unfinished_weeks(tmp_path, monkeypatch):
    seasons_dir = tmp_path / 'seasons'
    weeks_dir = seasons_dir / '2026' / 'weeks'
    weeks_dir.mkdir(parents=True)
    (weeks_dir / 'week_1.json').write_text(json.dumps(_week(1, 80, 70)))
    (weeks_dir / 'week_2.json').write_text(json.dumps(_week(2, 12, 0)))
    (seasons_dir / '2026' / 'standings.json').write_text('[]')
    monkeypatch.setattr(hof, 'SEASONS_DIR', seasons_dir)

    season = hof.load_season_data(2026, current_season=2026, completed_through=1)

    assert [week['week'] for week in season['weeks']] == [1]
    rows = {row['abbrev']: row for row in season['standings']['standings']}
    assert rows['CWR']['wins'] == 1
    assert rows['CWR']['points_for'] == 80
    assert rows['CGK']['losses'] == 1
    assert season['regular_season_complete'] is False

    rivalry_records = hof.calculate_rivalry_records([season])
    team_hof = hof.calculate_team_hall_of_fame(
        [season], [], rivalry_records, franchise_abbrevs=['CWR']
    )['CWR']
    assert team_hof['allTime']['gamesPlayed'] == 1
    assert team_hof['allTime']['totalPoints'] == 80
    assert team_hof['seasons'][0]['highestScore']['week'] == 1


def test_season_loader_restores_taxi_scores_from_legacy_data(tmp_path, monkeypatch):
    seasons_dir = tmp_path / 'data' / 'seasons'
    weeks_dir = seasons_dir / '2025' / 'weeks'
    weeks_dir.mkdir(parents=True)
    split_week = _week(9, 80, 70)
    split_week['matchups'][0]['team1']['taxi_squad'] = [
        {'name': 'Mac Jones', 'position': 'QB', 'nfl_team': 'SF'}
    ]
    (weeks_dir / 'week_9.json').write_text(json.dumps(split_week))
    (seasons_dir / '2025' / 'standings.json').write_text('[]')

    legacy_week = _week(9, 80, 70)
    legacy_week['matchups'][0]['team1']['taxi_squad'] = [
        {'name': 'Mac Jones', 'position': 'QB', 'nfl_team': 'SF', 'score': 19}
    ]
    (tmp_path / 'data_2025.json').write_text(json.dumps({'weeks': [legacy_week]}))
    monkeypatch.setattr(hof, 'SEASONS_DIR', seasons_dir)
    monkeypatch.setattr(hof, 'WEB_DIR', tmp_path)

    season = hof.load_season_data(2025)

    taxi_player = season['weeks'][0]['matchups'][0]['team1']['taxi_squad'][0]
    assert taxi_player['score'] == 19
    player_taxi = season['player_weeks'][0]['matchups'][0]['team1']['taxi_squad'][0]
    assert player_taxi['score'] == 19


def test_completed_zero_score_is_valid_for_owner_standings():
    standings = hof.calculate_completed_standings([_week(1, 0, 7)], 2026)['standings']
    rows = {row['abbrev']: row for row in standings}
    assert rows['CWR']['losses'] == 1
    assert rows['CWR']['points_for'] == 0
    assert rows['CGK']['wins'] == 1


def test_jack_receives_cwr_owner_stats_only_from_2026():
    assert hof.get_owner_codes('CWR', 2025) == ['CWR']
    assert hof.get_owner_codes('CWR', 2026) == ['CWR', 'JTR']
    assert hof.get_owner_codes('CGK', 2026) == ['CGK']


def test_2026_cwr_results_are_credited_to_reardon_and_jack():
    season = {
        'season': 2026,
        'weeks': [],
        'standings': {
            'standings': [
                {
                    'abbrev': 'CWR',
                    'wins': 1,
                    'losses': 0,
                    'ties': 0,
                    'points_for': 80,
                    'points_against': 70,
                }
            ]
        },
        'regular_season_complete': False,
    }

    rows = {row['Code']: row for row in hof.calculate_owner_stats([season], [])}

    assert rows['CWR']['Record'] == '1-0'
    assert rows['JTR']['Record'] == '1-0'
    assert rows['JTR']['Seasons'] == '1'


def test_cwr_hof_labels_include_jack_only_from_2026():
    assert hof.add_season_coowner('Redacted Reardon', 'CWR', 2025) == 'Redacted Reardon'
    assert (
        hof.add_season_coowner('Redacted Reardon', 'CWR', 2026) == 'Redacted Reardon & Jack Reardon'
    )
    assert (
        hof.add_season_coowner('Redacted Reardon & Jack Reardon', 'CWR', 2026)
        == 'Redacted Reardon & Jack Reardon'
    )


def test_coowner_labels_use_full_names_and_ampersands(monkeypatch):
    monkeypatch.setattr(hof, '_SEASON_COOWNER_NAMES', {})
    season = {
        'season': 2025,
        'weeks': [
            {
                'week': 5,
                'has_scores': True,
                'matchups': [
                    {
                        'team1': _team('WJK', 100),
                        'team2': _team('J/J', 70),
                    }
                ],
            }
        ],
    }

    hof.update_season_coowner_names([season])

    assert hof.add_season_coowner('', 'S/T', 2025) == 'Spencer Yoder & Tim Grazier'
    assert hof.add_season_coowner('', 'J/J', 2025) == 'Joe Censored & Censored Ward'
    assert (
        hof.normalize_coowners_in_text('Spencer/Tim over Joe/Joe', 2025)
        == 'Spencer Yoder & Tim Grazier over Joe Censored & Censored Ward'
    )


def test_discover_seasons_includes_configured_current_year(tmp_path, monkeypatch):
    data_dir = tmp_path / 'data'
    seasons_dir = data_dir / 'seasons'
    seasons_dir.mkdir(parents=True)
    (data_dir / 'index.json').write_text(json.dumps({'seasons': [2025, 2024]}))
    (seasons_dir / '2023').mkdir()
    monkeypatch.setattr(hof, 'DATA_DIR', data_dir)
    monkeypatch.setattr(hof, 'SEASONS_DIR', seasons_dir)

    assert hof.discover_seasons(2026) == [2026, 2025, 2024, 2023]


def test_completed_week_defaults_to_last_safe_marker():
    existing = {'completed_through': {'2026': 8}}

    assert hof.resolve_completed_through(existing, 2026, None) == 8
    assert hof.resolve_completed_through(existing, 2026, 9) == 9
    assert hof.resolve_completed_through({}, 2026, None) == 0


def test_team_hof_combines_shared_franchise_seasons():
    team = _team('CWR/SLS', 91)
    team['roster'] = [
        {
            'name': 'A.J. Brown',
            'position': 'WR',
            'nfl_team': 'PHI',
            'score': 18,
            'starter': True,
        }
    ]
    opponent = _team('GSA', 80)
    season = {
        'season': 2021,
        'weeks': [
            {
                'week': 1,
                'has_scores': True,
                'matchups': [{'team1': team, 'team2': opponent}],
            }
        ],
        'standings': {'standings': [team, opponent]},
        'regular_season_complete': True,
    }
    rivalries = hof.calculate_rivalry_records([season])

    histories = hof.calculate_team_hall_of_fame(
        [season], [], rivalries, franchise_abbrevs=['CWR', 'SLS']
    )

    assert histories['CWR']['allTime']['wins'] == 1
    assert histories['SLS']['allTime']['wins'] == 1
    assert histories['CWR']['topPlayersByTotalPoints'][0]['name'] == 'A.J. Brown'


def test_team_hof_follows_franchise_seat_and_summarizes_previous_owners(monkeypatch):
    monkeypatch.setattr(hof, '_SEASON_COOWNER_NAMES', {})
    miles = _team('MPA', 90)
    ryan = _team('RPA', 70)
    opponent_2020 = _team('GSA', 80)
    opponent_2021 = _team('GSA', 75)
    seasons = [
        {
            'season': 2020,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': miles, 'team2': opponent_2020}],
                }
            ],
            'standings': {'standings': [miles, opponent_2020]},
            'regular_season_complete': True,
        },
        {
            'season': 2021,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': ryan, 'team2': opponent_2021}],
                }
            ],
            'standings': {'standings': [ryan, opponent_2021]},
            'regular_season_complete': True,
        },
    ]
    finishes = [{'year': '2020', 'results': ['Miles']}]
    rivalries = hof.calculate_rivalry_records(seasons)

    history = hof.calculate_team_hall_of_fame(
        seasons, finishes, rivalries, franchise_abbrevs=['RPA']
    )['RPA']

    assert [season['season'] for season in history['seasons']] == [2021, 2020]
    assert history['allTime']['gamesPlayed'] == 2
    owners = {owner['owner']: owner for owner in history['ownerStats']}
    assert owners['Miles']['wins'] == 1
    assert owners['Miles']['rings'] == 1
    assert owners['Ryan A.']['losses'] == 1


def test_owner_head_to_head_splits_transfers_and_merges_added_coowners(monkeypatch):
    monkeypatch.setattr(hof, '_SEASON_COOWNER_NAMES', {})

    def season(year, team_abbrev, opponent_abbrev, team_score, opponent_score):
        team = _team(team_abbrev, team_score)
        opponent = _team(opponent_abbrev, opponent_score)
        return {
            'season': year,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': team, 'team2': opponent}],
                }
            ],
            'standings': {'standings': [team, opponent]},
            'regular_season_complete': True,
        }

    seasons = [
        season(2020, 'GSA', 'JRW', 90, 80),
        season(2021, 'GSA', 'AST', 70, 85),
        season(2022, 'GSA', 'JDK', 95, 75),
        season(2023, 'GSA', 'J/J', 88, 82),
        season(2025, 'GSA', 'CWR', 91, 84),
        season(2026, 'GSA', 'CWR', 79, 86),
    ]
    history = hof.calculate_team_hall_of_fame(
        seasons,
        [],
        hof.calculate_rivalry_records(seasons),
        franchise_abbrevs=['GSA'],
    )['GSA']
    records = {
        (record['ownerId'], record['opponentId']): record for record in history['ownerHeadToHead']
    }

    assert records[('GSA', 'JRW')]['wins'] == 1
    assert records[('GSA', 'AST')]['losses'] == 1
    assert records[('GSA', 'JDK')]['wins'] == 2
    assert records[('GSA', 'CWR')]['wins'] == 1
    assert records[('GSA', 'CWR')]['losses'] == 1
    assert 'Jack Reardon' in records[('GSA', 'CWR')]['opponent']
    assert records[('GSA', 'CWR')]['matchups'] == [
        {
            'season': 2026,
            'week': 1,
            'teamScore': 79,
            'opponentScore': 86,
            'result': 'loss',
        },
        {
            'season': 2025,
            'week': 1,
            'teamScore': 91,
            'opponentScore': 84,
            'result': 'win',
        },
    ]


def test_owner_stats_merge_added_coowners_but_not_ownership_transfers(monkeypatch):
    monkeypatch.setattr(hof, '_SEASON_COOWNER_NAMES', {})
    seasons = [
        {
            'ownerId': 'JDK',
            'owner': 'Joe Kuhl',
            'season': 2022,
            'wins': 1,
            'losses': 0,
            'ties': 0,
            'totalPoints': 90,
            'gamesPlayed': 1,
            'seasonFinishes': [],
        },
        {
            'ownerId': 'JDK',
            'owner': 'Joe Kuhl & Joe Ward',
            'season': 2023,
            'wins': 0,
            'losses': 1,
            'ties': 0,
            'totalPoints': 80,
            'gamesPlayed': 1,
            'seasonFinishes': [],
        },
        {
            'ownerId': 'RCP',
            'owner': 'Ryan P.',
            'season': 2021,
            'wins': 0,
            'losses': 1,
            'ties': 0,
            'totalPoints': 70,
            'gamesPlayed': 1,
            'seasonFinishes': [],
        },
    ]

    owners = {owner['ownerId']: owner for owner in hof._summarize_owner_eras(seasons)}

    assert owners['JDK']['owner'] == 'Joe Kuhl & Joe Ward'
    assert owners['JDK']['seasons'] == [2022, 2023]
    assert owners['JDK']['wins'] == 1
    assert owners['JDK']['losses'] == 1
    assert owners['RCP']['seasons'] == [2021]


def test_player_career_profiles_join_seasons_draft_aliases_and_awards():
    patrick_2020 = _team('GSA', 80)
    patrick_2020['roster'] = [
        {
            'name': 'Patrick Mahomes',
            'position': 'QB',
            'nfl_team': 'KC',
            'score': 30,
            'starter': True,
        },
        {
            'name': 'Josh Allen',
            'position': 'QB',
            'nfl_team': 'BUF',
            'score': 35,
            'starter': True,
        },
    ]
    patrick_2021 = _team('GSA', 90)
    patrick_2021['roster'] = [
        {
            'name': 'Patrick Mahomes II',
            'position': 'QB',
            'nfl_team': 'KC',
            'score': 40,
            'starter': False,
        }
    ]
    seasons = [
        {
            'season': 2020,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': patrick_2020, 'team2': _team('CGK', 70)}],
                }
            ],
        },
        {
            'season': 2021,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': patrick_2021, 'team2': _team('CGK', 70)}],
                }
            ],
        },
    ]
    drafts = [
        {
            'name': 'Founding Draft',
            'rounds': [
                {'round': '1', 'picks': [{'pick': '5', 'team': 'Griff', 'player': 'P. Mahomes'}]}
            ],
        }
    ]
    rosters = {
        'GSA': [
            {
                'name': 'Patrick Mahomes II',
                'position': 'QB',
                'nfl_team': 'KC',
            }
        ]
    }

    profiles = hof.calculate_player_career_stats(
        seasons,
        drafts=drafts,
        current_rosters=rosters,
        award_entries=['2020 - Patrick Mahomes (GSA)'],
        player_birth_dates={'patrick mahomes': '1995-09-17'},
    )
    profile = profiles['Patrick Mahomes II']

    assert profile['aliases'] == ['P. Mahomes', 'Patrick Mahomes', 'Patrick Mahomes II']
    assert profile['total_points'] == 70
    assert profile['games'] == 2
    assert profile['starts'] == 1
    assert profile['seasons']['2020']['position_rank'] == 2
    assert profile['seasons']['2020']['owners'] == ['GSA']
    assert profile['awards'] == [{'year': 2020, 'title': 'QPFL MVP'}]
    assert profile['birth_date'] == '1995-09-17'


def test_season_owners_include_taxi_only_stints_in_chronological_order():
    stafford = {'name': 'Matthew Stafford', 'position': 'QB', 'nfl_team': 'LAR'}

    def week(number, owner, taxi=False):
        team = _team(owner, 100)
        player = {**stafford, 'score': 0 if taxi else 20, 'starter': not taxi}
        team['taxi_squad' if taxi else 'roster'] = [player]
        return {
            'week': number,
            'has_scores': True,
            'matchups': [{'team1': team, 'team2': _team('CGK', 90)}],
        }

    seasons = [
        {'season': 2024, 'weeks': [week(1, 'AYP'), week(8, 'GSA', taxi=True), week(12, 'RPA')]}
    ]

    profiles = hof.calculate_player_career_stats(seasons)

    assert profiles['Matthew Stafford']['seasons']['2024']['owners'] == ['AYP', 'GSA', 'RPA']


def test_taxi_weeks_count_toward_career_points_and_games_but_never_starts():
    hubbard = {'name': 'Chuba Hubbard', 'position': 'RB', 'nfl_team': 'CAR'}

    def week(number, score, taxi=False):
        team = _team('GSA', 100)
        player = {**hubbard, 'score': score}
        if taxi:
            team['taxi_squad'] = [player]
        else:
            team['roster'] = [{**player, 'starter': True}]
        return {
            'week': number,
            'has_scores': True,
            'matchups': [{'team1': team, 'team2': _team('CGK', 90)}],
        }

    seasons = [
        {'season': 2026, 'weeks': [week(1, 19, taxi=True), week(2, 12, taxi=True), week(3, 10)]}
    ]

    profile = hof.calculate_player_career_stats(seasons)['Chuba Hubbard']

    assert profile['total_points'] == 41
    assert profile['games'] == 3
    assert profile['starts'] == 1
    assert profile['seasons']['2026']['owners'] == ['GSA']


def test_placeholder_taxi_seasons_do_not_add_zero_point_games():
    """Spreadsheet-era taxi squads carry 0.0 placeholders, not real scores."""
    sanders = {'name': 'Miles Sanders', 'position': 'RB', 'nfl_team': 'PHI'}

    def week(number, taxi=False):
        team = _team('GSA', 100)
        if taxi:
            team['taxi_squad'] = [{**sanders, 'score': 0.0}]
        else:
            team['roster'] = [{**sanders, 'score': 15, 'starter': True}]
        return {
            'week': number,
            'has_scores': True,
            'matchups': [{'team1': team, 'team2': _team('CGK', 90)}],
        }

    seasons = [{'season': 2022, 'weeks': [week(1), week(2, taxi=True), week(3, taxi=True)]}]

    assert not hof.season_has_taxi_scores(seasons[0]['weeks'])
    profile = hof.calculate_player_career_stats(seasons)['Miles Sanders']
    assert profile['games'] == 1
    assert profile['total_points'] == 15


def test_player_identity_resolves_multi_initial_draft_aliases_without_conflating_names():
    profiles = {'a j brown': {}, 'antonio brown': {}}

    assert hof._resolve_player_key('AJ Brown', profiles) == 'a j brown'
    assert hof._resolve_player_key('A. Brown', profiles) == 'a brown'


def test_defense_and_offensive_line_with_same_team_name_have_separate_profiles():
    defense = {
        'name': 'Buffalo Bills',
        'position': 'D/ST',
        'nfl_team': 'BUF',
        'score': 8,
        'starter': True,
    }
    offensive_line = {
        'name': 'Buffalo Bills',
        'position': 'OL',
        'nfl_team': 'BUF',
        'score': 3,
        'starter': True,
    }
    team_a = _team('CGK', 8)
    team_a['roster'] = [defense]
    team_b = _team('SLS', 3)
    team_b['roster'] = [offensive_line]
    seasons = [
        {
            'season': 2025,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': team_a, 'team2': team_b}],
                }
            ],
        }
    ]
    rosters = {'CGK': [defense], 'SLS': [offensive_line]}

    profiles = hof.calculate_player_career_stats(seasons, current_rosters=rosters)

    assert profiles['Buffalo Bills (D/ST)']['position'] == 'D/ST'
    assert profiles['Buffalo Bills (D/ST)']['total_points'] == 8
    assert profiles['Buffalo Bills (OL)']['position'] == 'OL'
    assert profiles['Buffalo Bills (OL)']['total_points'] == 3


def test_legacy_def_position_is_published_as_dst():
    defense = {
        'name': 'Atlanta Falcons',
        'position': 'DEF',
        'nfl_team': 'ATL',
        'score': 7,
        'starter': False,
    }
    team = _team('WJK', 0)
    team['taxi_squad'] = [defense]
    seasons = [
        {
            'season': 2025,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': team, 'team2': _team('CGK', 0)}],
                }
            ],
        }
    ]

    profile = hof.calculate_player_career_stats(seasons)['Atlanta Falcons (D/ST)']

    assert profile['position'] == 'D/ST'
    assert profile['franchise_stints'][0]['points'] == 0


def test_player_profiles_keep_separate_franchise_acquisition_stints():
    def player_week(season, week, team_abbrev, score):
        team = _team(team_abbrev, score)
        team['roster'] = [
            {
                'name': 'CeeDee Lamb',
                'position': 'WR',
                'nfl_team': 'DAL',
                'score': score,
                'starter': True,
            }
        ]
        return {
            'season': season,
            'weeks': [
                {
                    'week': week,
                    'has_scores': True,
                    'matchups': [{'team1': team, 'team2': _team('CGK', 0)}],
                }
            ],
        }

    seasons = [
        player_week(2020, 1, 'GSA', 10),
        player_week(2021, 1, 'GSA', 20),
        player_week(2021, 2, 'WJK', 30),
        player_week(2022, 1, 'GSA', 40),
        player_week(2022, 2, 'CWR', 50),
    ]
    rosters = {
        'CWR': [
            {
                'name': 'CeeDee Lamb',
                'position': 'WR',
                'nfl_team': 'DAL',
            }
        ]
    }

    profile = hof.calculate_player_career_stats(seasons, current_rosters=rosters)['CeeDee Lamb']
    stints = profile['franchise_stints']

    assert [(stint['teams'], stint['points']) for stint in stints] == [
        (['GSA'], 30),
        (['WJK'], 30),
        (['GSA'], 40),
        (['CWR'], 50),
    ]
    assert stints[0]['weekly_points'] == [[2020, 1, 10], [2021, 1, 20]]
    assert stints[-1]['ongoing'] is True


def test_player_franchise_stints_count_only_started_points():
    team = _team('AST', 80)
    team['taxi_squad'] = [
        {
            'name': 'Mac Jones',
            'position': 'QB',
            'nfl_team': 'SF',
            'score': 19,
        }
    ]
    seasons = [
        {
            'season': 2025,
            'weeks': [
                {
                    'week': 9,
                    'has_scores': True,
                    'matchups': [{'team1': team, 'team2': _team('CGK', 70)}],
                }
            ],
        }
    ]

    profile = hof.calculate_player_career_stats(seasons)['Mac Jones']

    # A week on the taxi squad is an appearance for the stint, but points put
    # up there never counted for the team, so they score nothing.
    stint = profile['franchise_stints'][0]
    assert stint['games'] == 1
    assert stint['starts'] == 0
    assert stint['points'] == 0
    assert stint['weekly_points'] == []


def test_shared_2021_teams_preserve_both_franchise_codes_in_stints():
    team_2020 = _team('CWR', 10)
    team_2020['roster'] = [
        {'name': 'Michael Thomas', 'position': 'WR', 'score': 10, 'starter': True}
    ]
    team_2021 = _team('CWR/SLS', 5)
    team_2021['roster'] = [
        {'name': 'Michael Thomas', 'position': 'WR', 'score': 5, 'starter': True}
    ]
    seasons = [
        {
            'season': 2020,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': team_2020, 'team2': _team('CGK', 0)}],
                }
            ],
        },
        {
            'season': 2021,
            'weeks': [
                {
                    'week': 1,
                    'has_scores': True,
                    'matchups': [{'team1': team_2021, 'team2': _team('GSA', 0)}],
                }
            ],
        },
    ]

    profile = hof.calculate_player_career_stats(seasons)['Michael Thomas']
    stint = profile['franchise_stints'][0]

    assert stint['teams'] == ['CWR', 'SLS']
    assert stint['points'] == 15
    assert stint['weekly_points'][-1][-1] == 'CWR/SLS'


def _lineup_team(abbrev, starter_score, bench_score):
    return {
        'abbrev': abbrev,
        'name': abbrev,
        'total_score': starter_score,
        'roster': [
            {
                'name': f'{abbrev} Starter',
                'position': 'QB',
                'score': starter_score,
                'starter': True,
            },
            {'name': f'{abbrev} Bench', 'position': 'QB', 'score': bench_score, 'starter': False},
        ],
    }


def test_perfect_lineups_count_per_owner_with_most_recent(monkeypatch):
    monkeypatch.setattr(
        hof,
        'OWNER_NAMES',
        {**hof.OWNER_NAMES, 'GSA': 'Griff', 'JRW': 'Joe W.', 'JDK': 'Joe K.'},
    )

    def week(number, home, away, gsa, other):
        return {
            'week': number,
            'has_scores': True,
            'matchups': [{'team1': _lineup_team(home, *gsa), 'team2': _lineup_team(away, *other)}],
        }

    seasons = [
        # J/J credits both Joes, and S/T both Spencer and Tim, each on their own row.
        {
            'season': 2023,
            'weeks': [
                week(3, 'GSA', 'J/J', (20, 10), (30, 15)),
                week(4, 'GSA', 'S/T', (5, 10), (30, 15)),
            ],
        },
        {
            'season': 2022,
            'weeks': [
                week(1, 'GSA', 'JRW', (20, 5), (30, 10)),
                # Unscored bench player: the game can't be judged either way.
                {
                    'week': 2,
                    'has_scores': True,
                    'matchups': [
                        {
                            'team1': {
                                **_lineup_team('GSA', 20, 5),
                                'roster': [
                                    {'name': 'A', 'position': 'QB', 'score': 20, 'starter': True},
                                    {
                                        'name': 'B',
                                        'position': 'QB',
                                        'score': None,
                                        'starter': False,
                                    },
                                ],
                            },
                            'team2': _lineup_team('JDK', 10, 40),
                        }
                    ],
                },
            ],
        },
    ]

    rows = {r['code']: r for r in hof.calculate_perfect_lineups(seasons)}

    assert {code: (r['count'], r['games']) for code, r in rows.items()} == {
        'GSA': (2, 3),
        'JRW': (2, 2),
        'JDK': (1, 2),
        'SRY': (1, 1),
        'TJG': (1, 1),
    }
    assert rows['SRY']['owner'] == hof.OWNER_NAMES['SRY']
    assert rows['JDK']['owner'] == 'Joe K.'
    # The most recent game links by the team code it was played under.
    assert rows['JRW']['latest'] == {
        'season': 2023,
        'week': 3,
        'week_label': 'Week 3',
        'abbrev': 'J/J',
        'score': 30.0,
    }
    assert (rows['GSA']['latest']['season'], rows['GSA']['latest']['week']) == (2023, 3)


def test_awards_sort_newest_first_with_the_mvp_and_ring_leading():
    awards = hof.sort_awards(
        [
            {'year': 2023, 'title': 'Second-Team All-QPFL'},
            {'year': 2024, 'title': 'Top QB'},
            {'year': 2024, 'title': 'First-Team All-QPFL'},
            {'year': 2024, 'title': 'QPFL Champion'},
            {'year': 2024, 'title': 'QPFL MVP'},
            {'year': 2024, 'title': 'QPFL MVP'},
        ]
    )
    assert awards == [
        {'year': 2024, 'title': 'QPFL MVP'},
        {'year': 2024, 'title': 'QPFL Champion'},
        {'year': 2024, 'title': 'First-Team All-QPFL'},
        {'year': 2024, 'title': 'Top QB'},
        {'year': 2023, 'title': 'Second-Team All-QPFL'},
    ]


def test_champion_stats_give_the_regular_season_and_the_title_run():
    def game(week, bracket, champ_score, opp_score, opp='RPA'):
        return {
            'week': week,
            'has_scores': True,
            'matchups': [
                {
                    'bracket': bracket,
                    'team1': _team('GSA', champ_score),
                    'team2': _team(opp, opp_score),
                }
            ],
        }

    season_data = {
        'season': 2024,
        'weeks': [
            game(1, None, 100, 90),
            game(2, None, 80, 95),
            game(3, None, 70, 70),
            game(16, 'playoffs', 116, 102, 'S/T'),
            game(17, 'championship', 110, 74, 'CGK'),
        ],
    }

    stats = hof.calculate_champion_stats(season_data, 'GSA', 2024)

    assert stats['record'] == '1-1-1'
    assert [
        (g['round'], g['week_label'], g['opponent'], g['score']) for g in stats['playoffs']
    ] == [
        ('Semifinal', 'Semi-Finals', 'S/T', 116),
        ('Final', 'Championship Week', 'CGK', 110),
    ]


def test_spencer_is_credited_for_his_season_with_kaminska():
    assert hof.get_owner_codes('CGK/SRY', 2021) == ['CGK', 'SRY']
    # Stephen likewise co-owned CWR/SLS in 2021 before his own SLS.
    assert hof.get_owner_codes('CWR/SLS', 2021) == ['CWR', 'SLS']
    assert hof.get_owner_codes('S/T', 2022) == ['SRY', 'TJG']

    def season(year, abbrev, score, opp_score):
        weeks = [_week(1, score, opp_score)]
        weeks[0]['matchups'][0]['team1']['abbrev'] = abbrev
        return {
            'season': year,
            'weeks': weeks,
            'standings': hof.calculate_completed_standings(weeks, year),
            'regular_season_complete': True,
        }

    rows = {
        row['Code']: row
        for row in hof.calculate_owner_stats(
            [season(2021, 'CGK/SRY', 90, 80), season(2022, 'S/T', 70, 100)], []
        )
    }

    # Spencer and Tim are separate rows; only Spencer has the 2021 season.
    assert 'S/T' not in rows
    assert (rows['SRY']['Seasons'], rows['SRY']['Record']) == ('2', '1-1')
    assert (rows['TJG']['Seasons'], rows['TJG']['Record']) == ('1', '0-1')


def _filler_week(number):
    return {'week': number, 'has_scores': True, 'matchups': []}


def _battle(battle_id, a, b):
    return name_battles.Battle(
        id=battle_id,
        name=battle_id,
        affects_first_name=False,
        combatants={x: {'win': x, 'lose': f'Redacted {x}'} for x in (a, b)},
    )


def test_redactings_total_every_run_and_keep_the_longest():
    seasons = [
        # CWR wins week 1, so CGK is redacted from week 2.
        {'season': 2024, 'weeks': [_week(1, 80, 70), _filler_week(2), _filler_week(3)]},
        # Another CWR win extends it; the week 3 win ends it, that week included.
        # CWR wins straight back in week 4, starting a second CGK run.
        {
            'season': 2025,
            'weeks': [_week(1, 90, 60), _filler_week(2), _week(3, 50, 75), _week(4, 80, 70)],
        },
        # A 0 is a missing lineup, not a loss.
        {'season': 2026, 'weeks': [_week(1, 0, 70), _filler_week(2)]},
    ]

    assert hof.calculate_redactings(seasons, [_battle('connor', 'CGK', 'CWR')]) == [
        {
            'id': 'connor',
            'name': 'connor',
            'owners': [
                {
                    'abbrev': 'CGK',
                    'name': 'Redacted CGK',
                    'total_weeks': 7,
                    'longest': {
                        'weeks': 5,
                        'start': {'season': 2024, 'week': 2},
                        'end': {'season': 2025, 'week': 3},
                        'ongoing': False,
                    },
                },
                {
                    'abbrev': 'CWR',
                    'name': 'Redacted CWR',
                    'total_weeks': 1,
                    'longest': {
                        'weeks': 1,
                        'start': {'season': 2025, 'week': 4},
                        'end': {'season': 2025, 'week': 4},
                        'ongoing': False,
                    },
                },
            ],
        }
    ]


def test_redactings_follow_managers_across_team_codes():
    game = {'team1': _team('JDK', 90), 'team2': _team('WJK', 80)}
    rematch = {'team1': _team('J/J', 70), 'team2': _team('WJK', 80)}
    seasons = [
        {'season': 2023, 'weeks': [{'week': 1, 'matchups': [game]}, _filler_week(2)]},
        {'season': 2024, 'weeks': [{'week': 1, 'matchups': [rematch]}, _filler_week(2)]},
    ]

    [battle] = hof.calculate_redactings(seasons, [_battle('kuhl', 'WJK', 'J/J')])

    totals = {owner['abbrev']: owner['total_weeks'] for owner in battle['owners']}
    assert totals == {'WJK': 2, 'J/J': 1}
    assert [o['longest']['ongoing'] for o in battle['owners']] == [False, True]


def test_redactings_skip_battles_not_yet_fought():
    seasons = [{'season': 2024, 'weeks': [_filler_week(1)]}]
    assert hof.calculate_redactings(seasons, [_battle('connor', 'CGK', 'CWR')]) == []
