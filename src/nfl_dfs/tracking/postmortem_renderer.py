"""Renders one week's `PostMortemReport` as a standalone HTML page -- lineup outcomes (agents +
operator, sorted best-actual-first), the chalk-proxy comparison, the process grade, the
ceiling-pattern card, player exposure, positional bias, and each agent's stack-thesis-hit review.
Scoped to what `tracking/postmortem/replay.py` + `tracking/postmortem/exposure.py` can actually
compute today; not a port of MLB's full 3,559-line renderer (calibration surfaces, agent-evolution
trend strips, cash-line history -- all built on months of settled MLB slates this project doesn't
have yet).

`contest_results`/`season_records` are optional render-time extras, not `PostMortemReport` fields:
unlike everything else this module renders, they aren't derived from the week's slate snapshot --
they're Chris's own real DK play history (`storage/contest_results_store.py`) and season-to-date
record (`tracking/season_record.py`), read separately by the calling script. Passing neither still
renders a complete, valid page (this is the direct real-path replacement for week 2's one-off
`reconstruct_week2_postmortem.py`, which needed both because no real snapshot existed that week;
from week 3 on, a snapshot always exists, and these two are the only pieces a real snapshot can't
supply on its own).
"""

from __future__ import annotations

import html

from nfl_dfs.storage.contest_results_store import ContestResult
from nfl_dfs.tracking.postmortem.redesign_outcomes import RedesignLineupOutcome
from nfl_dfs.tracking.postmortem.models import LineupOutcome, PlayerContext, PlayerOutcome, PostMortemReport
from nfl_dfs.tracking.agent_roster import agent_display_name, is_active_agent
from nfl_dfs.tracking.game_reads import GameRead
from nfl_dfs.tracking.learning import Adjustment, LearningInputs
from nfl_dfs.tracking.rygl_ledger import ScoredCall, summarize
from nfl_dfs.tracking.season_record import SeasonRecord
from nfl_dfs.tracking.weather_log import WeatherCheck, model_check

_STYLE = """
<style>
  body { font-family: -apple-system, 'Segoe UI', sans-serif; background: #0a0d13; color: #eef1f7; padding: 24px; }
  h1 { font-size: 1.3rem; color: #7c9bff; margin-bottom: 4px; }
  h2 { font-size: 0.95rem; color: #aab4c8; text-transform: uppercase; letter-spacing: 0.04em; margin: 24px 0 10px; }
  .meta { color: #aab4c8; font-size: 0.8rem; margin-bottom: 8px; }
  .card { background: #161c29; border: 1px solid #232a3d; border-radius: 10px; padding: 16px; margin-bottom: 14px; max-width: 900px; overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; max-width: 900px; }
  th, td { padding: 6px 10px; text-align: left; border-bottom: 1px solid #232a3d; font-size: 0.82rem; }
  th { color: #aab4c8; text-transform: uppercase; font-size: 0.68rem; letter-spacing: 0.04em; }
  tr.operator { background: #202a4d; }
  td.num { text-align: right; font-variant-numeric: tabular-nums; }
  .grade { font-size: 2rem; font-weight: 700; color: #7c9bff; }
  .pill { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 0.72rem; margin: 2px; }
  .pill.hit { background: #11332a; color: #3ddc9b; }
  .pill.miss { background: #3a1c1c; color: #fb7979; }
  .note { color: #ffc94d; font-size: 0.8rem; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.65rem; font-weight: 700; }
  .badge.cash { background: #11332a; color: #3ddc9b; }
  .badge.miss { background: #3a1c1c; color: #fb7979; }
  .badge.real { background: #11332a; color: #3ddc9b; }
  .badge.est { background: #3a2c12; color: #ffc94d; }
  .green { color: #3ddc9b; font-weight: 600; }
  .red { color: #fb7979; font-weight: 600; }
  details > summary { cursor: pointer; color: #7c9bff; font-size: 0.78rem; padding: 6px 0; list-style: none; }
  details > summary::-webkit-details-marker { display: none; }
  details > summary::before { content: "\25B8 "; }
  details[open] > summary::before { content: "\25BE "; }
  table.roster-table { margin-top: 4px; font-size: 0.78rem; }
  table.roster-table th, table.roster-table td { padding: 4px 8px; }
  .tag { display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 0.62rem; font-weight: 600; margin: 0 2px 2px 0; }
  .tag.chalk { background: #3a2c12; color: #ffc94d; }
  .tag.leverage { background: #11332a; color: #3ddc9b; }
  .tag.stack { background: #202a4d; color: #7c9bff; }
  .tag.injury { background: #3a1c1c; color: #fb7979; }
  .tag.dnp { background: #3a1c1c; color: #fb7979; cursor: help; }
  .tag.note { background: #232a3d; color: #aab4c8; cursor: help; }
  tr.detail-row td { padding-top: 0; }
  .call { display: inline-block; padding: 1px 7px; border-radius: 4px; font-size: 0.65rem; font-weight: 700; text-transform: uppercase; }
  .call.green { background: #11332a; color: #3ddc9b; }
  .call.red { background: #3a1c1c; color: #fb7979; }
  .call.yellow { background: #3a2c12; color: #ffc94d; }
  .read-card h3 { font-size: 0.9rem; margin: 0 0 4px; color: #eef1f7; }
  .read-card .headline { color: #aab4c8; font-size: 0.8rem; margin-bottom: 8px; }
  .wx { color: #7c9bff; font-size: 0.75rem; margin-bottom: 6px; }
  .why { color: #aab4c8; font-size: 0.72rem; }
  .branch.realized td { background: #202a4d; font-weight: 600; }
  .changeline td { background: #1d2740; color: #ffc94d; font-size: 0.74rem; }
</style>
""".strip()


