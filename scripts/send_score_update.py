#!/usr/bin/env python3
"""Email the league a score update as each slate of the week finishes scoring.

Three sends per week, each at most once:

  thursday  the Thursday-night slate's scores are in
  sunday    the Sunday afternoon slate's scores are in
  final     every game of the week is scored - includes updated standings

The trigger is the slate, not the clock. The scorer runs many times a day (six
crons plus a dispatch from nflverse-watch whenever the feed publishes), and
"scores changed" is true on most of those runs: a game goes final the moment the
clock hits zero, but nflverse publishes its stats some minutes later, so a
slate's totals climb across several runs before they settle. Emailing on any
change would mean five or six partial-score emails a week, the first of them
showing zeros for players who had in fact just played.

So a slot goes out on the single run where its slate becomes both final and
fully published, and `data/score_notifications.json` records the send so the
runs that follow stay quiet.
"""

import argparse
import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urldefrag
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts import email_html as html  # noqa: E402
from scripts.email_delivery import (  # noqa: E402
    all_recipients,
    load_json,
    parse_now,
    send_email,
    write_state,
)

EASTERN = ZoneInfo('America/New_York')

# Slots in the order they go out; a later send supersedes any earlier one that
# never went (a week with no Thursday game, a lost state file).
SLOT_ORDER = ('thursday', 'sunday', 'final')

SLOT_LABELS = {
    'thursday': 'Thursday night scores',
    'sunday': 'Sunday scores',
    'final': 'Final scores & standings',
}

# Sunday night football belongs to the 'monday' slate: it kicks off hours after
# the afternoon slate has settled, so waiting for it would push the Sunday
# email into the early hours of Monday morning. It lands in the final email
# alongside MNF instead.
SUNDAY_EVENING_HOUR = 18

# Only report on a week whose games are recent. Without this a lost state file
# would email every completed week of the season in turn.
STALENESS_LIMIT = timedelta(days=4)

RULE = '=============================='


def eastern_stamp(now: datetime) -> str:
    return now.astimezone(EASTERN).strftime('%b %d, %Y at %-I:%M %p ET')


def _kickoff(entry: Mapping) -> datetime | None:
    value = entry.get('kickoff')
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).astimezone(EASTERN)
    except ValueError:
        return None


def slate_of(entry: Mapping) -> str | None:
    """Which slate a player's game belongs to, or None when he has no game."""
    kickoff = _kickoff(entry)
    if kickoff is None:
        return None
    weekday = kickoff.weekday()  # Monday == 0
    if weekday in (2, 3):  # Wednesday and Thursday openers
        return 'thursday'
    if weekday in (4, 5) or (weekday == 6 and kickoff.hour < SUNDAY_EVENING_HOUR):
        return 'sunday'
    return 'monday'  # Sunday night, Monday night, and the rare Tuesday makeup


def _all_entries(week_data: Mapping) -> Iterable[Mapping]:
    for team in week_data.get('teams', []):
        yield from team.get('roster', [])
        yield from team.get('taxi_squad', [])


def published_nfl_teams(week_data: Mapping) -> set[str]:
    """NFL teams whose stats have actually landed in the feed.

    Mirrors ``_teams_with_published_stats`` in qpfl/projections.py: a matched
    stat row anywhere on an NFL team means the feed has caught up with that
    team's game. Head coaches are excluded because they score off the schedule
    result, so they match as soon as the game ends and before any stats exist.
    """
    return {
        entry['nfl_team']
        for entry in _all_entries(week_data)
        if entry.get('found') and entry.get('position') != 'HC' and entry.get('nfl_team')
    }


def _awaiting_stats(entry: Mapping, published: set[str]) -> bool:
    """Whether a final game's stats have yet to reach the feed for this player.

    A player who was ruled out or is on bye has a real, settled zero, and a
    matched player obviously has his stats, so neither is pending.
    """
    if entry.get('found') or entry.get('unavailable_reason') or entry.get('position') == 'HC':
        return False
    return entry.get('nfl_team') not in published


def slate_progress(week_data: Mapping) -> tuple[set[str], set[str]]:
    """Return (slates with starters in them, slates whose scores are all in)."""
    published = published_nfl_teams(week_data)
    started: set[str] = set()
    pending: set[str] = set()
    for team in week_data.get('teams', []):
        for entry in team.get('roster', []):
            if not entry.get('starter'):
                continue
            slate = slate_of(entry)
            if slate is None:  # bye week - nothing to wait for
                continue
            started.add(slate)
            if not entry.get('game_final') or _awaiting_stats(entry, published):
                pending.add(slate)
    return started, started - pending


