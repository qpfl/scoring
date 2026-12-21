"""Build the commissioner's weekly newsletter template as a Word document.

The template mirrors the league's hand-assembled newsletter: standings up top,
the latest results and their "By the Numbers" notes, next week's matchups, the
NFL's primetime games and byes, then empty sections for the commissioner's own
write-up.

Everything comes from the same web JSON the site renders (meta, standings, week
files, and the weekly facts from scripts/export_weekly_facts.py), and the .docx is written as raw WordprocessingML so the Vercel
runtime needs no extra dependency.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from io import BytesIO
from xml.sax.saxutils import escape

try:
    from zoneinfo import ZoneInfo

    EASTERN = ZoneInfo('America/New_York')
except Exception:  # pragma: no cover - tzdata missing on the runtime
    EASTERN = timezone(timedelta(hours=-4))

DOCX_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
FIRST_SEASON = 2020  # Vol. I

# The names the newsletter has always used; anyone missing falls back to owner
# first names joined with "/".
NEWSLETTER_NAMES = {
    'GSA': 'Griff',
    'RPA': 'Ryan',
    'CGK': 'Kaminska',
    'CWR': 'Redacted/Jack',
    'S/T': 'Spencer/Tim',
    'J/J': 'Joe/Joe',
    'SLS': 'Stephen',
    'AYP': 'Arnav',
    'AST': 'Anagh',
    'WJK': 'Bill',
}

# Duplicated from qpfl/constants.py: Vercel functions can't import qpfl.
# Rosters spell a few NFL teams two ways; one game must not be listed twice.
# The league's codes are JAC and LAR (qpfl.constants).
NFL_TEAM_ALIASES = {'LA': 'LAR', 'JAX': 'JAC'}

NFL_TEAM_NAMES = {
    'ARI': 'Arizona Cardinals',
    'ATL': 'Atlanta Falcons',
    'BAL': 'Baltimore Ravens',
    'BUF': 'Buffalo Bills',
    'CAR': 'Carolina Panthers',
    'CHI': 'Chicago Bears',
    'CIN': 'Cincinnati Bengals',
    'CLE': 'Cleveland Browns',
    'DAL': 'Dallas Cowboys',
    'DEN': 'Denver Broncos',
    'DET': 'Detroit Lions',
    'GB': 'Green Bay Packers',
    'HOU': 'Houston Texans',
    'IND': 'Indianapolis Colts',
    'JAC': 'Jacksonville Jaguars',
    'JAX': 'Jacksonville Jaguars',
    'KC': 'Kansas City Chiefs',
    'LV': 'Las Vegas Raiders',
    'LAC': 'Los Angeles Chargers',
    'LA': 'Los Angeles Rams',
    'LAR': 'Los Angeles Rams',
    'MIA': 'Miami Dolphins',
    'MIN': 'Minnesota Vikings',
    'NE': 'New England Patriots',
    'NO': 'New Orleans Saints',
    'NYG': 'New York Giants',
    'NYJ': 'New York Jets',
    'PHI': 'Philadelphia Eagles',
    'PIT': 'Pittsburgh Steelers',
    'SF': 'San Francisco 49ers',
    'SEA': 'Seattle Seahawks',
    'TB': 'Tampa Bay Buccaneers',
    'TEN': 'Tennessee Titans',
    'WAS': 'Washington Commanders',
}

# Paths whose changes are visible on the site. Commits that only touch data
# (scores, lineups, trades, avatars) are the league running, not the site
# changing, so they stay out of the newsletter's "Website Updates" list.
WEBSITE_CODE_PATHS = (
    'web/app.js',
    'web/index.html',
    'web/styles.css',
    'web/ads.js',
    'web/preview.html',
    'web/api-config.js',
    'api',
    'qpfl',
    'scripts',
)
WEBSITE_UPDATES_DAYS = 7
# Commits that keep the repo healthy but change nothing a manager would see.
HOUSEKEEPING_PATTERNS = re.compile(
    r'\b(ruff|mypy|lint(ing)?|dependabot|dependenc(y|ies)|tests?|test failures)\b'
    r'|\bCI\b|\bchecks? (that )?(went red|failing|failed)|^bump\b|^chore\b',
    re.IGNORECASE,
)

ROMAN = [(10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')]
STANDINGS_COLUMNS = [
    ('Team', 3735),
    ('Rank Points', 1500),
    ('Wins', 795),
    ('Top Half', 1125),
    ('PF', 1065),
    ('PA', 1140),
]


# --------------------------------------------------------------------------- #
# Data selection
# --------------------------------------------------------------------------- #


def load_newsletter_sources(
    read: Callable[[str], object],
    season: int,
    list_commits: Callable[[str, datetime, datetime], list[dict]] | None = None,
    now: datetime | None = None,
) -> dict:
    """Gather the JSON the newsletter needs. `read(path)` returns parsed JSON or
    None when the file doesn't exist.

    `list_commits(path, since, until)` returns GitHub API commit objects on the
    default branch touching `path` in that window; it feeds the "Website Updates"
    bullets. Without it, or if it fails, that section is left blank to fill in by
    hand.

    The results week is the latest week whose games are all final (standings only
    count those), and the preview week is the one after it.
    """
    base = f'web/data/seasons/{season}'
    meta = read(f'{base}/meta.json')
    standings = read(f'{base}/standings.json')
    if not isinstance(meta, dict) or not isinstance(standings, dict):
        raise ValueError(f'{season} season data was not found')

    weeks: dict[int, dict | None] = {}

    def week(number: int) -> dict | None:
        if number < 1:
            return None
        if number not in weeks:
            data = read(f'{base}/weeks/week_{number}.json')
            weeks[number] = data if isinstance(data, dict) else None
        return weeks[number]

    current = int(meta.get('current_week') or 0)
    current_data = week(current)
    if current_data and current_data.get('has_scores') and current_data.get('games_final'):
        results_week = current
    else:
        results_week = current - 1

    facts = read(f'{base}/facts/week_{results_week}.json') if results_week > 0 else None
    # Playoff previews carry per-team stat breakdowns (scripts/export_pregame.py).
    upcoming_entry = _schedule_entry(meta, results_week + 1)
    pregame = (
        read(f'{base}/pregame/week_{results_week + 1}.json')
        if upcoming_entry and upcoming_entry.get('is_playoffs')
        else None
    )

    return {
        'season': season,
        'meta': meta,
        'standings': standings,
        'results_week': results_week,
        'results': week(results_week),
        'facts': facts if isinstance(facts, dict) else None,
        'upcoming_week': results_week + 1,
        'upcoming': week(results_week + 1),
        'pregame': pregame if isinstance(pregame, dict) else None,
        'website_updates': _load_website_updates(
            list_commits,
            website_updates_window(week(results_week), week(results_week + 1), now),
        ),
    }


def _first_kickoff(week_data: dict | None) -> datetime | None:
    kickoffs = []
    for team in (week_data or {}).get('teams') or []:
        for player in (team.get('roster') or []) + (team.get('taxi_squad') or []):
            try:
                kickoffs.append(datetime.fromisoformat(player['kickoff']))
            except (KeyError, TypeError, ValueError):
                continue
    return min(kickoffs) if kickoffs else None


def _wednesday_before(kickoff: datetime) -> datetime:
    """Midnight Eastern starting the Wednesday on or before `kickoff`: newsletters
    are due Wednesday, so that's where one newsletter's week ends and the next begins."""
    local = kickoff.astimezone(EASTERN)
    day = local.date() - timedelta(days=(local.weekday() - 2) % 7)
    return datetime(day.year, day.month, day.day, tzinfo=EASTERN).astimezone(timezone.utc)


def website_updates_window(
    results: dict | None, upcoming: dict | None, now: datetime | None = None
) -> tuple[datetime, datetime]:
    """The newsletter week the results week belongs to: from the Wednesday
    before its first kickoff to the Wednesday before the next week's. Back-to-back
    newsletters share a boundary, so each change is listed exactly once whatever
    day the template is downloaded. Missing kickoffs fall back to 7 days."""
    span = timedelta(days=WEBSITE_UPDATES_DAYS)
    start_kickoff, end_kickoff = _first_kickoff(results), _first_kickoff(upcoming)
    start = _wednesday_before(start_kickoff) if start_kickoff else None
    end = _wednesday_before(end_kickoff) if end_kickoff else None
    if start and end and end > start:
        return start, end
    if start:
        return start, start + span
    if end:
        return end - span, end
    now = now or datetime.now(timezone.utc)
    return now - span, now


def _load_website_updates(
    list_commits: Callable[[str, datetime, datetime], list[dict]] | None,
    window: tuple[datetime, datetime],
) -> list[str] | None:
    if list_commits is None:
        return None
    since, until = window
    commits: list[dict] = []
    try:
        for path in WEBSITE_CODE_PATHS:
            commits.extend(list_commits(path, since, until) or [])
    except Exception as e:  # the rest of the newsletter is still worth having
        print(f'Website updates unavailable: {e}')
        return None
    return website_update_lines(commits)


def website_update_lines(commits: list[dict]) -> list[str]:
    """One bullet per code commit, oldest first: the commit's subject line.
    Merges, housekeeping (formatting, lint, CI, tests, dependency bumps) and
    duplicates (a commit touching several paths) are dropped."""
    seen: set[str] = set()
    dated: list[tuple[str, str]] = []
    for commit in commits:
        if not isinstance(commit, dict):
            continue
        sha = commit.get('sha')
        if not sha or sha in seen or len(commit.get('parents') or []) > 1:
            continue
        seen.add(sha)
        detail = commit.get('commit') or {}
        subject = str(detail.get('message') or '').strip().split('\n', 1)[0].strip()
        if (
            not subject
            or subject.lower().startswith('merge ')
            or HOUSEKEEPING_PATTERNS.search(subject)
        ):
            continue
        when = str((detail.get('committer') or detail.get('author') or {}).get('date') or '')
        dated.append((when, subject))
    dated.sort(key=lambda item: item[0])
    lines: list[str] = []
    for _when, subject in dated:
        if subject not in lines:
            lines.append(subject)
    return lines


# --------------------------------------------------------------------------- #
# Content helpers
# --------------------------------------------------------------------------- #


def _roman(number: int) -> str:
    out = ''
    for value, numeral in ROMAN:
        while number >= value:
            out += numeral
            number -= value
    return out or 'I'


def _number(value) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return ''
    return str(int(value)) if value.is_integer() else f'{value:g}'


def short_names(meta: dict) -> dict[str, str]:
    names = {}
    for team in meta.get('teams', []):
        abbrev = team.get('abbrev')
        if not abbrev:
            continue
        owners = str(team.get('owner') or '').split('&')
        fallback = '/'.join(owner.split()[0] for owner in owners if owner.split()) or abbrev
        names[abbrev] = NEWSLETTER_NAMES.get(abbrev, fallback)
    return names


def _schedule_entry(meta: dict, week: int) -> dict | None:
    for entry in meta.get('schedule', []):
        if entry.get('week') == week:
            return entry
    return None


def _week_label(entry: dict | None, week: int) -> str:
    if entry and entry.get('is_playoffs'):
        return f'Playoffs, Week {week}'
    if entry and entry.get('is_rivalry'):
        return f'Rivalry Week {week}'
    return f'Week {week}'


def _team_label(team, names: dict[str, str]) -> str:
    if isinstance(team, dict):
        team = team.get('abbrev') or team.get('name')
    if not team:
        return 'TBD'
    return names.get(team, str(team))


def _result_lines(
    week_data: dict | None, names: dict[str, str]
) -> list[list[tuple[str, bool, bool]]]:
    """Each matchup as runs of (text, bold, italic): winner listed first and
    bolded, top-half scorers italicized."""
    if not week_data:
        return []
    teams = week_data.get('teams') or []
    half = len(teams) // 2 or 1
    lines = []
    for matchup in week_data.get('matchups') or []:
        one, two = matchup.get('team1') or {}, matchup.get('team2') or {}
        s1, s2 = float(one.get('total_score') or 0), float(two.get('total_score') or 0)
        if s2 > s1:
            one, two, s1, s2 = two, one, s2, s1
        runs = []
        for index, (team, score) in enumerate(((one, s1), (two, s2))):
            won = index == 0 and s1 > s2
            top_half = 0 < int(team.get('score_rank') or 0) <= half
            if index:
                runs.append((', ', False, False))
            runs.append((_team_label(team, names), won, top_half))
            runs.append((f' {_number(score)}', False, False))
        lines.append(runs)
    return lines


FACT_TOKEN = re.compile(r'\{(team|has|is):([^}]+)\}')
PLURAL_VERBS = {'has': 'have', 'is': 'are'}


def _fact_lines(facts: dict | None, names: dict[str, str]) -> list[str]:
    """Headline facts with `{team:X}` tokens swapped for newsletter names and
    `{has:X}`/`{is:X}` for verbs that agree with them ("Spencer/Tim have").
    Mirrors qpfl.weekly_facts.render, which Vercel functions can't import."""

    def swap(match: re.Match) -> str:
        kind, abbrev = match.group(1), match.group(2)
        name = names.get(abbrev, abbrev)
        if kind == 'team':
            return name
        plural = '/' in name or '&' in name or ' and ' in name
        return PLURAL_VERBS[kind] if plural else kind

    lines = []
    for fact in (facts or {}).get('headline') or []:
        template = fact.get('template') if isinstance(fact, dict) else None
        if template:
            lines.append(FACT_TOKEN.sub(swap, template))
    return lines


