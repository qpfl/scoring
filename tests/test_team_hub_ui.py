import json
import re
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX = PROJECT_ROOT / 'web' / 'index.html'
WEB_APP = PROJECT_ROOT / 'web' / 'app.js'
WEB_STYLES = PROJECT_ROOT / 'web' / 'styles.css'


def evaluate_team_taxi_history(weeks: list[dict], live_roster: dict | None = None) -> dict:
    app = WEB_APP.read_text(encoding='utf-8')
    helper = app[app.index('function buildTeamTaxiHistory') : app.index('function renderTeams()')]
    script = f"""
{helper}
const result = buildTeamTaxiHistory(
    {json.dumps(weeks)},
    'GSA',
    {json.dumps(live_roster)}
);
process.stdout.write(JSON.stringify({{
    taxiPlayers: result.taxiPlayers,
    currentTaxiNames: [...result.currentTaxiNames],
}}));
"""
    result = subprocess.run(
        ['node', '-e', script],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def evaluate_team_transaction(transaction: dict) -> dict:
    app = WEB_APP.read_text(encoding='utf-8')
    date_helpers = app[
        app.index('function extractDateFromMessage') : app.index('function parseOldTradeMessage')
    ]
    legacy_trade_helpers = app[
        app.index('function parseOldTradeMessage') : app.index('function compactOwnerLabel')
    ]
    owner_helpers = app[
        app.index('const OWNER_TEAM_CODES') : app.index('function formatTradeTitle')
    ]
    team_transaction_helpers = app[
        app.index('function transactionAssets') : app.index('function renderTeamActivity')
    ]
    script = f"""
let data = {{teams: [{{abbrev: 'GSA', owner: 'Griffin Ansel'}}]}};
let sharedData = {{teams: data.teams}};
let currentTeam = 'GSA';
function formatDate(value) {{ return `formatted:${{value}}`; }}
function formatTransactionMessage() {{ return ''; }}
{date_helpers}
{legacy_trade_helpers}
{owner_helpers}
{team_transaction_helpers}
const transaction = {json.dumps(transaction)};
process.stdout.write(JSON.stringify({{
    summary: teamTransactionSummary(transaction),
    date: teamTransactionDateLabel(transaction),
}}));
"""
    result = subprocess.run(
        ['node', '-e', script],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def evaluate_compare_roster_order(roster: list[dict], points: dict[str, float]) -> dict:
    app = WEB_APP.read_text(encoding='utf-8')
    helper = app[
        app.index('function buildCompareTeam(') : app.index('function getCompareTeamPicks(')
    ]
    script = f"""
const ROSTER_POSITION_ORDER = ['QB', 'RB', 'WR', 'TE', 'K', 'D/ST', 'HC', 'OL'];
const LIVE_SEASON = 2026;
const data = {{
    season: LIVE_SEASON,
    is_historical: false,
    rosters: {{GSA: {json.dumps(roster)}}},
}};
const points = {json.dumps(points)};
function getTeamTotalPoints() {{ return 0; }}
function getPlayerSeasonPoints(name) {{ return points[name] || 0; }}
function getCompareTeamPicks() {{ return []; }}
{helper}
const team = buildCompareTeam('GSA', {{name: 'Test Team'}});
process.stdout.write(JSON.stringify(Object.fromEntries(
    Object.entries(team.byPosition).map(([position, players]) => [
        position,
        players.map(player => player.name),
    ])
)));
"""
    result = subprocess.run(
        ['node', '-e', script],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def test_team_pages_center_roster_hall_and_activity_without_a_team_home():
    html = WEB_INDEX.read_text(encoding='utf-8')

    for subview in ('roster', 'history', 'activity'):
        assert f'id="team-{subview}-tab"' in html
        assert f'id="team-{subview}-subview"' in html
    assert 'id="team-overview-tab"' not in html
    assert 'id="team-rivalries-tab"' not in html
    assert '>Team Home</button>' not in html
    assert 'data-subview="history">Hall of Fame' in html
    assert 'id="team-hub-header"' in html
    assert 'data-subview="all-rosters">All Rosters' in html
    assert 'data-subview="compare">Compare Teams' in html


def test_compare_teams_preserves_depth_chart_order_over_season_points():
    roster = [
        {'name': 'QB One', 'position': 'QB', 'nfl_team': 'BUF'},
        {'name': 'QB Two', 'position': 'QB', 'nfl_team': 'KC'},
        {'name': 'RB One', 'position': 'RB', 'nfl_team': 'PHI'},
        {'name': 'RB Two', 'position': 'RB', 'nfl_team': 'DET'},
    ]
    points = {'QB One': 10, 'QB Two': 100, 'RB One': 5, 'RB Two': 50}

    order = evaluate_compare_roster_order(roster, points)

    assert order['QB'] == ['QB One', 'QB Two']
    assert order['RB'] == ['RB One', 'RB Two']


def test_team_profiles_use_canonical_season_aware_destinations():
    app = WEB_APP.read_text(encoding='utf-8')

    assert "subview = 'roster'" in app
    assert "const destination = ['roster', 'history', 'activity'].includes(subview)" in app
    assert (
        'seasonAwareRoute(`#teams/${destination}/${encodeURIComponent(teamCode)}`, season)' in app
    )
    assert "const TEAM_HUB_SUBVIEWS = new Set(['roster', 'history', 'activity'])" in app


def test_current_roster_team_column_includes_each_players_bye_week():
    app = WEB_APP.read_text(encoding='utf-8')
    styles = WEB_STYLES.read_text(encoding='utf-8')

    assert 'nflTeamWithOpponentHtml(player.nfl_team, currentSeason === LIVE_SEASON)' in app
    assert 'nflTeamWithOpponentHtml(playerData.nfl_team, currentSeason === LIVE_SEASON)' in app
    assert 'if (!opponent) return nflTeamWithByeHtml(team, isLiveSeason);' in app
    assert '<span class="nfl-bye-week">· Bye ${byeWeek}</span>' in app
    assert '.nfl-bye-week {' in styles


def test_team_pages_reuse_hall_and_transaction_data_without_lore():
    app = WEB_APP.read_text(encoding='utf-8')

    assert 'function renderTeamHistory()' in app
    assert 'function renderTeamActivity()' in app
    assert 'return data.hall_of_fame?.team_hall_of_fame?.[currentTeam]' in app
    assert 'sharedData.transactions || data.transactions || []' in app
    assert 'function renderTeamOverview()' not in app
    assert 'function renderTeamRivalries()' not in app
    assert 'loreResource()' not in app


def test_current_taxi_squad_is_available_before_any_week_has_scores():
    result = evaluate_team_taxi_history(
        [],
        {
            'roster': [],
            'taxi_squad': [
                {'name': 'Taxi Rookie', 'position': 'RB', 'nfl_team': 'KC'},
            ],
        },
    )

    assert result == {
        'taxiPlayers': [
            {
                'name': 'Taxi Rookie',
                'position': 'RB',
                'nfl_team': 'KC',
                'weeks': {},
            }
        ],
        'currentTaxiNames': ['taxi rookie'],
    }


def test_current_taxi_squad_is_merged_with_weekly_taxi_history():
    result = evaluate_team_taxi_history(
        [
            {
                'week': 1,
                'matchups': [
                    {
                        'team1': {
                            'abbrev': 'GSA',
                            'taxi_squad': [
                                {
                                    'name': 'Former Taxi',
                                    'position': 'WR',
                                    'nfl_team': 'BUF',
                                    'score': 7.5,
                                }
                            ],
                        },
                        'team2': {'abbrev': 'CGK'},
                    }
                ],
            }
        ],
        {
            'roster': [],
            'taxi_squad': [
                {'name': 'Current Taxi', 'position': 'TE', 'nfl_team': 'PHI'},
            ],
        },
    )

    assert result == {
        'taxiPlayers': [
            {
                'name': 'Former Taxi',
                'position': 'WR',
                'nfl_team': 'BUF',
                'weeks': {'1': 7.5},
            },
            {
                'name': 'Current Taxi',
                'position': 'TE',
                'nfl_team': 'PHI',
                'weeks': {},
            },
        ],
        'currentTaxiNames': ['current taxi'],
    }

    app = WEB_APP.read_text(encoding='utf-8')
    assert 'normalizeTeamRoster(data.rosters[currentTeam])' in app
    assert (
        'buildTeamTaxiHistory(\n        weeksWithScores,\n        currentTeam,\n        liveRoster'
        in app
    )


def test_team_activity_summarizes_legacy_trade_for_selected_team():
    transaction = {
        'type': 'trade',
        'team': 'Trade between Anagh and Griff',
        'message': (
            '11/20/2025 | To Griff: | TE George Kittle (SF) | AST 2027 1st round waiver '
            '| To Anagh: | TE Dallas Goedert (PHI) | GSA 2027 2nd round taxi'
        ),
        'timestamp': '2025-01-01T00:00:00',
    }

    display = evaluate_team_transaction(transaction)

    assert display == {
        'summary': (
            'Trade with Anagh: received TE George Kittle (SF), '
            'AST 2027 1st round waiver; sent TE Dallas Goedert (PHI), '
            'GSA 2027 2nd round taxi.'
        ),
        'date': '11/20/2025',
    }


def test_team_activity_keeps_structured_trade_summary_and_timestamp():
    transaction = {
        'type': 'trade',
        'proposer': 'GSA',
        'partner': 'SLS',
        'proposer_gives': {'players': ['Sent Player'], 'picks': []},
        'proposer_receives': {'players': ['Received Player'], 'picks': []},
        'timestamp': '2026-08-24T12:34:56-07:00',
    }

    display = evaluate_team_transaction(transaction)

    assert display == {
        'summary': 'Trade with SLS: received Received Player; sent Sent Player.',
        'date': 'formatted:2026-08-24T12:34:56-07:00',
    }


def test_team_hall_keeps_detailed_records_and_owner_head_to_head_history():
    app = WEB_APP.read_text(encoding='utf-8')
    styles = WEB_STYLES.read_text(encoding='utf-8')
    start = app.index('function renderTeamHistory()')
    end = app.index('function teamHistoryData()', start)
    renderer = app[start:end]

    assert '<h2>Franchise Hall of Fame</h2>' in renderer
    assert 'class="team-hof-summary"' not in renderer
    assert 'Owner Statistics' in renderer
    assert 'Franchise Records' in renderer
    assert 'Head-to-Head Records' in renderer
    assert 'teamHistory.ownerHeadToHead' in renderer
    assert 'record.owner' in renderer
    assert 'record.opponent' in renderer
    assert '<details class="team-series-card ${result}">' in renderer
    assert 'record.matchups || []' in renderer
    assert 'data-h2h-season="${matchup.season}"' in renderer
    assert 'data-h2h-week="${matchup.week}"' in renderer
    assert 'Previous matchups between' in renderer
    assert '.team-series-matchups' in styles
    assert '.team-series-card[open]' in styles
    assert "e.target.closest('[data-h2h-season][data-h2h-week]')" in app
    assert 'if (season !== currentSeason) await loadData(season);' in app
    assert "history.pushState(null, '', seasonAwareRoute(`#matchups/week/${week}`, season));" in app
    assert '.team-hof-summary' not in styles


def test_team_pages_use_single_section_headings():
    app = WEB_APP.read_text(encoding='utf-8')

    decorative_headings = (
        'franchise page',
        'Permanent franchise record',
        'At a glance',
        'Since 2020',
        'Bragging rights',
        'Latest entries',
        'Roster movement',
        'Series, streaks, and titles',
        'Every opponent',
        'Moves and market',
        'Available now',
        'recorded moves</span>',
    )
    for heading in decorative_headings:
        assert heading not in app


def test_team_hall_links_to_roster_and_avoids_redundant_all_time_labels():
    app = WEB_APP.read_text(encoding='utf-8')
    start = app.index('function renderTeamHistory()')
    end = app.index('function teamHistoryData()', start)
    renderer = app[start:end]

    assert 'View roster' in renderer
    assert '(All-Time)' not in renderer
    assert 'Franchise Records' in renderer


def test_legacy_transaction_team_filter_uses_exact_owner_aliases():
    app = WEB_APP.read_text(encoding='utf-8')
    start = app.index('function txInvolvesTeam(')
    end = app.index('function getEffectiveTxType(', start)
    helper = app[start:end]

    assert "connor: 'CWR'" in app
    assert "'connor kaminska': 'CGK'" in app
    assert 'parseOldTradeMessage(cleanMessage)' in helper
    assert 'buildTxSearchText(tx).includes(teamLabel(abbrev)' not in helper


def test_legacy_team_hall_and_trade_block_links_are_preserved():
    app = WEB_APP.read_text(encoding='utf-8')

    assert 'route.path.match(/^history\\/teams' in app
    assert '`teams/history/${encodeURIComponent(team)}`' in app
    assert 'route.path.match(/^teams\\/tradeblock' in app
    assert '`teams/activity/${encodeURIComponent(team)}`' in app
    assert 'route.path.match(/^teams\\/(?:overview|rivalries)' in app
    assert "route.path.startsWith('history/lore')" in app


def test_team_pages_have_responsive_franchise_layouts():
    styles = WEB_STYLES.read_text(encoding='utf-8')

    assert '.team-hub-hero' in styles
    assert '.team-hub-season-summary' in styles
    assert '.team-series-grid' in styles
    assert '.team-activity-grid' in styles
    assert '@media (max-width: 700px)' in styles


def test_team_hall_uses_the_league_hall_of_fame_layout():
    app = WEB_APP.read_text(encoding='utf-8')
    start = app.index('function renderTeamHistory()')
    end = app.index('function teamHistoryData()', start)
    renderer = app[start:end]

    # A jump index over sections the page links to by id.
    assert '<nav class="hof-index" aria-label="Hall of Fame sections">' in renderer
    for section in (
        'team-hof-overview',
        'team-hof-seasons',
        'team-hof-records',
        'team-hof-head-to-head',
        'team-hof-owners',
    ):
        assert f"['{section}', " in renderer
    # All-time tiles, one season table and record cards instead of a card per season.
    assert 'teamHofOverviewHtml(franchise, allTime, teamBanners)' in renderer
    assert 'teamHofSeasonsHtml(franchise, allSeasonData)' in renderer
    assert "teamHofListCard('Highest Scoring Weeks'" in renderer
    assert "teamHofHeldCard('Hall of Shame'" in renderer
    assert 'Finishes by Year' not in renderer
    # Owners link to their League Hall of Fame profiles.
    assert 'hofOwnerLink(owner.ownerId' in renderer


def render_team_page(data_obj: dict, team_abbrev: str, byes: dict) -> str:
    """Run the real renderTeams() with DOM stubs and return the roster HTML it writes."""
    app = WEB_APP.read_text(encoding='utf-8')
    code = app[app.index('function offRosterScore') : app.index('function renderTeamHistory()')]
    script = f"""
const data = {json.dumps(data_obj)};
const byes = {json.dumps(byes)};
let currentTeam = {json.dumps(team_abbrev)};
const currentSeason = 2026;
const LIVE_SEASON = 2026;
const ROSTER_POSITION_ORDER = ['QB', 'RB', 'WR', 'TE', 'K', 'D/ST', 'HC', 'OL'];
const elements = {{}};
const document = {{
    getElementById: id => (elements[id] ??= {{
        innerHTML: '', textContent: '', style: {{}}, dataset: {{}},
        classList: {{ add() {{}}, remove() {{}}, toggle() {{}} }},
        querySelectorAll: () => [], querySelector: () => ({{}}), addEventListener() {{}},
    }}),
    querySelector: () => null,
    querySelectorAll: () => [],
}};
const floatMyTeam = teams => teams;
const myTeamClass = () => '';
const escapeHtml = value => String(value);
const centerActiveScrollableItem = () => {{}};
const normalizeTeamRoster = roster => ({{
    roster: roster.filter(p => !p.taxi), taxi_squad: roster.filter(p => p.taxi),
}});
const getPlayerStatus = (player, week) => byes[player.nfl_team] === week
    ? {{ status: 'bye', label: 'BYE' }} : {{ status: 'played', label: '' }};
const isPlayerScoreFinal = () => true;
const nflTeamWithOpponentHtml = nflTeam => `[${{nflTeam}}]`;
const playerProfileButton = name => name;
const teamProfileButton = abbrev => abbrev;
const playerInjuryBadge = () => '';
const rosterMetricCells = () => '';
{code}
renderTeamHubHeader = () => {{}};
renderTeams();
process.stdout.write(Object.values(elements).map(e => e.innerHTML).join('\\n'));
"""
    result = subprocess.run(['node', '-'], input=script, check=True, capture_output=True, text=True)
    return result.stdout


def team_page_row(html: str, name: str) -> tuple[str, list[str]]:
    row = next(r for r in re.findall(r'<tr.*?</tr>', html, re.S) if name in r)
    nfl_team = re.search(r'\[(\w+)\]', row).group(1)
    cells = re.findall(r'<td class="week-score[^"]*">(.*?)</td>', row, re.S)
    return nfl_team, [re.sub(r'<[^>]+>', '', cell) for cell in cells]


def test_team_page_follows_mid_season_nfl_trades():
    """The label is the newest NFL team; each week's bye is the team he was on then."""

    def week(num, nfl_team, score):
        entry = {'position': 'WR', 'nfl_team': nfl_team, 'score': score}
        return {
            'week': num,
            'has_scores': True,
            'matchups': [
                {
                    'team1': {
                        'abbrev': 'GSA',
                        'roster': [{'name': 'Active Mover', 'starter': True, **entry}],
                        'taxi_squad': [{'name': 'Taxi Mover', **entry}],
                    },
                    'team2': {'abbrev': 'CGK', 'roster': [], 'taxi_squad': []},
                }
            ],
        }

    data_obj = {
        'standings': [{'abbrev': 'GSA'}],
        # Traded ARI -> HOU after week 2, before HOU's week 3 bye and ARI's in week 4.
        'weeks': [week(1, 'ARI', 5), week(2, 'ARI', 6), week(3, 'HOU', 0), week(4, 'HOU', 9)],
        'rosters': {
            'GSA': [
                {'name': 'Active Mover', 'position': 'WR', 'nfl_team': 'KC'},
                {'name': 'Taxi Mover', 'position': 'WR', 'nfl_team': 'KC', 'taxi': True},
            ]
        },
    }

    # KC (the live roster's team, newer than any scored week) has its bye in week 1.
    html = render_team_page(data_obj, 'GSA', {'ARI': 4, 'HOU': 3, 'KC': 1})

    expected = ('KC', ['5', '6', 'BYE', '9', '20'])
    assert team_page_row(html, 'Active Mover') == expected
    assert team_page_row(html, 'Taxi Mover') == expected