def ready_slot(week_data: Mapping, already_sent: Iterable[str]) -> str | None:
    """The furthest slot whose scores have landed and which has not been emailed."""
    started, complete = slate_progress(week_data)
    sent = set(already_sent)
    ready = [slot for slot in ('thursday', 'sunday') if slot in complete]
    # The final email needs the whole week: every game played (games_final, off
    # the schedule) and every stat line in (nothing left pending).
    if week_data.get('games_final') and started == complete:
        ready.append('final')
    unsent = [slot for slot in ready if slot not in sent]
    return max(unsent, key=SLOT_ORDER.index) if unsent else None


def latest_kickoff(week_data: Mapping) -> datetime | None:
    kickoffs = [kickoff for kickoff in map(_kickoff, _all_entries(week_data)) if kickoff]
    return max(kickoffs) if kickoffs else None


def load_week_files(weeks_dir: Path) -> dict[int, dict]:
    weeks: dict[int, dict] = {}
    if not weeks_dir.is_dir():
        return weeks
    for path in weeks_dir.glob('week_*.json'):
        try:
            week = int(path.stem.split('_')[1])
        except (IndexError, ValueError):
            continue
        data = load_json(path)
        if isinstance(data, dict):
            weeks[week] = data
    return weeks


def pending_send(
    weeks: Mapping[int, dict],
    state_for_season: Mapping[str, Mapping],
    now: datetime,
    only_week: int | None = None,
    only_slot: str | None = None,
) -> tuple[int, str] | None:
    """Find the newest week with an email due, newest first.

    Checking the week before it too matters on Monday and Tuesday: the scorer
    has usually moved on to the new week's file by the time the old week's last
    game is published, and that week still owes the league its final email.
    """
    scored = sorted(week for week, data in weeks.items() if data.get('has_scores'))
    for week in reversed(scored[-2:]):
        if only_week is not None and week != only_week:
            continue
        last_kickoff = latest_kickoff(weeks[week])
        if last_kickoff and now - last_kickoff > STALENESS_LIMIT:
            continue
        slot = ready_slot(weeks[week], state_for_season.get(str(week), {}))
        if slot and (only_slot is None or slot == only_slot):
            return week, slot
    return None


def _score(team: Mapping) -> float:
    return float(team.get('total_score') or 0.0)


def _week_url(site_url: str, season: int, week: int) -> str:
    return f'{urldefrag(site_url).url}#matchups/week/{week}?year={season}'


def _top_half_labels(matchups: Sequence[Mapping], is_final: bool) -> dict[str, str]:
    """Mirror the scoreboard's regular-season cutoff, including ties and live spots."""
    if any(matchup.get('bracket') for matchup in matchups):
        return {}
    teams = [
        team
        for matchup in matchups
        for team in (matchup.get('team1'), matchup.get('team2'))
        if team and team.get('abbrev')
    ]
    cutoff = len(teams) // 2
    if not cutoff or not any(_score(team) > 0 for team in teams):
        return {}

    def finished(team: Mapping) -> bool:
        return is_final or (
            bool(team.get('projection_ready')) and team.get('starters_remaining') == 0
        )

    labels = {}
    for team in teams:
        score = _score(team)
        ahead = sum(_score(other) > score for other in teams)
        if ahead >= cutoff:
            continue
        could_pass = sum(
            other is not team and _score(other) <= score and not finished(other) for other in teams
        )
        secured = finished(team) and ahead + could_pass < cutoff
        labels[team['abbrev']] = 'Top Half' if secured else 'Currently Top Half'
    return labels


def _team_label(team: Mapping, width: int | None = None) -> str:
    """Render "Name (ABC)", trimming the name so team names of any length align."""
    abbrev = team.get('abbrev', '?')
    name = str(team.get('name', '?'))
    if width is not None:
        room = width - len(abbrev) - 3
        if len(name) > room:
            name = name[: max(room - 1, 1)].rstrip() + '…'
    return f'{name} ({abbrev})'


def mid_bowl_carryover(week16: Mapping | None) -> dict[str, float]:
    """Each Mid Bowl team's Week 16 score, which counts toward its Week 17 total."""
    for matchup in (week16 or {}).get('matchups', []) or []:
        if matchup.get('bracket') == 'mid_bowl':
            teams = [matchup.get('team1') or {}, matchup.get('team2') or {}]
            return {team.get('abbrev', '?'): _score(team) for team in teams}
    return {}