def _nfl_lines(week_data: dict | None) -> list[str]:
    """Primetime/international games and byes, reconstructed from the NFL
    opponent and kickoff stamped on every rostered player."""
    if not week_data:
        return ['Thursday Night Football: ', 'Monday Night Football: ', 'Bye Weeks: ']

    games: dict[tuple[str, str], datetime] = {}
    playing: set[str] = set()
    byes: set[str] = set()
    for team in week_data.get('teams') or []:
        for player in (team.get('roster') or []) + (team.get('taxi_squad') or []):
            nfl_team = player.get('nfl_team')
            if not nfl_team:
                continue
            nfl_team = NFL_TEAM_ALIASES.get(nfl_team, nfl_team)
            if player.get('on_bye'):
                byes.add(nfl_team)
                continue
            opponent, kickoff = player.get('nfl_opponent'), player.get('kickoff')
            if not opponent or not kickoff:
                continue
            opponent = NFL_TEAM_ALIASES.get(opponent, opponent)
            try:
                start = datetime.fromisoformat(kickoff).astimezone(EASTERN)
            except ValueError:
                continue
            away, home = (opponent, nfl_team) if player.get('nfl_is_home') else (nfl_team, opponent)
            games[(away, home)] = start
            playing.update((away, home))
    byes -= playing

    slots: dict[str, list[str]] = {}
    for (away, home), start in sorted(games.items(), key=lambda item: item[1]):
        day = start.strftime('%A')
        if day == 'Sunday':
            if start.hour < 12:
                label = 'International'
            elif start.hour >= 19:
                label = 'Sunday Night Football'
            else:
                continue
        elif day in ('Thursday', 'Monday'):
            label = f'{day} Night Football'
        else:
            label = day
        slots.setdefault(label, []).append(
            f'{NFL_TEAM_NAMES.get(away, away)} at {NFL_TEAM_NAMES.get(home, home)}'
        )

    order = [
        'Thursday Night Football',
        'Friday',
        'Saturday',
        'International',
        'Sunday Night Football',
        'Monday Night Football',
    ]
    labels = sorted(slots, key=lambda label: order.index(label) if label in order else len(order))
    lines = [f'{label}: {", ".join(slots[label])}' for label in labels]
    bye_names = sorted(NFL_TEAM_NAMES.get(team, team) for team in byes)
    lines.append(f'Bye Weeks: {", ".join(bye_names) if bye_names else "None"}')
    return lines