def _fmt(value, decimals=1) -> str:
    return "--" if value is None else f"{value:,.{decimals}f}"


def _salary(value: int | None) -> str:
    return "--" if value is None else f"${value:,}"


def _delta_class(delta: float | None) -> str:
    if delta is None:
        return ""
    return "green" if delta > 0 else ("red" if delta < 0 else "")


def _render_signal_tags(context: PlayerContext | None) -> str:
    """A compact tag strip of real, already-computed per-player signal context -- see
    `PlayerContext`'s own docstring for what each field is and where it comes from. Every tag is
    conditional on the field actually being populated; a player with no real signal anywhere shows
    no tags at all, never a placeholder."""
    if context is None:
        return ""
    tags: list[str] = []
    if context.is_chalk:
        tags.append('<span class="tag chalk">CHALK</span>')
    if context.is_leverage:
        tags.append('<span class="tag leverage">LEVERAGE</span>')
    if context.is_primary_stack_candidate:
        tags.append('<span class="tag stack">STACK</span>')
    if context.injury_status:
        tags.append(f'<span class="tag injury">{html.escape(context.injury_status)}</span>')
    if context.ceiling_multiplier is not None:
        tags.append(f'<span class="tag note" title="Ceiling multiplier">CEIL {context.ceiling_multiplier:.2f}x</span>')
    if context.game_environment_score is not None:
        tags.append(
            f'<span class="tag note" title="Game Environment composite score">GES {context.game_environment_score:.0f}</span>'
        )
    if context.implied_total is not None:
        tags.append(f'<span class="tag note" title="Implied team total">IT {context.implied_total:.1f}</span>')
    if context.red_zone_role_security_discount is not None:
        tags.append(
            f'<span class="tag note" title="Red-zone role-security discount">'
            f"RZ {context.red_zone_role_security_discount:+.2f}</span>"
        )
    if context.circumstance_note:
        tags.append(f'<span class="tag note" title="{html.escape(context.circumstance_note)}">NOTE</span>')
    return "".join(tags)


def _player_name_cell(p: PlayerOutcome) -> str:
    """The `<td>` for a player's name: a real box-score-line tooltip (when one exists) plus the
    signal-tags strip, both purely additive -- a player with neither renders exactly like today's
    plain name cell."""
    title_attr = ""
    if p.context and p.context.box_score_line:
        title_attr = f' title="{html.escape(p.context.box_score_line)}"'
    tags = _render_signal_tags(p.context)
    if p.did_not_play:
        # A real 0.0 because he was inactive (see `PlayerOutcome.did_not_play`) -- label it so it
        # isn't read as a played-and-busted zero.
        tags = '<span class="tag dnp" title="Did not play -- scored 0 (inactive)">DNP</span>' + tags
    tags_html = f" {tags}" if tags else ""
    return f"<td{title_attr}>{html.escape(p.display_name)}{tags_html}</td>"


_ROSTER_POSITION_ORDER = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "FLEX": 4, "DST": 5}


def _slot_labels(players: tuple[PlayerOutcome, ...]) -> dict[str, str]:
    """canonical_id -> DK slot label for the one player who occupies the FLEX slot, when the lineup
    carries real positions rather than slot labels (the operator's own rows already carry "FLEX").
    A 9-man lineup has exactly one RB/WR/TE beyond the 2 RB / 3 WR / 1 TE minimums; DK itself doesn't
    mark which one sits in FLEX, so for display the lowest-salary player at that position is shown
    there (ties broken by name) -- deterministic, and independent of how anyone scored."""
    if any(p.position == "FLEX" for p in players):
        return {}
    by_pos: dict[str, list[PlayerOutcome]] = {}
    for p in players:
        by_pos.setdefault(p.position, []).append(p)
    for pos, minimum in (("RB", 2), ("WR", 3), ("TE", 1)):
        group = by_pos.get(pos, [])
        if len(group) == minimum + 1:
            flex = min(group, key=lambda p: (p.salary if p.salary is not None else 10**9, p.display_name))
            return {flex.canonical_id: "FLEX"}
    return {}


def _in_roster_order(players: tuple[PlayerOutcome, ...]) -> list[tuple[str, PlayerOutcome]]:
    """(slot label, player) in DK roster-slot order, QB-RB-RB-WR-WR-WR-TE-FLEX-DST -- `lineup.players`
    in the slate snapshot preserves whatever order the solver happened to emit (confirmed live: not
    slot order), so this is a real, needed sort, not just a stable no-op. A stable sort keeps
    same-position players (RB1 vs RB2, WR1 vs WR2 vs WR3) in their original relative order, since
    `PlayerOutcome.position` doesn't carry the slot number, only the position label."""
    flex = _slot_labels(players)
    labeled = [(flex.get(p.canonical_id, p.position), p) for p in players]
    return sorted(labeled, key=lambda lp: _ROSTER_POSITION_ORDER.get(lp[0], 99))