def matchup_view(
    matchup: Mapping,
    is_final: bool,
    carryover: Mapping[str, float] | None = None,
) -> dict:
    """Scores, leader, and notes for one matchup, shared by the text and HTML emails.

    ``carryover`` holds Week 16 Mid Bowl scores, added to the Week 17 Mid Bowl.
    """
    teams = [matchup.get('team1') or {}, matchup.get('team2') or {}]
    is_mid_bowl = matchup.get('bracket') == 'mid_bowl'
    first_of_two = is_mid_bowl and not carryover
    scores = [
        _score(team) + ((carryover or {}).get(team.get('abbrev', '?'), 0.0) if is_mid_bowl else 0.0)
        for team in teams
    ]
    tied = scores[0] == scores[1]
    seed1, seed2 = matchup.get('seed1'), matchup.get('seed2')
    # Playoff games can't tie: the better (lower) seed advances.
    if tied and isinstance(seed1, int) and isinstance(seed2, int):
        leader_index = 0 if seed1 < seed2 else 1
        tied = False
    else:
        leader_index = 0 if scores[0] >= scores[1] else 1
    note = None
    if first_of_two:
        note = 'Mid Bowl: first of two weeks; scores carry into Week 17'
    elif is_mid_bowl:
        note = 'Mid Bowl: two-week total (Weeks 16 and 17)'
    remaining = (
        []
        if is_final
        else [
            f'{team.get("abbrev", "?")} {team.get("starters_remaining")}'
            for team in teams
            if team.get('starters_remaining')
        ]
    )
    return {
        'teams': teams,
        'scores': scores,
        'tied': tied,
        'leader_index': None if tied or first_of_two else leader_index,
        'note': note,
        'remaining': remaining,
    }


def _scoreboard_views(
    matchups: Sequence[Mapping],
    is_final: bool,
    carryover: Mapping[str, float] | None,
    week_url: str,
) -> Iterable[dict]:
    labels = _top_half_labels(matchups, is_final)
    for matchup in matchups:
        view = matchup_view(matchup, is_final, carryover)
        view['top_half'] = [labels.get(team.get('abbrev')) for team in view['teams']]
        abbrev = next((team['abbrev'] for team in view['teams'] if team.get('abbrev')), '')
        view['url'] = (
            f'{week_url}&matchup={quote(abbrev, safe="")}' if week_url and abbrev else week_url
        )
        yield view


def format_matchups(
    matchups: Sequence[Mapping],
    is_final: bool,
    carryover: Mapping[str, float] | None = None,
    week_url: str = '',
) -> list[str]:
    """``carryover`` holds Week 16 Mid Bowl scores, added to the Week 17 Mid Bowl."""
    lines = [RULE, 'FINAL SCORES' if is_final else 'SCOREBOARD', RULE, '']
    for view in _scoreboard_views(matchups, is_final, carryover, week_url):
        for index, team in enumerate(view['teams']):
            mark = ''
            if index == view['leader_index']:
                mark = '  WINNER' if is_final else '  (leading)'
            if view['top_half'][index]:
                mark += f'  {view["top_half"][index]}'
            lines.append(f'  {_team_label(team, 46):<48}{view["scores"][index]:>7.1f}{mark}')
        if view['tied']:
            lines.append('  (tied)')
        if view['note']:
            lines.append(f'  {view["note"]}')
        if view['remaining']:
            lines.append(f'  starters yet to play: {", ".join(view["remaining"])}')
        if view['url']:
            lines.append(f'  {view["url"]}')
        lines.append('')
    return lines


def top_performers(
    teams: Sequence[Mapping], limit: int = 5
) -> list[tuple[float, Mapping, Mapping]]:
    performers = [
        (float(entry.get('score') or 0.0), entry, team)
        for team in teams
        for entry in team.get('roster', [])
        if entry.get('starter')
    ]
    performers.sort(key=lambda item: item[0], reverse=True)
    return performers[:limit]


def format_top_performers(teams: Sequence[Mapping], limit: int = 5) -> list[str]:
    performers = top_performers(teams, limit)
    if not performers:
        return []
    lines = [RULE, f'TOP {limit} STARTERS', RULE, '']
    for score, entry, team in performers:
        position = entry.get('position', '')
        nfl_team = entry.get('nfl_team', '')
        lines.append(
            f'  {score:>6.1f}  {position} {entry.get("name", "?")} '
            f'({nfl_team}) - {team.get("abbrev", "?")}'
        )
    lines.append('')
    return lines