# --------------------------------------------------------------------------- #
# WordprocessingML
# --------------------------------------------------------------------------- #

W_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def _run(text: str, bold=False, italic=False, underline=False, size: int | None = None) -> str:
    props = ''
    if bold:
        props += '<w:b/><w:bCs/>'
    if italic:
        props += '<w:i/><w:iCs/>'
    if underline:
        props += '<w:u w:val="single"/>'
    if size:
        props += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    rpr = f'<w:rPr>{props}</w:rPr>' if props else ''
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _paragraph(
    runs: str = '', style: str | None = None, center=False, indent=0, bullet=False
) -> str:
    props = ''
    if style:
        props += f'<w:pStyle w:val="{style}"/>'
    if bullet:
        props += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    if indent:
        props += f'<w:ind w:left="{indent}" w:firstLine="0"/>'
    if center:
        props += '<w:jc w:val="center"/>'
    ppr = f'<w:pPr>{props}</w:pPr>' if props else ''
    return f'<w:p>{ppr}{runs}</w:p>'


def _cell(text: str, width: int, header: bool, align: str = 'center', bold: bool = False) -> str:
    margins = ''.join(
        f'<w:{side} w:w="100" w:type="dxa"/>' for side in ('top', 'left', 'bottom', 'right')
    )
    paragraph = (
        f'<w:p><w:pPr><w:spacing w:line="240" w:lineRule="auto"/><w:jc w:val="{align}"/></w:pPr>'
        f'{_run(text, bold=header or bold, underline=header)}</w:p>'
    )
    return (
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:tcMar>{margins}</w:tcMar></w:tcPr>'
        f'{paragraph}</w:tc>'
    )


