"""Third-party commentary for an evidence packet: verbatim excerpts from the captured RotoGrinders / Footballguys articles that mention
a game's teams or listed players.

This is deliberately NOT evidence. The packet's numbers are what a thesis may cite; articles are other people's opinions (and, for
RotoGrinders, mixed DraftKings/FanDuel and often gated to a free preview). They reach the analysts as clearly labeled context so a
game read can notice what the numbers cannot (a returning player, a consensus the field will pile into, beat-writer news) and say
whether it agrees -- the model reasons about it, in the open, rather than code deciding what an article "means" (see the
reasoning-not-rules convention). Nothing here scores, ranks or filters an opinion by its content: selection is purely mechanical
(recent enough, not about a different week, mentions this game), and every excerpt is the article's own text.

Pure: no network, no files. `scripts/*` load the archives and pass `ArticleDoc`s in.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass
from typing import Iterable

from nfl_dfs.ingestion.odds_api import TEAM_NAME_TO_ABBR

SCORE_CAP = 6  # a list of ten names is not six times as relevant as a paragraph about two
MAX_SNIPPETS = 10  # per game
MAX_PER_ARTICLE = 3  # so one long survey cannot crowd out every other source
SNIPPET_CHARS = 900
LEAD_CHARS = 120  # an excerpt starts this far before its first mention
UNIT_MIN_LINE = 60  # a line shorter than this that does not end a sentence is a fragment (a name, a table cell) -> merged with its neighbour
_SENTENCE_END = (".", "?", "!", '"', "\u201d", ")")
_WEEK_RE = re.compile(r"week[-\s_]*(\d{1,2})", re.IGNORECASE)
# not DFS content at all (a survivor/confidence-pool piece mentions a team without saying anything about its players)
_SKIP_TITLE_RE = re.compile(r"confidence pool|survivor", re.IGNORECASE)
_FD_RE = re.compile(r"fanduel", re.IGNORECASE)
_DK_RE = re.compile(r"draftkings", re.IGNORECASE)

# Packet team codes that differ from the odds-API codes, and nickname collisions to avoid.
_ABBR_ALIASES = {"LA": "LAR", "JAC": "JAX", "WSH": "WAS"}
NICKNAME_BY_ABBR: dict[str, str] = {abbr: full.split()[-1] for full, abbr in TEAM_NAME_TO_ABBR.items()}


@dataclass(frozen=True)
class ArticleDoc:
    """The source-neutral view of one archived article."""

    source: str  # "RotoGrinders" | "Footballguys"
    slug: str
    title: str
    author: str | None
    published_date: str | None  # "YYYY-MM-DD"
    text: str
    is_gated: bool = False  # RotoGrinders paywall: `text` is a free preview only
    platform_mixed: bool = False  # covers DraftKings AND FanDuel with no per-platform split


@dataclass(frozen=True)
class CommentarySnippet:
    source: str
    title: str
    author: str | None
    published_date: str | None
    is_gated: bool
    platform_mixed: bool
    text: str  # the article's own words, verbatim (whitespace collapsed, possibly truncated with an ellipsis)
    mentions: tuple[str, ...]  # what in the excerpt matched this game (players / team nicknames), for the reader


def _parse_date(s: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s[:10]) if s else None
    except ValueError:
        return None


def _other_week(doc: ArticleDoc, week: int) -> bool:
    """True when the title/slug names a week that is not this one (the previous week's pieces are inside the date window on Fri-Sun)."""
    found = {int(m) for m in _WEEK_RE.findall(f"{doc.title} {doc.slug}")}
    return bool(found) and week not in found


def week_start(as_of: dt.date) -> dt.date:
    """The Tuesday that opened this NFL week (the day after Monday night): anything published before it is last week's news --
    including last Saturday's slate, which a plain "7 days" window lets through on Friday."""
    return as_of - dt.timedelta(days=(as_of.weekday() - 1) % 7)


def eligible(doc: ArticleDoc, *, week: int, as_of: dt.date) -> bool:
    d = _parse_date(doc.published_date)
    if d is None or d > as_of or d < week_start(as_of):
        return False
    fanduel_only = bool(_FD_RE.search(doc.title)) and not _DK_RE.search(doc.title)  # same rule as the circumstance engine: this is a DraftKings project
    return not _other_week(doc, week) and not _SKIP_TITLE_RE.search(doc.title) and not fanduel_only


def units(text: str) -> list[str]:
    """Split an article body into readable units. The archive keeps one source line per row, and tables/bylines put a name or a score on
    its own line, so a line only closes a unit when it ends a sentence; fragments are merged into the unit that follows."""
    out: list[str] = []
    buf: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        buf.append(line)
        if line.endswith(_SENTENCE_END) and len(line) >= UNIT_MIN_LINE:
            out.append(" ".join(buf))
            buf = []
    if buf:
        out.append(" ".join(buf))
    return [re.sub(r"\s+", " ", u).strip() for u in out if u.strip()]


def _strip_suffix(name: str) -> str:
    return re.sub(r"\s+(?:jr\.?|sr\.?|ii|iii|iv|v)$", "", name.strip(), flags=re.IGNORECASE)


class _NamePattern:
    """`full` always matches; `bare` (unique last name) matches only when it is not the tail of a DIFFERENT person's name -- "Josh Johnson"
    must not count as a mention of a listed "Ty Johnson"."""

    def __init__(self, full: re.Pattern[str], bare: re.Pattern[str] | None, first: str):
        self.full, self.bare, self.first = full, bare, first.lower()

    def search(self, unit: str) -> re.Match[str] | None:
        m = self.full.search(unit)
        if m or self.bare is None:
            return m
        for b in self.bare.finditer(unit):
            prev = re.search(r"([A-Za-z][A-Za-z.'\u2019-]*)\s+$", unit[: b.start()])
            if prev and prev.group(1)[0].isupper() and prev.group(1).lower() != self.first:
                continue  # preceded by another capitalized first name
            return b
        return None


def _name_patterns(players: Iterable[tuple[str, str]]) -> dict[str, "_NamePattern"]:
    """`{display name: regex}`: the full name always; the bare last name too when it is unique among this game's listed players and at least
    4 letters (articles say "Jacobs", not "Josh Jacobs", the second time)."""
    names = [_strip_suffix(n) for n, _team in players]
    last = {n: n.split()[-1] for n in names if " " in n}
    counts: dict[str, int] = {}
    for l in last.values():
        counts[l.lower()] = counts.get(l.lower(), 0) + 1
    pats: dict[str, _NamePattern] = {}
    for n in names:
        l = last.get(n)
        bare = re.compile(rf"\b{re.escape(l)}\b") if l and len(l) >= 4 and counts[l.lower()] == 1 else None
        pats[n] = _NamePattern(re.compile(rf"\b{re.escape(n)}\b", re.IGNORECASE), bare, n.split()[0])
    return pats


def _team_pattern(abbrs: Iterable[str]) -> dict[str, re.Pattern[str]]:
    out = {}
    for a in abbrs:
        nick = NICKNAME_BY_ABBR.get(_ABBR_ALIASES.get(a, a))
        if nick:
            out[nick] = re.compile(rf"\b{re.escape(nick)}\b", re.IGNORECASE)
    return out


def _excerpt(unit: str, first_hit: int) -> str:
    if len(unit) <= SNIPPET_CHARS:
        return unit
    start = max(0, first_hit - LEAD_CHARS)
    end = min(len(unit), start + SNIPPET_CHARS)
    return ("\u2026" if start > 0 else "") + unit[start:end].strip() + ("\u2026" if end < len(unit) else "")


def select_for_game(
    articles: Iterable[ArticleDoc], *, teams: tuple[str, str], players: Iterable[tuple[str, str]], week: int, as_of: dt.date,
) -> tuple[CommentarySnippet, ...]:
    """Up to `MAX_SNIPPETS` verbatim excerpts about this game. `players` is `(display_name, team)` for the packet's listed players.
    A unit qualifies when it names a listed player or a team nickname; more distinct matches rank higher, then the newer article."""
    pname = _name_patterns(players)
    pteam = _team_pattern(teams)
    scored: list[tuple[int, str, str, ArticleDoc, str, tuple[str, ...]]] = []
    seen: set[str] = set()
    for doc in articles:
        if not eligible(doc, week=week, as_of=as_of):
            continue
        for unit in units(doc.text):
            key = unit.lower()
            if key in seen:
                continue
            hits: list[tuple[int, str, int]] = []  # (position, label, weight)
            for label, pat in pname.items():
                m = pat.search(unit)
                if m:
                    hits.append((m.start(), label, 2))
            for label, pat in pteam.items():
                m = pat.search(unit)
                if m:
                    hits.append((m.start(), label, 1))
            if not hits:
                continue
            seen.add(key)
            hits.sort()
            score = min(SCORE_CAP, sum(w for _p, _l, w in hits))
            scored.append((score, doc.published_date or "", doc.slug, doc, _excerpt(unit, hits[0][0]), tuple(l for _p, l, _w in hits)))
    # highest score first; among equal scores the newer article first
    scored.sort(key=lambda t: (-t[0], _neg_date(t[1]), t[2]))
    chosen: list[CommentarySnippet] = []
    per_article: dict[str, int] = {}
    for _score, _d, slug, doc, text, mentions in scored:
        if per_article.get(slug, 0) >= MAX_PER_ARTICLE:
            continue
        per_article[slug] = per_article.get(slug, 0) + 1
        chosen.append(CommentarySnippet(doc.source, doc.title, doc.author, doc.published_date, doc.is_gated, doc.platform_mixed, text, mentions))
        if len(chosen) >= MAX_SNIPPETS:
            break
    return tuple(chosen)


def _neg_date(s: str) -> int:
    d = _parse_date(s)
    return -d.toordinal() if d else 0


def digest(snippets: Iterable[CommentarySnippet]) -> str:
    """A stable short hash of what commentary a game carries: part of the analyst cache key, so a newly captured article re-asks the
    games it is about and nothing else."""
    h = hashlib.sha256()
    for s in snippets:
        h.update(f"{s.source}|{s.title}|{s.published_date}|{s.text}\n".encode())
    return h.hexdigest()[:16]


def render_commentary(snippets: Iterable[CommentarySnippet], *, max_snippets: int | None = None, max_chars: int | None = None) -> list[str]:
    """Prompt lines for the commentary section ([] when there is none)."""
    snippets = list(snippets)[:max_snippets] if max_snippets else list(snippets)
    if not snippets:
        return []
    out = [
        "",
        "## Third-party commentary (excerpts from captured articles: other analysts' OPINIONS, unverified; NOT packet evidence and NOT citeable -- see the COMMENTARY rule)",
    ]
    for s in snippets:
        flags = [f for f, on in (("gated: free preview only", s.is_gated), ("DK+FD mixed", s.platform_mixed)) if on]
        head = f"{s.source}: {s.title}" + (f" ({s.author})" if s.author else "") + f", {s.published_date or 'undated'}" + (f" [{'; '.join(flags)}]" if flags else "")
        text = s.text if not max_chars or len(s.text) <= max_chars else s.text[:max_chars].rstrip() + "\u2026"
        out.append(f"- {head} -- re: {', '.join(s.mentions[:6])}\n  \"{text}\"")
    return out