def format_standings(standings: Sequence[Mapping]) -> list[str]:
    if not standings:
        return []
    lines = [
        RULE,
        'STANDINGS',
        RULE,
        '',
        f'  {"#":<3}{"Team":<40}{"W-L-T":>8}{"Rank Pts":>10}{"PF":>9}{"PA":>9}',
        f'  {"-" * 79}',
    ]
    for team in sorted(standings, key=lambda team: team.get('seed') or 99):
        record = f'{team.get("wins", 0)}-{team.get("losses", 0)}-{team.get("ties", 0)}'
        lines.append(
            f'  {team.get("seed", "?"):<3}{_team_label(team, 38):<40}{record:>8}'
            f'{float(team.get("rank_points") or 0.0):>10.1f}'
            f'{float(team.get("points_for") or 0.0):>9.1f}'
            f'{float(team.get("points_against") or 0.0):>9.1f}'
        )
    lines.append('')
    return lines


def _matchup_card(view: Mapping, is_final: bool) -> str:
    rows = []
    backgrounds = []
    for index, team in enumerate(view['teams']):
        leads = index == view['leader_index']
        badge = ' ' + html.pill('Winner' if is_final else 'Leading', 'green') if leads else ''
        if view['top_half'][index]:
            badge += ' ' + html.pill(view['top_half'][index], 'blue')
        name = (
            f'<span style="font-weight:{700 if leads else 500};">{html.esc(team.get("name", "?"))}</span>'
            f' {html.muted(team.get("abbrev", "?"))}{badge}'
        )
        score_color = html.GREEN if leads else html.TEXT
        score = (
            f'<span style="font-size:20px;font-weight:800;color:{score_color};'
            f'font-variant-numeric:tabular-nums;">{view["scores"][index]:.1f}</span>'
        )
        rows.append((name, score))
        backgrounds.append(html.GREEN_BG if leads else None)
    inner = html.table(
        rows, align=['left', 'right'], row_backgrounds=backgrounds, shrink=[1], url=view['url']
    )
    notes = ['Tied'] if view['tied'] else []
    if view['note']:
        notes.append(html.esc(view['note']))
    if view['remaining']:
        notes.append('Yet to play: ' + html.esc(' · '.join(view['remaining'])))
    if notes:
        inner += html.small_note('<br>'.join(notes), url=view['url'])
    return html.card(inner)


def _performers_card(teams: Sequence[Mapping]) -> str:
    performers = top_performers(teams)
    if not performers:
        return ''
    rows = [
        (
            f'<b style="font-variant-numeric:tabular-nums;">{score:.1f}</b>',
            html.pill(entry.get('position', ''), 'blue'),
            f'{html.esc(entry.get("name", "?"))} {html.muted(entry.get("nfl_team", ""))}',
            html.muted(team.get('abbrev', '?')),
        )
        for score, entry, team in performers
    ]
    return html.section_heading('Top starters') + html.card(
        html.table(rows, align=['right', 'center', 'left', 'right'], shrink=[0, 1, 3])
    )


def _standings_card(standings: Sequence[Mapping]) -> str:
    if not standings:
        return ''
    rows = []
    for team in sorted(standings, key=lambda team: team.get('seed') or 99):
        record = f'{team.get("wins", 0)}-{team.get("losses", 0)}-{team.get("ties", 0)}'
        rows.append(
            (
                html.muted(team.get('seed', '?')),
                f'<b>{html.esc(team.get("name", "?"))}</b> {html.muted(team.get("abbrev", "?"))}',
                record,
                f'{float(team.get("rank_points") or 0.0):.1f}',
                f'{float(team.get("points_for") or 0.0):.1f}',
            )
        )
    return html.section_heading('Standings') + html.card(
        html.table(
            rows,
            header=['#', 'Team', 'W-L-T', 'Rank Pts', 'PF'],
            align=['left', 'left', 'right', 'right', 'right'],
            shrink=[0, 2, 3, 4],
        )
    )