def _table(
    columns: list[tuple[str, int]],
    rows: list[list[str]],
    label_column: bool = False,
    header: bool = True,
) -> str:
    """A borderless table with an underlined header row (unless `header` is
    off). With `label_column`, the first column is a bold, left-aligned row
    label (stat tables)."""
    borders = ''.join(
        f'<w:{edge} w:val="nil"/>'
        for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV')
    )
    grid = ''.join(f'<w:gridCol w:w="{width}"/>' for _, width in columns)
    out = []
    if header:
        out.append(
            '<w:tr><w:trPr><w:tblHeader/></w:trPr>'
            + ''.join(_cell(label, width, True) for label, width in columns)
            + '</w:tr>'
        )
    for values in rows:
        cells = []
        for index, (value, (_, width)) in enumerate(zip(values, columns, strict=True)):
            label = label_column and index == 0
            cells.append(
                _cell(value, width, False, align='left' if label else 'center', bold=label)
            )
        out.append('<w:tr><w:trPr><w:cantSplit/></w:trPr>' + ''.join(cells) + '</w:tr>')
    total = sum(width for _, width in columns)
    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="{total}" w:type="dxa"/><w:jc w:val="center"/>'
        f'<w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr>'
        f'<w:tblGrid>{grid}</w:tblGrid>{"".join(out)}</w:tbl>'
    )


def _standings_table(standings: list[dict]) -> str:
    rows = [
        [
            f'{team.get("name", "")} - {team.get("abbrev", "")}',
            _number(team.get('rank_points')),
            _number(team.get('wins')),
            _number(team.get('top_half')),
            _number(team.get('points_for')),
            _number(team.get('points_against')),
        ]
        for team in standings
    ]
    return _table(STANDINGS_COLUMNS, rows)


# --------------------------------------------------------------------------- #
# Playoff breakdowns
# --------------------------------------------------------------------------- #