def _render_roster_table(players: tuple[PlayerOutcome, ...]) -> str:
    rows = "".join(
        f"<tr><td class=\"pos\">{slot}</td>{_player_name_cell(p)}<td>{p.team}</td>"
        f"<td class=\"num\">{_salary(p.salary)}</td>"
        f"<td class=\"num\">{_fmt(p.projected)}</td><td class=\"num\">{_fmt(p.actual)}</td>"
        f"<td class=\"num {_delta_class(p.delta)}\">{'--' if p.delta is None else f'{p.delta:+.1f}'}</td></tr>"
        for slot, p in _in_roster_order(players)
    )
    return (
        '<table class="roster-table"><thead><tr><th>Pos</th><th>Player</th><th>Team</th><th>Salary</th>'
        "<th>Proj</th><th>Actual</th><th>Delta</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _lineup_rows(lineup_outcomes: tuple[LineupOutcome, ...]) -> tuple[list[str], int]:
    scored = sorted((lo for lo in lineup_outcomes if lo.actual_total is not None), key=lambda lo: -lo.actual_total)
    unscored = [lo for lo in lineup_outcomes if lo.actual_total is None]
    rows = []
    for lo in scored + unscored:
        css = ' class="operator"' if lo.agent_id == "operator" else ""
        rows.append(
            f"<tr{css}><td>{html.escape(lo.label)}</td>"
            f"<td class=\"num\">{_fmt(lo.actual_total)}</td>"
            f"<td class=\"num\">{_fmt(lo.projected_total)}</td>"
            f"<td class=\"num\">{f'{lo.delta:+,.1f}' if lo.delta is not None else '--'}</td></tr>"
        )
        rows.append(
            '<tr class="detail-row"><td colspan="4"><details>'
            f"<summary>Roster ({len(lo.players)} players)</summary>"
            f"{_render_roster_table(lo.players)}"
            "</details></td></tr>"
        )
    return rows, len(unscored)


_LINEUP_THEAD = "<thead><tr><th>Lineup</th><th>Actual</th><th>Proj</th><th>Delta</th></tr></thead>"


def _render_lineup_table(
    lineup_outcomes: tuple[LineupOutcome, ...], archived_outcomes: tuple[LineupOutcome, ...] = ()
) -> str:
    rows, n_unscored = _lineup_rows(lineup_outcomes)
    note = (
        f'<p class="note">{n_unscored} lineup(s) not fully scored yet '
        f"(games not settled, or a name-match miss).</p>"
        if n_unscored
        else ""
    )
    archive = ""
    if archived_outcomes:
        archived_rows, _ = _lineup_rows(archived_outcomes)
        archive = (
            "<details><summary>"
            f"Archived agents ({len(archived_outcomes)}) -- retired or superseded, kept for historical comparison"
            f"</summary><table>{_LINEUP_THEAD}<tbody>{''.join(archived_rows)}</tbody></table></details>"
        )
    return (
        "<h2>Lineup Outcomes</h2><div class=\"card\"><table>"
        f"{_LINEUP_THEAD}"
        f"<tbody>{''.join(rows)}</tbody></table>{note}{archive}</div>"
    )


def _render_player_table(title: str, players: tuple[PlayerOutcome, ...], empty_message: str) -> str:
    if not players:
        return f"<h2>{html.escape(title)}</h2><div class=\"card\"><p>{html.escape(empty_message)}</p></div>"
    rows = "".join(
        f"<tr><td class=\"pos\">{p.position}</td>{_player_name_cell(p)}<td>{p.team}</td>"
        f"<td class=\"num\">{_salary(p.salary)}</td>"
        f"<td class=\"num\">{_fmt(p.projected)}</td><td class=\"num\">{_fmt(p.actual)}</td></tr>"
        for p in players
    )
    return (
        f"<h2>{html.escape(title)}</h2>"
        '<div class="card"><table><thead><tr><th>Pos</th><th>Player</th><th>Team</th><th>Salary</th>'
        "<th>Proj</th><th>Actual</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _render_process_grade(report: PostMortemReport) -> str:
    grade = report.process_grade
    if grade is None or grade.letter == "N/A":
        summary = grade.summary if grade else "Not computed."
        return f'<h2>Process Grade</h2><div class="card"><p class="note">N/A -- {html.escape(summary)}</p></div>'
    hits = "".join(f'<span class="pill hit">{html.escape(s)}</span>' for s in grade.signal_names_hit)
    misses = "".join(f'<span class="pill miss">{html.escape(s)}</span>' for s in grade.signal_names_missed)
    return (
        "<h2>Process Grade</h2><div class=\"card\">"
        f'<span class="grade">{html.escape(grade.letter)}</span> '
        f"<span>{grade.score:.0f}/100 -- {html.escape(grade.summary)}</span>"
        f"<div>{hits}{misses}</div></div>"
    )


def _render_chalk_comparison(report: PostMortemReport) -> str:
    chalk = report.chalk_comparison
    if chalk is None:
        return ""
    if chalk.infeasible:
        return f'<h2>Chalk Comparison</h2><div class="card"><p class="note">Not available -- {html.escape(chalk.reason)}</p></div>'
    body = f"Chalk actual: {_fmt(chalk.chalk_actual)} pts. Our best: {_fmt(chalk.our_actual)} pts."
    if chalk.delta is not None:
        verdict = "beat" if chalk.beat_chalk else "trailed"
        body += f" We {verdict} chalk by {abs(chalk.delta):.1f} pts."
    diffs = "".join(
        f"<li>{html.escape(ours)} vs {html.escape(theirs)}: {d:+.1f}</li>" for ours, theirs, d in chalk.differentiators
    )
    diffs_html = f"<ul>{diffs}</ul>" if diffs else ""
    return f'<h2>Chalk Comparison</h2><div class="card"><p>{body}</p>{diffs_html}</div>'


def _render_ceiling_patterns(report: PostMortemReport) -> str:
    patterns = report.ceiling_patterns
    if patterns is None or patterns.missed_count == 0:
        return '<h2>Ceiling Patterns</h2><div class="card"><p>No high scorers missed this week.</p></div>'
    highlights = "".join(f"<li>{html.escape(h)}</li>" for h in patterns.highlights)
    return (
        "<h2>Ceiling Patterns</h2><div class=\"card\">"
        f"<p>{patterns.missed_count} missed. {html.escape(patterns.salary_bucket_summary)}. "
        f"{html.escape(patterns.position_theme)}.</p><ul>{highlights}</ul></div>"
    )


def _render_contest_results(contest_results: tuple[ContestResult, ...]) -> str:
    if not contest_results:
        return ""
    total = len(contest_results)
    cashed = sum(1 for c in contest_results if c.cashed)
    rows = "".join(
        f"<tr><td>{html.escape(c.lineup_label)}</td><td>{html.escape(c.contest_name)}</td>"
        f"<td class=\"num\">{c.entries:,}</td><td class=\"num\">{c.rank:,}</td>"
        f"<td class=\"num\">{c.rank / c.entries * 100:.1f}%</td>"
        f"<td class=\"num\">{_fmt(c.fpts)}</td><td class=\"num\">${c.winnings:,.2f}</td>"
        f"<td><span class=\"badge {'cash' if c.cashed else 'miss'}\">{'CASHED' if c.cashed else 'missed'}</span></td></tr>"
        for c in sorted(contest_results, key=lambda c: c.rank / c.entries)
    )
    total_winnings = sum(c.winnings for c in contest_results)
    fee_summary = ""
    if all(c.entry_fee is not None for c in contest_results):
        fees = sum(c.entry_fee for c in contest_results)
        fee_summary = f", ${fees:,.2f} in fees, net ${total_winnings - fees:+,.2f}"
    return (
        f"<h2>Real Contest Results ({total} entries, {cashed} cashed, ${total_winnings:,.2f}{fee_summary})</h2>"
        '<div class="card"><table><thead><tr><th>Lineup</th><th>Contest</th><th>Entries</th>'
        "<th>Rank</th><th>Percentile</th><th>FPTS</th><th>Winnings</th><th>Result</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _season_record_rows(season_records: tuple[SeasonRecord, ...]) -> str:
    rows = []
    for r in season_records:
        label = r.agent_id if r.is_operator_lineup else agent_display_name(r.agent_id)
        basis_cls = "real" if r.basis == "real" else "est"
        basis_title = "Real DK contest entries" if r.basis == "real" else "Interpolated against the real contests you entered"
        cash_record = f"{r.contest_cashes}/{r.contest_entries}" if r.contest_entries else "--"
        delta_cls = "green" if (r.avg_delta or 0) > 0 else "red"
        best = f"{_fmt(r.best_week[1])} (wk{r.best_week[0]})" if r.best_week else "--"
        rows.append(
            f"<tr><td>{html.escape(label)} <span class=\"badge {basis_cls}\" title=\"{basis_title}\">{r.basis}</span></td>"
            f"<td class=\"num\">{r.wins}-{r.weeks_tracked - r.wins}</td>"
            f"<td class=\"num\">{cash_record}</td>"
            f"<td class=\"num {delta_cls}\">{'' if r.avg_delta is None else f'{r.avg_delta:+.1f}'}</td>"
            f"<td class=\"num\">{best}</td></tr>"
        )
    return "".join(rows)


_SEASON_THEAD = (
    "<thead><tr><th>Lineup / Agent</th><th>W-L (would-cash)</th>"
    "<th>Cashed</th><th>Avg Delta</th><th>Best Week</th></tr></thead>"
)


def _render_season_records(season_records: tuple[SeasonRecord, ...]) -> str:
    if not season_records:
        return ""
    active = tuple(r for r in season_records if r.is_operator_lineup or is_active_agent(r.agent_id))
    archived = tuple(r for r in season_records if not (r.is_operator_lineup or is_active_agent(r.agent_id)))
    archive = ""
    if archived:
        archive = (
            "<details><summary>"
            f"Archived agents ({len(archived)}) -- retired or superseded, records kept"
            f"</summary><table>{_SEASON_THEAD}<tbody>{_season_record_rows(archived)}</tbody></table></details>"
        )
    return (
        "<h2>Season Record (L1/L2/L3 individually + the 6 agents)</h2>"
        f'<div class="card"><table>{_SEASON_THEAD}<tbody>{_season_record_rows(active)}</tbody></table>{archive}'
        '<p class="note">"real" = your own DK contest entries. "est" = an agent never actually '
        "entered -- cash outcome is interpolated against the same real contests you played that "
        "week. The five pool agents track from week 5 (the redesign); the retired agents keep "
        "their earlier records.</p></div>"
    )


def _render_optimal(report: PostMortemReport) -> str:
    opt = report.optimal
    if opt is None:
        return ""
    if opt.infeasible or opt.lineup is None:
        return f'<h2>Optimal Lineup</h2><div class="card"><p>Unavailable: {html.escape(opt.reason)}</p></div>'
    fraction_rows = "".join(
        f"<tr><td>{html.escape(label)}</td><td class=\"num\">{_fmt(actual)}</td>"
        f"<td class=\"num\">{fraction:.0%}</td><td class=\"num\">{_fmt(opt.optimal_total - actual)}</td></tr>"
        for label, actual, fraction in opt.fractions
    )
    return (
        f"<h2>Optimal Lineup (perfect hindsight): {_fmt(opt.optimal_total)}</h2>"
        '<div class="card">'
        f"{_render_roster_table(opt.lineup.players)}"
        '<table><thead><tr><th>Our lineup</th><th>Actual</th><th>% of optimal</th><th>Gap</th></tr></thead>'
        f"<tbody>{fraction_rows}</tbody></table>"
        f'<p class="note">Best possible under the real roster shape and $50K cap, from players with a real '
        f"settled score ({opt.unresolved_count} pool players had none -- inactive or unmatched). Ties break "
        "toward the lower salary.</p></div>"
    )


def _render_exposure(report: PostMortemReport) -> str:
    meaningful = [p for p in report.player_exposure if p.count >= 3]
    if not meaningful:
        return '<h2>Player Exposure (3+ lineups)</h2><div class="card"><p>No player was rostered by 3 or more of this week\'s lineups.</p></div>'
    rows = "".join(
        f"<tr><td class=\"pos\">{p.position}</td><td>{html.escape(p.display_name)}</td><td>{p.team}</td>"
        f"<td class=\"num\">{p.count}/{len(report.lineup_outcomes)}</td>"
        f"<td class=\"num\">{_fmt(p.projected)}</td><td class=\"num\">{_fmt(p.actual)}</td>"
        f"<td class=\"num {'green' if (p.delta or 0) > 0 else 'red'}\">{'--' if p.delta is None else f'{p.delta:+.1f}'}</td></tr>"
        for p in meaningful
    )
    return (
        "<h2>Player Exposure (3+ lineups -- real portfolio decision impact)</h2>"
        '<div class="card"><table><thead><tr><th>Pos</th><th>Player</th><th>Team</th><th>Exposure</th>'
        "<th>Proj</th><th>Actual</th><th>Delta</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _render_positional(report: PostMortemReport) -> str:
    if not report.positional_deltas:
        return ""
    rows = "".join(
        f"<tr><td class=\"pos\">{d.position}</td><td class=\"num\">{d.n}</td>"
        f"<td class=\"num\">{_fmt(d.avg_projected)}</td><td class=\"num\">{_fmt(d.avg_actual)}</td>"
        f"<td class=\"num {'green' if d.avg_delta > 0 else 'red'}\">{d.avg_delta:+.1f}</td></tr>"
        for d in report.positional_deltas
    )
    return (
        "<h2>Positional Bias (avg delta, one vote per distinct player)</h2>"
        '<div class="card"><table><thead><tr><th>Pos</th><th># Players</th><th>Avg Proj</th>'
        "<th>Avg Actual</th><th>Avg Delta</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _stack_result_badge(hit: bool | None) -> str:
    if hit is None:
        return ""
    css = "cash" if hit else "miss"
    text = "HIT" if hit else "MISS"
    return f'<span class="badge {css}">{text}</span>'


def _render_stack_thesis(report: PostMortemReport) -> str:
    if not report.stack_thesis_reviews:
        return ""
    rows = []
    for r in report.stack_thesis_reviews:
        delta_cls = "" if r.hit is None else ("green" if r.hit else "red")
        delta_text = "--" if r.delta is None else f"{r.delta:+.1f}"
        stack_names = " + ".join(html.escape(n) for n in r.stack_player_names)
        rows.append(
            f"<tr><td>{html.escape(r.label)}</td><td>{stack_names}</td>"
            f"<td class=\"num\">{_fmt(r.projected)}</td><td class=\"num\">{_fmt(r.actual)}</td>"
            f"<td class=\"num {delta_cls}\">{delta_text}</td>"
            f"<td>{_stack_result_badge(r.hit)}</td></tr>"
        )
    rows = "".join(rows)
    return (
        "<h2>Did Each Agent's Named Stack Thesis Hit?</h2>"
        '<div class="card"><table><thead><tr><th>Agent</th><th>Core Stack</th><th>Proj</th>'
        "<th>Actual</th><th>Delta</th><th>Result</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _render_redesign_outcomes(outcomes: tuple[RedesignLineupOutcome, ...]) -> str:
    if not outcomes:
        return ""
    rows = []
    for o in sorted(outcomes, key=lambda o: -(o.actual_total if o.actual_total is not None else float("-inf"))):
        roster = ", ".join(
            f"{html.escape(p.display_name)} {_fmt(p.actual) if p.actual is not None else 'n/a'}" for p in o.players
        )
        detail = roster or html.escape(o.note)
        rows.append(
            f"<tr><td>{html.escape(o.agent_id)}</td><td class=\"num\">{_fmt(o.projected_total)}</td>"
            f"<td class=\"num\">{_fmt(o.actual_total)}</td><td class=\"num\">{_fmt(o.delta)}</td>"
            f"<td>{html.escape(', '.join(o.views))}</td><td>{detail}</td></tr>"
        )
    return (
        "<h2>Redesign Pipeline Lineups (not entered -- graded against real scores)</h2>"
        '<div class="card"><table><thead><tr><th>Agent</th><th>Proj</th><th>Actual</th><th>Delta</th>'
        "<th>Views</th><th>Players (actual)</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _pct(x: float | None) -> str:
    return "--" if x is None else f"{x * 100:.0f}%"


def _call_chip(color: str) -> str:
    return f'<span class="call {html.escape(color)}">{html.escape(color)}</span>'


def _summary_rows(rows: list[dict]) -> str:
    order = {"green": 0, "yellow": 1, "red": 2}
    out = []
    for r in sorted(rows, key=lambda r: order.get(str(r["group"]), 9)):
        out.append(
            f"<tr><td>{_call_chip(str(r['group']))}</td><td class=\"num\">{r['n']}</td><td class=\"num\">{_fmt(r['mean_proj'])}</td>"
            f"<td class=\"num\">{_fmt(r['mean_actual'])}</td><td class=\"num\">{r['mean_ratio']:.2f}</td>"
            f"<td class=\"num\">{_pct(r['top5_rate'])}</td><td class=\"num\">{_pct(r['beat_q90_rate'])}</td></tr>"
        )
    return "".join(out)


def _render_call_ledger(learning: LearningInputs | None, week: int) -> str:
    if learning is None or not learning.scored_calls:
        return ""
    season_calls = [s for s in learning.scored_calls if s.call.source == "analyst"]
    this_week = [s for s in season_calls if s.call.week == week]
    head = "<thead><tr><th>Call</th><th>n</th><th>Avg proj</th><th>Avg actual</th><th>Actual / proj</th><th>Top-5 at pos</th><th>Beat own q90</th></tr></thead>"
    tables = ""
    for label, group in ((f"Week {week}", this_week), ("Season to date", season_calls)):
        if group:
            tables += f"<h3 class=\"why\" style=\"margin:10px 0 4px\">{label}</h3><table>{head}<tbody>{_summary_rows(summarize(group))}</tbody></table>"
    movers = sorted(this_week, key=lambda s: -abs(s.call.expected_mult - 1.0) if s.call.expected_mult is not None else 0)
    movers = [s for s in movers if s.call.color != "yellow"][:14]
    rows = ""
    for s in movers:
        gap_cls = "green" if s.ratio >= 1.0 else "red"
        rows += (
            f"<tr><td>{_call_chip(s.call.color)}</td><td>{html.escape(s.call.name)} <span class=\"why\">{html.escape(s.call.position)}-{html.escape(s.call.team)}</span></td>"
            f"<td class=\"num\">{_fmt(s.proj)}</td><td class=\"num\">{(s.call.expected_mult or 0):.2f}x</td><td class=\"num\">{_fmt(s.actual)}</td>"
            f"<td class=\"num {gap_cls}\">{s.ratio:.2f}</td><td class=\"why\">{html.escape(s.call.rationale[:150])}</td></tr>"
        )
    calls_tbl = (
        f"<h3 class=\"why\" style=\"margin:12px 0 4px\">Week {week}: the green and red calls and what happened</h3><table><thead><tr><th>Call</th><th>Player</th><th>Proj</th>"
        f"<th>Our mult</th><th>Actual</th><th>Actual / proj</th><th>Why we made it</th></tr></thead><tbody>{rows}</tbody></table>"
        if rows else ""
    )
    return (
        "<h2>Pre-Game Call Ledger</h2>"
        '<div class="card"><p class="why">Every player the analysts boosted (green) or cut (red) in their scenario branches, graded against what he scored. '
        "Green should beat yellow, and yellow red, if the calls add anything beyond the projection.</p>"
        f"{tables}{calls_tbl}</div>"
    )


def _render_game_reads(reads: list[GameRead] | None, week: int) -> str:
    if not reads:
        return ""
    cards = []
    for g in reads:
        qrows = ""
        for q in g.questions:
            verdict = '<span class="badge cash">HIT</span>' if q.hit else '<span class="badge miss">MISS</span>'
            kind = "game script" if q.is_lead else "matchup"
            stated = _pct(q.adjusted)
            qrows += (
                f"<tr><td>{verdict}</td><td>{html.escape(q.text)}</td><td class=\"why\">{kind}</td>"
                f"<td class=\"num\">{stated} <span class=\"why\">(base {_pct(q.anchor)})</span></td>"
                f"<td class=\"num\">{q.actual:.3f}<span class=\"why\"> vs {q.threshold:g}</span></td></tr>"
            )
        brows = ""
        for b in sorted(g.branches, key=lambda b: -b.prob):
            cls = ' class="branch realized"' if b.realized else ' class="branch"'
            tag = " &larr; what happened" if b.realized else ""
            brows += f"<tr{cls}><td class=\"num\">{b.prob * 100:.0f}%</td><td>{html.escape(b.description)}{tag}</td></tr>"
        wx = f'<div class="wx">Actual conditions: {html.escape(g.actual_weather)}</div>' if g.actual_weather else ""
        unresolved = f'<div class="why">{g.unresolved_questions} question(s) could not be resolved from play-by-play.</div>' if g.unresolved_questions else ""
        rp = f'<div class="why">The branch that happened was given {g.realized_prob * 100:.0f}% (a uniform spread over four branches is 25%).</div>' if g.realized_prob is not None else ""
        cards.append(
            f'<div class="card read-card"><h3>{html.escape(g.game_id)}</h3><div class="headline">{html.escape(g.headline)}</div>{wx}'
            f"<table><thead><tr><th></th><th>Question we asked</th><th></th><th>Our probability</th><th>Actual</th></tr></thead><tbody>{qrows}</tbody></table>"
            f'<table style="margin-top:8px"><thead><tr><th>Prob</th><th>Scenario</th></tr></thead><tbody>{brows}</tbody></table>{rp}{unresolved}</div>'
        )
    return f"<h2>Game Reads: What We Expected vs What Happened (Week {week})</h2>" + "".join(cards)


def _render_learning_loop(learning: LearningInputs | None, adjustments: tuple[Adjustment, ...], lineup_avgs: dict[int, float] | None) -> str:
    if learning is None or not learning.calibration:
        return ""
    by_week: dict[int, list[ScoredCall]] = {}
    for s in learning.scored_calls:
        if s.call.source == "analyst":
            by_week.setdefault(s.call.week, []).append(s)
    changes: dict[int, list[Adjustment]] = {}
    for a in adjustments:
        changes.setdefault(a.effective_week, []).append(a)
    weeks = sorted({r["week"] for r in learning.calibration} | set(changes))
    cal = {r["week"]: r for r in learning.calibration}
    rows = ""
    for w in weeks:
        c = cal.get(w)
        if c:
            ratios = {str(r["group"]): r for r in summarize(by_week.get(w, []))}
            def ratio(color):
                r = ratios.get(color)
                return "--" if r is None else f"{r['mean_ratio']:.2f} <span class=\"why\">(n={r['n']})</span>"
            la = "" if not lineup_avgs or w not in lineup_avgs else f"{lineup_avgs[w]:.1f}"
            ev = f"{_pct(c['event_stated'])} &rarr; {_pct(c['event_real'])} <span class=\"why\">(n={c['event_n']})</span>" if c["event_n"] else "--"
            ld = f"{_pct(c['lead_stated'])} &rarr; {_pct(c['lead_real'])} <span class=\"why\">(n={c['lead_n']})</span>" if c["lead_n"] else "--"
            br = f"{c['brier_adjusted']:.3f} / {c['brier_anchor']:.3f}" if c["brier_adjusted"] is not None else "--"
            rows += (f"<tr><td>{w}</td><td>{ld}</td><td>{ev}</td><td class=\"num\">{br}</td><td class=\"num\">{ratio('green')}</td>"
                     f"<td class=\"num\">{ratio('yellow')}</td><td class=\"num\">{ratio('red')}</td><td class=\"num\">{la}</td></tr>")
        for a in changes.get(w, []):
            rows += f'<tr class="changeline"><td colspan="8">&#9650; Week {w} onward: {html.escape(a.change)} ({html.escape(a.ref)})</td></tr>'
    adj_rows = "".join(
        f"<tr><td>{html.escape(a.date)}</td><td class=\"num\">{a.effective_week}</td><td>{html.escape(a.finding)}</td><td>{html.escape(a.change)}</td>"
        f"<td>{html.escape(a.ref)}</td><td class=\"why\">{html.escape(a.watch)}</td></tr>"
        for a in adjustments
    )
    adj_tbl = (
        "<h3 class=\"why\" style=\"margin:14px 0 4px\">Adjustments we've made, and what to watch</h3>"
        "<table><thead><tr><th>Date</th><th>Live from wk</th><th>What the postmortem showed</th><th>What we changed</th><th>Ref</th><th>What to watch</th></tr></thead>"
        f"<tbody>{adj_rows}</tbody></table>"
        if adj_rows else ""
    )
    return (
        "<h2>Learning Loop: Are Our Reads Improving?</h2>"
        '<div class="card"><p class="why">Stated vs actual: how often the events we asked about happened against the probability we gave them '
        "(game-script questions, then matchup-event questions). Brier is adjusted / league base rate; lower is better, and 0.25 is a coin flip. "
        "The right-hand columns are realized points as a share of projection for our green, yellow and red calls. "
        "The highlighted rows mark when a change went live, so the weeks after it can be read against the weeks before.</p>"
        "<table><thead><tr><th>Wk</th><th>Game script: stated &rarr; actual</th><th>Matchup events: stated &rarr; actual</th><th>Brier (ours / base)</th>"
        f"<th>Green act/proj</th><th>Yellow</th><th>Red</th><th>Our lineups avg</th></tr></thead><tbody>{rows}</tbody></table>{adj_tbl}</div>"
    )


def _render_weather_check(checks: tuple[WeatherCheck, ...], baseline: float | None, week: int, logged_weeks: int) -> str:
    if not checks:
        return (
            "<h2>Weather: Forecast vs What Happened</h2><div class=\"card\"><p class=\"why\">No weather forecasts logged yet for the games on file. "
            "Forecasts are appended by the build scripts, the live dashboard and <code>scripts/log_weather.py</code> (run it right before lock); "
            "once a week's games are played this section scores them.</p></div>"
        )
    this_week = [c for c in checks if c.forecast is not None and c.forecast.week == week]
    rows = ""
    for c in sorted(this_week, key=lambda c: (c.forecast.expected_proe_shift or 0.0)):
        f, a = c.forecast, c.actual
        if f.is_indoor:
            continue
        fc = f"{f.temperature_f:.0f}&deg;F, {f.wind_mph:.0f} mph, {html.escape(str(f.precipitation_band or ('wet' if f.has_precipitation else 'dry')).replace('_', ' '))}" if f.wind_mph is not None and f.temperature_f is not None else "n/a"
        ac = f"{a['temp']:.0f}&deg;F, {a['wind']:.0f} mph, {'wet' if a['wet'] else 'dry'}" if a["temp"] is not None and a["wind"] is not None else html.escape(str(a["text"] or "n/a"))
        err = "" if c.wind_error is None else f"{c.wind_error:+.0f} mph"
        wet = "" if c.wet_forecast_right is None else ("<span class=\"green\">right</span>" if c.wet_forecast_right else "<span class=\"red\">wrong</span>")
        exp = f"{f.expected_proe_shift:+.1f}" if f.expected_proe_shift is not None else "--"
        act = "--" if c.actual_shift is None else f"{c.actual_shift:+.1f}"
        vs = "--" if c.vs_line is None else f"{c.vs_line:+.1f}"
        rows += (
            f"<tr><td>{html.escape(c.game_id)}</td><td>{fc}</td><td>{ac}</td><td class=\"num\">{err}</td><td>{wet}</td>"
            f"<td class=\"num\">{exp}</td><td class=\"num\">{act}</td><td class=\"num\">{vs}</td><td class=\"num\">{c.pass_attempts if c.pass_attempts is not None else '--'}</td></tr>"
        )
    mc = model_check(checks)
    mrows = "".join(
        f"<tr><td>{html.escape(r['severity'])}</td><td class=\"num\">{r['n']}</td><td class=\"num\">{r['expected_shift']:+.1f}</td>"
        f"<td class=\"num\">{r['actual_shift']:+.1f}</td><td class=\"num\">{'--' if r['vs_line'] is None else format(r['vs_line'], '+.1f')}</td></tr>" for r in mc
    )
    base = "" if baseline is None else f" Realized shift = the game's pass rate over expected minus {baseline:+.1f}, the average for calm, dry outdoor games this season."
    return (
        "<h2>Weather: Forecast vs What Happened</h2>"
        "<div class=\"card\"><p class=\"why\">The last forecast we logged before kickoff, next to the conditions the play-by-play recorded, and what the game did. "
        "Expected shift is our model's call on pass rate over expected (points); realized shift is what happened." + base + "</p>"
        "<table><thead><tr><th>Game</th><th>Forecast</th><th>Actual</th><th>Wind error</th><th>Wet?</th><th>Expected shift</th><th>Realized shift</th><th>Pts vs line</th><th>Pass att</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<h3 class=\"why\" style=\"margin:14px 0 4px\">Model check, all {logged_weeks} logged week(s): is the shift we expect the shift we get?</h3>"
        "<table><thead><tr><th>Forecast severity</th><th>Games</th><th>Avg expected shift</th><th>Avg realized shift</th><th>Avg pts vs line</th></tr></thead>"
        f"<tbody>{mrows}</tbody></table></div>"
    )


def render_postmortem_html(
    report: PostMortemReport,
    *,
    contest_results: tuple[ContestResult, ...] = (),
    season_records: tuple[SeasonRecord, ...] = (),
    redesign_outcomes: tuple[RedesignLineupOutcome, ...] = (),
    learning: LearningInputs | None = None,
    adjustments: tuple[Adjustment, ...] = (),
    lineup_avgs: dict[int, float] | None = None,
    weather_checks: tuple[WeatherCheck, ...] = (),
    weather_baseline: float | None = None,
    weather_logged_weeks: int = 0,
) -> str:
    return f"""<!doctype html>
<html>
<head><meta charset="utf-8">{_STYLE}</head>
<body>
<h1>Postmortem -- Season {report.season}, Week {report.week}</h1>
<p class="meta">{len(report.lineup_outcomes)} lineup(s) tracked.</p>
{_render_lineup_table(report.lineup_outcomes, report.archived_lineup_outcomes)}
{_render_season_records(season_records)}
{_render_learning_loop(learning, adjustments, lineup_avgs)}
{_render_weather_check(weather_checks, weather_baseline, report.week, weather_logged_weeks)}
{_render_game_reads((learning.reads_by_week.get(report.week) if learning else None), report.week)}
{_render_call_ledger(learning, report.week)}
{_render_contest_results(contest_results)}
{_render_redesign_outcomes(redesign_outcomes)}
{_render_process_grade(report)}
{_render_chalk_comparison(report)}
{_render_optimal(report)}
{_render_player_table("Top Performers", report.top_performers, "No real settled scores yet.")}
{_render_player_table("Missed Players (real scorers, not on any of our lineups)", report.missed_players, "No high scorers missed this week.")}
{_render_exposure(report)}
{_render_positional(report)}
{_render_stack_thesis(report)}
{_render_ceiling_patterns(report)}
</body>
</html>
"""