def build_html(
    week: int,
    slot: str,
    week_data: Mapping,
    standings: Sequence[Mapping],
    now: datetime,
    site_url: str,
    week16: Mapping | None = None,
    *,
    season: int,
) -> str:
    is_final = slot == 'final'
    carryover = mid_bowl_carryover(week16) if week == 17 else None
    week_url = _week_url(site_url, season, week)
    blocks = [html.section_heading('Final scores' if is_final else 'Scoreboard')]
    blocks += [
        _matchup_card(view, is_final)
        for view in _scoreboard_views(week_data.get('matchups', []), is_final, carryover, week_url)
    ]
    blocks.append(_performers_card(week_data.get('teams', [])))
    if is_final:
        blocks.append(_standings_card(standings))
    return html.render_email(
        f'Week {week} · {SLOT_LABELS[slot]}',
        eastern_stamp(now),
        blocks,
        cta=('Full scoreboard', week_url),
        footnote=None
        if is_final
        else 'Scores update as games finish - check the site for live totals.',
    )


def build_body(
    week: int,
    slot: str,
    week_data: Mapping,
    standings: Sequence[Mapping],
    now: datetime,
    site_url: str,
    week16: Mapping | None = None,
    *,
    season: int,
) -> str:
    is_final = slot == 'final'
    teams = week_data.get('teams', [])
    lines = [f'QPFL Week {week} - {SLOT_LABELS[slot]}', eastern_stamp(now), '']
    carryover = mid_bowl_carryover(week16) if week == 17 else None
    week_url = _week_url(site_url, season, week)
    lines += format_matchups(week_data.get('matchups', []), is_final, carryover, week_url)
    lines += format_top_performers(teams)
    if is_final:
        lines += format_standings(standings)
    else:
        lines.append('Scores update as games finish - check the site for live totals.')
        lines.append('')
    lines.append(f'Full scoreboard: {week_url}')
    return '\n'.join(lines) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--season', type=int)
    parser.add_argument('--week', type=int, help='Report on this week instead of auto-detecting')
    parser.add_argument('--slot', choices=sorted(SLOT_LABELS), help='Override the detected slot')
    parser.add_argument('--now', help='Override the current time with an ISO 8601 timestamp')
    parser.add_argument('--force', action='store_true', help='Resend even if already sent')
    parser.add_argument('--dry-run', action='store_true', help='Print the email instead of sending')
    parser.add_argument('--root', type=Path, default=_PROJECT_ROOT)
    args = parser.parse_args()

    now = parse_now(args.now)
    config = load_json(args.root / 'data' / 'league_config.json', {}) or {}
    season = args.season or int(config['current_season'])
    season_dir = args.root / 'web' / 'data' / 'seasons' / str(season)
    weeks = load_week_files(season_dir / 'weeks')

    state_path = args.root / 'data' / 'score_notifications.json'
    state = load_json(state_path, {'sent': {}}) or {'sent': {}}
    sent_by_week = state.setdefault('sent', {}).setdefault(str(season), {})

    already_sent: Mapping[str, Mapping] = {} if args.force else sent_by_week
    if args.week and args.slot:
        due: tuple[int, str] | None = (args.week, args.slot)
    else:
        due = pending_send(weeks, already_sent, now, only_week=args.week, only_slot=args.slot)

    if not due:
        print('No slate has finished scoring that has not already been emailed')
        return 0
    week, slot = due
    if week not in weeks:
        print(f'No {season} week {week} score file exists')
        return 0

    week_data = weeks[week]
    standings = (load_json(season_dir / 'standings.json', {}) or {}).get('standings', [])
    site_url = os.environ.get('QPFL_SITE_URL', 'https://qpfl.org/')
    subject = f'QPFL Week {week}: {SLOT_LABELS[slot]}'
    body = build_body(week, slot, week_data, standings, now, site_url, weeks.get(16), season=season)
    html_body = build_html(
        week, slot, week_data, standings, now, site_url, weeks.get(16), season=season
    )

    if args.dry_run:
        print(f'Subject: {subject}\nTo: {", ".join(all_recipients()) or "(nobody configured)"}\n')
        print(body)
        return 0

    if not send_email(subject, body, all_recipients(), html=html_body):
        return 1

    # Anything earlier than this slot is superseded: the email just sent already
    # contains those scores, so it must not go out afterwards as its own update.
    sent_for_week = sent_by_week.setdefault(str(week), {})
    for superseded in SLOT_ORDER[: SLOT_ORDER.index(slot) + 1]:
        sent_for_week.setdefault(superseded, now.isoformat())
    sent_for_week[slot] = now.isoformat()
    write_state(state_path, state)
    print(f'Sent Week {week} {slot} score update')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