# Bracket order and labels for the breakdown sections (qpfl/schedule.py).
BRACKET_ORDER = (
    'playoffs',
    'championship',
    'consolation_cup',
    'mid_bowl',
    'sewer_series',
    'toilet_bowl',
)
BRACKET_LABELS = {
    'playoffs': 'Semifinal',
    'championship': 'Championship',
    'consolation_cup': 'Consolation Cup',
    'mid_bowl': 'Mid Bowl',
    'sewer_series': 'Sewer Series',
    'toilet_bowl': 'Toilet Bowl',
}
# Mirrors qpfl.team_breakdown.EDGE_MIN_POINTS: smaller gaps read as even.
EDGE_MIN_POINTS = 1.0
COMPARE_COLUMNS = [('', 2760), ('', 3300), ('', 3300)]
POSITION_COLUMNS = [('Pos', 1560), ('', 2600), ('', 2600), ('Edge', 2600)]
PROFILE_COLUMNS = [('', 3360), ('', 6000)]


def _ordinal(value) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ''
    suffix = (
        'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
    )
    return f'{number}{suffix}'


def _signed(value) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return ''
    return f'+{_number(value)}' if value > 0 else _number(value)


def _record_text(tally: dict | None) -> str:
    tally = tally or {}
    text = f'{_number(tally.get("wins") or 0)}-{_number(tally.get("losses") or 0)}'
    return f'{text}-{_number(tally["ties"])}' if tally.get('ties') else text


def _game_text(game: dict | None, names: dict[str, str]) -> str:
    if not game:
        return ''
    return (
        f'{_number(game.get("score"))} (Wk {game.get("week")} vs '
        f'{_team_label(game.get("opponent"), names)})'
    )


def _scores_text(games: list[dict]) -> str:
    """'91 L, 134 W'. A two-week matchup's first leg has no result of its own."""
    parts = []
    for game in games:
        result = game.get('result') if game.get('result') in ('W', 'L', 'T') else ''
        parts.append(f'{_number(game.get("score"))} {result}'.strip())
    return ', '.join(parts)


def _pedigree_text(pedigree: dict | None) -> tuple[str, str]:
    pedigree = pedigree or {}
    trips = pedigree.get('appearances') or 0
    playoff = (
        f'{_record_text(pedigree)} ({trips} trip{"s" if trips != 1 else ""})' if trips else 'None'
    )
    seasons = pedigree.get('title_seasons') or []
    titles = f'{len(seasons)} ({", ".join(str(s) for s in seasons)})' if seasons else '0'
    return playoff, titles


def _profile_rows(profile: dict, names: dict[str, str]) -> list[tuple[str, str]]:
    """(label, value) rows for one team, shared by the matchup and wrap-up tables."""
    playoff, titles = _pedigree_text(profile.get('pedigree'))
    games = profile.get('games') or 0
    ppg_rank = _ordinal(profile.get('ppg_rank'))
    efficiency = profile.get('efficiency')
    return [
        ('Record', _record_text(profile.get('record'))),
        ('Points per week', f'{_number(profile.get("ppg"))} ({ppg_rank})' if ppg_rank else ''),
        ('Allowed per week', _number(profile.get('pa_pg'))),
        (
            'Last 3 average',
            f'{_number(profile.get("last_avg"))} ({_signed(profile.get("last_delta"))})',
        ),
        ('Last 3 scores', _scores_text(profile.get('last') or [])),
        ('Season high', _game_text(profile.get('high'), names)),
        ('Season low', _game_text(profile.get('low'), names)),
        ('Std. deviation', _number(profile.get('stdev'))),
        ('Top-half weeks', f'{profile.get("top_half", 0)} of {games}'),
        ('Lineup efficiency', f'{_number(efficiency)}%' if efficiency is not None else 'n/a'),
        ('Bench points/week', _number(profile.get('bench_pg')) or 'n/a'),
        ('Playoff record', playoff),
        ('Titles', titles),
    ]


def _team_heading(profile: dict, names: dict[str, str]) -> str:
    seed = profile.get('seed')
    name = _team_label(profile.get('abbrev'), names)
    return f'({seed}) {name}' if seed else name


def _mvp_text(profile: dict) -> str:
    return ', '.join(
        f'{m["name"]} ({m["position"]}) {_number(m["ppg"])}/wk' for m in profile.get('mvps') or []
    )


def _h2h_lines(breakdown: dict, names: dict[str, str]) -> list[str]:
    a = _team_label(breakdown['team1'].get('abbrev'), names)
    b = _team_label(breakdown['team2'].get('abbrev'), names)
    h2h = breakdown.get('head_to_head') or {}
    lines = []

    def meeting(game: dict) -> str:
        mine, theirs = game.get('score') or 0, game.get('opp_score') or 0
        hi, lo = (mine, theirs) if mine >= theirs else (theirs, mine)
        if mine == theirs:
            return f'tied {_number(mine)}-{_number(theirs)} (Wk {game.get("week")})'
        winner = a if mine > theirs else b
        return f'{winner} won {_number(hi)}-{_number(lo)} (Wk {game.get("week")})'

    this_season = h2h.get('this_season') or []
    if this_season:
        lines.append(f'This season: {"; ".join(meeting(g) for g in this_season)}')
    else:
        lines.append("This season: haven't met")

    all_time = h2h.get('all_time') or {}
    wins, losses = all_time.get('wins') or 0, all_time.get('losses') or 0
    if wins or losses or all_time.get('ties'):
        if wins > losses:
            lead = f'{a} leads {_record_text(all_time)}'
        elif losses > wins:
            flipped = {'wins': losses, 'losses': wins, 'ties': all_time.get('ties')}
            lead = f'{b} leads {_record_text(flipped)}'
        else:
            lead = f'Series tied {_record_text(all_time)}'
        averages = ''
        if h2h.get('avg_for') is not None:
            averages = (
                f'; average score {a} {_number(h2h["avg_for"])}, '
                f'{b} {_number(h2h.get("avg_against"))}'
            )
        lines.append(f'All-time: {lead}{averages}')
        last = h2h.get('last_meeting')
        if last and not this_season:
            lines.append(f'Last meeting ({last.get("season")}): {meeting(last)}')
    else:
        lines.append('All-time: first meeting')

    playoffs = h2h.get('playoffs') or {}
    if any(playoffs.get(k) for k in ('wins', 'losses', 'ties')):
        lines.append(f'In the playoffs: {a} {_record_text(playoffs)} against {b}')

    carry = breakdown.get('carry_in')
    if carry:
        leader, margin = (a, carry) if carry > 0 else (b, -carry)
        lines.append(f'{leader} carries a {_number(margin)}-point lead into the second leg')
    elif carry == 0:
        lines.append('The first leg ended level')
    return lines


def _edges_line(edges: list[dict], name: str) -> str:
    if not edges:
        return f'{name} edges: none'
    return f'{name} edges: ' + ', '.join(f'{e["position"]} +{_number(e["edge"])}' for e in edges)


def _position_rows(one: dict, two: dict, names: dict[str, str]) -> list[list[str]]:
    a = _team_label(one.get('abbrev'), names)
    b = _team_label(two.get('abbrev'), names)
    rows = []
    for pos, first in (one.get('positions') or {}).items():
        second = (two.get('positions') or {}).get(pos)
        if not second:
            continue
        gap = round(float(first['avg']) - float(second['avg']), 1)
        if abs(gap) < EDGE_MIN_POINTS:
            edge = 'Even'
        else:
            edge = f'{a if gap > 0 else b} +{_number(abs(gap))}'
        rows.append(
            [
                pos,
                f'{_number(first["avg"])} ({_ordinal(first["rank"])})',
                f'{_number(second["avg"])} ({_ordinal(second["rank"])})',
                edge,
            ]
        )
    return rows


def _matchup_heading(matchup: dict, names: dict[str, str]) -> str:
    bracket = matchup.get('bracket') or ''
    label = BRACKET_LABELS.get(bracket, bracket.replace('_', ' ').title() or 'Matchup')
    if matchup.get('two_week'):
        label += ' (leg 2 of 2)' if matchup.get('cumulative_with') else ' (leg 1 of 2)'

    def side(team, seed) -> str:
        name = _team_label(team, names)
        return f'({seed}) {name}' if seed else name

    return (
        f'{label}: {side(matchup.get("team1"), matchup.get("seed1"))} vs '
        f'{side(matchup.get("team2"), matchup.get("seed2"))}'
    )


def _find_breakdown(pregame: dict | None, team1, team2) -> tuple[dict | None, bool]:
    """The pregame breakdown for this pair, and whether its sides are swapped."""
    for matchup in (pregame or {}).get('matchups') or []:
        breakdown = matchup.get('breakdown')
        if not breakdown:
            continue
        pair = (matchup.get('team1'), matchup.get('team2'))
        if pair == (team1, team2):
            return breakdown, False
        if pair == (team2, team1):
            return breakdown, True
    return None, False


def _swap(breakdown: dict) -> dict:
    """The same breakdown from team2's side."""
    h2h = dict(breakdown.get('head_to_head') or {})

    def flip_game(game: dict) -> dict:
        flipped = {**game, 'score': game.get('opp_score'), 'opp_score': game.get('score')}
        flipped['result'] = {'W': 'L', 'L': 'W'}.get(game.get('result'), game.get('result'))
        return flipped

    def flip_tally(tally: dict | None) -> dict:
        tally = tally or {}
        return {'wins': tally.get('losses'), 'losses': tally.get('wins'), 'ties': tally.get('ties')}

    h2h['this_season'] = [flip_game(g) for g in h2h.get('this_season') or []]
    h2h['all_time'] = flip_tally(h2h.get('all_time'))
    h2h['playoffs'] = flip_tally(h2h.get('playoffs'))
    h2h['avg_for'], h2h['avg_against'] = h2h.get('avg_against'), h2h.get('avg_for')
    if h2h.get('last_meeting'):
        h2h['last_meeting'] = flip_game(h2h['last_meeting'])
    edges = breakdown.get('position_edges') or {}
    carry = breakdown.get('carry_in')
    return {
        'team1': breakdown['team2'],
        'team2': breakdown['team1'],
        'head_to_head': h2h,
        'position_edges': {'team1': edges.get('team2'), 'team2': edges.get('team1')},
        'carry_in': -carry if isinstance(carry, (int, float)) else carry,
    }


def _breakdown_body(matchup: dict, breakdown: dict, names: dict[str, str]) -> list[str]:
    one, two = breakdown['team1'], breakdown['team2']
    a, b = _team_label(one.get('abbrev'), names), _team_label(two.get('abbrev'), names)
    rows = [
        [label, first, second]
        for (label, first), (_, second) in zip(
            _profile_rows(one, names), _profile_rows(two, names), strict=True
        )
    ]
    columns = [
        COMPARE_COLUMNS[0],
        (_team_heading(one, names), 3300),
        (_team_heading(two, names), 3300),
    ]
    body = [
        _paragraph(_run(_matchup_heading(matchup, names), bold=True)),
        _table(columns, rows, label_column=True),
        _paragraph(),
        _paragraph(_run('Head to head', italic=True)),
    ]
    body.extend(_paragraph(_run(line), bullet=True) for line in _h2h_lines(breakdown, names))
    body.append(_paragraph())
    body.append(_paragraph(_run('Average starters by position', italic=True)))
    body.append(
        _table(
            [POSITION_COLUMNS[0], (a, 2600), (b, 2600), POSITION_COLUMNS[3]],
            _position_rows(one, two, names),
        )
    )
    edges = breakdown.get('position_edges') or {}
    body.append(_paragraph(_run(_edges_line(edges.get('team1') or [], a)), bullet=True))
    body.append(_paragraph(_run(_edges_line(edges.get('team2') or [], b)), bullet=True))
    for profile, name in ((one, a), (two, b)):
        mvps = _mvp_text(profile)
        if mvps:
            body.append(_paragraph(_run(f'{name} MVPs: {mvps}'), bullet=True))
    body.append(_paragraph())
    return body


def _breakdown_section(
    entry: dict | None, pregame: dict | None, names: dict[str, str]
) -> list[str]:
    """Each upcoming playoff matchup's stat breakdown, bracket by bracket."""
    if not entry or not entry.get('is_playoffs'):
        return []
    body = [_paragraph(_run('Playoff Breakdown'), style='Heading2')]
    matchups = sorted(
        entry.get('matchups') or [],
        key=lambda m: (
            BRACKET_ORDER.index(m.get('bracket'))
            if m.get('bracket') in BRACKET_ORDER
            else len(BRACKET_ORDER)
        ),
    )
    for matchup in matchups:
        team1, team2 = matchup.get('team1'), matchup.get('team2')
        if not team1 or not team2 or 'TBD' in (team1, team2):
            continue
        breakdown, swapped = _find_breakdown(pregame, team1, team2)
        if breakdown is None:
            body.append(_paragraph(_run(_matchup_heading(matchup, names), bold=True)))
            body.append(_paragraph(_run('Breakdown not generated yet.'), indent=720))
            body.append(_paragraph())
            continue
        body.extend(_breakdown_body(matchup, _swap(breakdown) if swapped else breakdown, names))
    if len(body) == 1:
        body.append(_paragraph(_run('Matchups not set yet.'), indent=720))
    return body


def _strength_lines(profile: dict) -> list[str]:
    positions = sorted(
        (profile.get('positions') or {}).items(), key=lambda item: (item[1]['rank'], item[0])
    )
    if not positions:
        return []

    def describe(items) -> str:
        return ', '.join(
            f'{pos} ({_ordinal(v["rank"])}, {_number(v["avg"])}/wk)' for pos, v in items
        )

    return [
        f'Strengths: {describe(positions[:2])}',
        f'Weak spots: {describe(positions[-2:][::-1])}',
    ]


def _season_review_section(facts: dict | None, names: dict[str, str]) -> list[str]:
    """The final newsletter's per-team season wrap-up (scripts/export_weekly_facts.py)."""
    profiles = (facts or {}).get('season_profiles') or {}
    teams = profiles.get('teams') or []
    if not teams:
        return []
    body = [_paragraph(_run('Season in Review'), style='Heading2')]
    for profile in teams:
        place = profile.get('place')
        heading = _team_heading(profile, names)
        title = f'{_ordinal(place)}: {heading}' if place else heading
        rows = [[label, value] for label, value in _profile_rows(profile, names)]
        postseason = profile.get('postseason') or []
        if postseason:
            rows.insert(
                3,
                [
                    'Postseason',
                    f'{_scores_text(postseason)} (avg {_number(profile.get("postseason_avg"))})',
                ],
            )
        rows = [r for r in rows if r[0] not in ('Last 3 average', 'Last 3 scores')]
        body.append(_paragraph(_run(title, bold=True)))
        body.append(_table(PROFILE_COLUMNS, rows, label_column=True, header=False))
        mvps = _mvp_text(profile)
        if mvps:
            body.append(_paragraph(_run(f'MVPs: {mvps}'), bullet=True))
        body.extend(_paragraph(_run(line), bullet=True) for line in _strength_lines(profile))
        body.append(_paragraph())
    return body


STYLES_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Cambria" w:hAnsi="Cambria" w:eastAsia="Cambria" w:cs="Cambria"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="0" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:keepLines/><w:jc w:val="center"/></w:pPr><w:rPr><w:b/><w:bCs/><w:u w:val="single"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:keepLines/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:u w:val="single"/></w:rPr></w:style>
</w:styles>"""

NUMBERING_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W_NS}">
<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="●"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
</w:numbering>"""

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

DOCUMENT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
</Relationships>"""


def _core_xml(title: str, generated_at: datetime) -> str:
    stamp = generated_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f'<dc:title>{escape(title)}</dc:title><dc:creator>QPFL Commissioner Tools</dc:creator>'
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{stamp}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{stamp}</dcterms:modified>'
        '</cp:coreProperties>'
    )


# --------------------------------------------------------------------------- #
# Builder
# --------------------------------------------------------------------------- #


def newsletter_filename(sources: dict) -> str:
    return f'{sources["season"]} Standings Week {sources["results_week"]}.docx'


def build_newsletter_document(sources: dict, generated_at: datetime | None = None) -> bytes:
    """Render the newsletter template from `load_newsletter_sources` output."""
    generated_at = generated_at or datetime.now(timezone.utc)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)
    local = generated_at.astimezone(EASTERN)

    season = sources['season']
    meta = sources['meta']
    names = short_names(meta)
    results_week = sources['results_week']
    upcoming_week = sources['upcoming_week']
    volume = _roman(season - FIRST_SEASON + 1)

    body = [
        _paragraph(
            _run('QUARANTINE PERENNIAL FOOTBALL LEAGUE STANDINGS', size=32),
            style='Title',
        ),
        _paragraph(
            _run(
                f'Vol. {volume}, No. {max(results_week, 0)} - '
                f'{local.month}/{local.day}/{local.year}',
                bold=True,
                underline=True,
            ),
            center=True,
        ),
        _standings_table(sources['standings'].get('standings') or []),
        _paragraph(),
    ]

    # Results
    results_entry = _schedule_entry(meta, results_week)
    body.append(_paragraph(_run(f'Results, {_week_label(results_entry, results_week)}:')))
    result_lines = _result_lines(sources.get('results'), names)
    if not result_lines:
        body.append(_paragraph(_run('No final results yet.'), indent=720))
    for runs in result_lines:
        body.append(
            _paragraph(
                ''.join(_run(text, bold=bold, italic=italic) for text, bold, italic in runs),
                indent=720,
            )
        )
    body.append(_paragraph())

    # Next week's matchups
    body.append(_paragraph(_run('Schedule:')))
    upcoming_entry = _schedule_entry(meta, upcoming_week)
    if upcoming_entry:
        pairs = ', '.join(
            f'{_team_label(m.get("team1"), names)} vs {_team_label(m.get("team2"), names)}'
            for m in upcoming_entry.get('matchups') or []
        )
        body.append(_paragraph(_run(f'{_week_label(upcoming_entry, upcoming_week)}: {pairs}')))
    else:
        body.append(_paragraph(_run(f'Week {upcoming_week}: ')))
    body.append(_paragraph())

    # NFL
    for line in _nfl_lines(sources.get('upcoming')):
        body.append(_paragraph(_run(line)))
    body.append(_paragraph())

    # Stat breakdowns: playoff previews, then the final week's season wrap-up
    body.extend(_breakdown_section(upcoming_entry, sources.get('pregame'), names))
    body.extend(_season_review_section(sources.get('facts'), names))

    # Handwritten sections
    body.append(_paragraph(_run('Reminders and Requests'), style='Heading2'))
    body.append(_paragraph(bullet=True))
    body.append(_paragraph())
    body.append(_paragraph(_run(f'Week {max(results_week, 0)} Recap'), style='Heading2'))
    body.extend(_paragraph() for _ in range(8))

    # By the Numbers
    body.append(_paragraph(_run('By the Numbers'), style='Heading2'))
    fact_lines = _fact_lines(sources.get('facts'), names)
    if not fact_lines:
        body.append(_paragraph(_run('No notes generated this week.'), indent=720))
    for line in fact_lines:
        body.append(_paragraph(_run(line), bullet=True))
    body.append(_paragraph())

    # Website updates
    body.append(_paragraph(_run('Website Updates'), style='Heading2'))
    website_updates = sources.get('website_updates')
    if website_updates is None:
        body.append(_paragraph(bullet=True))
    elif not website_updates:
        body.append(_paragraph(_run('No website changes this week.'), indent=720))
    for line in website_updates or []:
        body.append(_paragraph(_run(line), bullet=True))

    section = (
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>'
        f'{"".join(body)}{section}</w:body></w:document>'
    )

    title = f'{season} Standings Week {results_week}'
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', CONTENT_TYPES_XML)
        archive.writestr('_rels/.rels', ROOT_RELS_XML)
        archive.writestr('docProps/core.xml', _core_xml(title, generated_at))
        archive.writestr('word/document.xml', document)
        archive.writestr('word/_rels/document.xml.rels', DOCUMENT_RELS_XML)
        archive.writestr('word/styles.xml', STYLES_XML)
        archive.writestr('word/numbering.xml', NUMBERING_XML)
    return buffer.getvalue()
