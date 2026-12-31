"""Parse an archived NBA injury PDF and choose the report in effect at a time.

SPO-179 stores the PDF and sets ``injury_reports.parse_status`` to ``ok``
once the bytes are archived. This module reads those bytes back from the
row's ``s3_key`` or from a local path, then writes ``injury_report_rows``.

A player row keeps the PDF's ``game`` (the matchup), team, name, status,
and reason in memory. The table has no game column, so the write stores
``team_id``, ``player_raw``, ``player_id``, ``status``, ``reason``, and
``match_method``. ``player_id`` stays null when the name does not match one
BDL player. ``injury_unmatched_metrics`` is the unmatched count and rate.

``select_injury_report_as_of`` returns the row with the greatest
``published_at_et`` whose report was public at ``T``. Before 2025-12-22 that
is 31 minutes after ``published_at_et``. ``published_at_et`` is
a ``timestamptz``, so the comparison is the absolute instant. Eastern wall
times, including the spring-forward gap and the repeated fall-back hour, are
converted to that instant first. Two rows with the same instant use the
higher ``report_id``.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from typing import Any

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTComponent

from ingest.injury_reports import latest_public
from ingest.schedule import path_inside_repository

_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})
_PAGE = re.compile(r"page \d+ of \d+")
_WORD_GAP = 2.0
_HEADER_PHRASES = (
    ("game_date", ("game", "date")),
    ("game_time", ("game", "time")),
    ("matchup", ("matchup",)),
    ("team", ("team",)),
    ("player_name", ("player", "name")),
    ("status", ("current", "status")),
    ("reason", ("reason",)),
)
_REQUIRED_HEADERS = frozenset(name for name, _phrase in _HEADER_PHRASES)
_FOLD = str.maketrans(
    {
        "ø": "o",
        "Ø": "o",
        "ł": "l",
        "Ł": "l",
        "đ": "d",
        "Đ": "d",
        "ð": "d",
        "Ð": "d",
        "þ": "th",
        "Þ": "th",
        "æ": "ae",
        "Æ": "ae",
        "œ": "oe",
        "Œ": "oe",
        "ß": "ss",
        "ı": "i",
    }
)
_GLUE = str.maketrans(
    {
        "'": "",
        "’": "",
        "‘": "",
        "`": "",
        "ʼ": "",
        ".": "",
        "-": "",
        "‐": "",
        "‑": "",
        "–": "",
        "—": "",
        "−": "",
    }
)
# PDF wording that is not the full_name BDL stores for that club.
_TEAM_ALIASES: dict[str, tuple[str, ...]] = {
    "la clippers": ("LAC",),
    "los angeles clippers": ("LAC",),
    "la lakers": ("LAL",),
    "los angeles lakers": ("LAL",),
}


class InjuryParseError(Exception):
    """The archived PDF could not be read or the report row is missing."""


@dataclass(frozen=True)
class ParsedInjuryRow:
    """One player line from the PDF.

    ``game`` is the matchup (``NSQ@SSQ``). ``player_name`` is the text from
    the PDF, including accents and suffixes.
    """

    game: str
    game_date: str
    game_time: str
    team: str
    player_name: str
    status: str
    reason: str


@dataclass(frozen=True)
class PlayerRecord:
    """One BDL player, as stored on ``players``."""

    player_id: int
    first_name: str
    last_name: str
    full_name: str
    team_id: int | None


@dataclass(frozen=True)
class TeamRecord:
    """One team, as stored on ``teams``."""

    team_id: int
    abbreviation: str
    full_name: str


@dataclass(frozen=True)
class PlayerMatch:
    """The BDL player chosen for a PDF name.

    ``match_method`` is ``exact``, ``normalized``, ``team``, or ``unmatched``.
    ``player_id`` is null only for ``unmatched``.
    """

    player_id: int | None
    match_method: str


@dataclass(frozen=True)
class SelectedInjuryReport:
    """The report in effect at a timestamp."""

    report_id: int
    url: str
    published_at: datetime
    sha256: str
    s3_key: str
    parse_status: str


@dataclass(frozen=True)
class UnmatchedName:
    """A stored row whose ``player_id`` is null."""

    report_id: int
    team_id: int
    player_raw: str


@dataclass(frozen=True)
class UnmatchedMetrics:
    """How many stored rows have no BDL player.

    ``rate`` is ``unmatched / total``. An empty report has rate 0.
    """

    total: int
    unmatched: int
    names: tuple[UnmatchedName, ...]
    report_id: int | None = None

    @property
    def rate(self) -> Fraction:
        """Return unmatched/total, or 0 when the report has no rows."""
        if self.total == 0:
            return Fraction(0, 1)
        return Fraction(self.unmatched, self.total)


@dataclass(frozen=True)
class ParseOutcome:
    """What one parse wrote.

    ``stored`` is the number of rows written. ``unmatched`` counts stored
    rows with a null ``player_id``. ``unresolved`` is PDF names whose team
    text did not map to ``teams``; those names are not inserted, because
    ``team_id`` is required. A failure leaves any previous rows in place
    and sets ``parse_status`` to ``failed``.
    """

    report_id: int
    parse_status: str
    stored: int
    unmatched: int
    unresolved: tuple[str, ...]


@dataclass(frozen=True)
class _Glyph:
    text: str
    x0: float
    x1: float
    y0: float


@dataclass(frozen=True)
class _NameForms:
    kept_spaced: frozenset[str]
    kept_compact: frozenset[str]
    stripped_spaced: frozenset[str]
    stripped_compact: frozenset[str]


def _as_utc(instant: datetime) -> datetime:
    """Return ``instant`` as UTC. A naive value is rejected."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return instant.astimezone(UTC)


def _clean(text: str) -> str:
    """Collapse whitespace, including a double space inside a PDF name."""
    return " ".join(text.split())


def _fold(text: str) -> str:
    """Drop accents and case. ``Jokić`` and ``Schröder`` land on ASCII letters."""
    translated = text.translate(_FOLD)
    decomposed = unicodedata.normalize("NFKD", translated)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.casefold()


def _name_tokens(text: str) -> list[str]:
    return [token for token in re.split(r"[^0-9a-z]+", text) if token]


def _strip_suffix(tokens: list[str]) -> list[str]:
    """Drop a trailing Jr, Sr, II, III, or IV. A leading Jr stays."""
    trimmed = list(tokens)
    while trimmed and trimmed[-1] in _SUFFIXES:
        trimmed.pop()
    return trimmed


def _forms(name: str) -> _NameForms:
    """Build spaced and compact keys, with and without a trailing suffix.

    Punctuation is both a splitter (``P.J.`` becomes ``p j``) and something
    that can disappear (``P.J.`` becomes ``pj``, ``Karl-Anthony`` becomes
    ``karlanthony``). Callers match on either shape.
    """
    folded = _fold(name)
    variants = (_name_tokens(folded), _name_tokens(folded.translate(_GLUE)))
    kept_spaced: set[str] = set()
    kept_compact: set[str] = set()
    stripped_spaced: set[str] = set()
    stripped_compact: set[str] = set()
    for tokens in variants:
        if not tokens:
            continue
        kept_spaced.add(" ".join(tokens))
        kept_compact.add("".join(tokens))
        stripped = _strip_suffix(tokens)
        if stripped:
            stripped_spaced.add(" ".join(stripped))
            stripped_compact.add("".join(stripped))
    return _NameForms(
        frozenset(kept_spaced),
        frozenset(kept_compact),
        frozenset(stripped_spaced),
        frozenset(stripped_compact),
    )


def _union_forms(parts: Sequence[_NameForms]) -> _NameForms:
    return _NameForms(
        frozenset().union(*(part.kept_spaced for part in parts)),
        frozenset().union(*(part.kept_compact for part in parts)),
        frozenset().union(*(part.stripped_spaced for part in parts)),
        frozenset().union(*(part.stripped_compact for part in parts)),
    )


def _is_suffix_word(word: str) -> bool:
    """True when ``word`` is Jr, Sr, II, III, or IV, ignoring a trailing period."""
    tokens = _name_tokens(_fold(word))
    return len(tokens) == 1 and tokens[0] in _SUFFIXES


def _comma_reorder(name: str) -> str | None:
    """Turn an official ``Last, First`` line into ``First Last``.

    ``Payton II, Gary`` and ``Cenac Jr., Christopher`` keep the suffix after
    the last name. ``Udeh, Jr., Ernest`` is that same shape with the suffix
    between the commas. A name with no comma is left untouched.
    """
    parts = [part for part in (_clean(piece) for piece in name.split(",")) if part]
    if len(parts) < 2:
        return None
    if len(parts) >= 3 and all(_is_suffix_word(part) for part in parts[1:-1]):
        return _clean(f"{parts[-1]} {parts[0]} {' '.join(parts[1:-1])}")
    last_words = parts[0].split()
    suffix: list[str] = []
    while last_words and _is_suffix_word(last_words[-1]):
        suffix.insert(0, last_words.pop())
    first = " ".join(parts[1:])
    last = " ".join(last_words)
    return _clean(f"{first} {last} {' '.join(suffix)}")


def _query_forms(name: str) -> _NameForms:
    """Forms for a PDF name, including the ``First Last`` rewrite of a comma name."""
    reordered = _comma_reorder(name)
    if reordered is None:
        return _forms(name)
    return _union_forms((_forms(name), _forms(reordered)))


def _player_forms(player: PlayerRecord) -> _NameForms:
    return _union_forms(
        (_forms(player.full_name), _forms(f"{player.first_name} {player.last_name}"))
    )


def _overlaps(left: _NameForms, right: _NameForms, *, stripped: bool) -> bool:
    if stripped:
        return bool(
            left.stripped_spaced & right.stripped_spaced
            or left.stripped_compact & right.stripped_compact
        )
    return bool(left.kept_spaced & right.kept_spaced or left.kept_compact & right.kept_compact)


def _light(text: str) -> str:
    """Casefold and collapse spaces. Accents and punctuation stay."""
    return " ".join(text.casefold().split())


def _is_exact(pdf_name: str, player: PlayerRecord) -> bool:
    light = _light(pdf_name)
    combined = _light(f"{player.first_name} {player.last_name}")
    return light == _light(player.full_name) or light == combined


def _unique_players(players: Sequence[PlayerRecord]) -> list[PlayerRecord]:
    seen: set[int] = set()
    chosen: list[PlayerRecord] = []
    for player in players:
        if player.player_id in seen:
            continue
        seen.add(player.player_id)
        chosen.append(player)
    return chosen


def match_player(
    player_name: str,
    team_id: int | None,
    players: Sequence[PlayerRecord],
) -> PlayerMatch:
    """Map a PDF name to one BDL ``player_id``.

    A kept-suffix hit wins over a stripped one, so ``Gary Trent`` does not
    steal ``Gary Trent Jr.`` when both exist, and ``Payton II, Gary`` does not
    steal ``Gary Payton``. ``Last, First`` is compared as ``First Last``.
    One remaining candidate matches even if that player's ``team_id`` differs.
    Several candidates are reduced to the one on ``team_id``. Zero or several
    after that are ``unmatched``.
    """
    query = _query_forms(player_name)
    indexed = [(player, _player_forms(player)) for player in players]
    kept = [player for player, forms in indexed if _overlaps(query, forms, stripped=False)]
    chosen = kept or [player for player, forms in indexed if _overlaps(query, forms, stripped=True)]
    chosen = _unique_players(chosen)
    if not chosen:
        return PlayerMatch(None, "unmatched")
    if len(chosen) == 1:
        method = "exact" if _is_exact(player_name, chosen[0]) else "normalized"
        return PlayerMatch(chosen[0].player_id, method)
    on_team = [player for player in chosen if team_id is not None and player.team_id == team_id]
    if len(on_team) == 1:
        return PlayerMatch(on_team[0].player_id, "team")
    return PlayerMatch(None, "unmatched")


def _team_key(text: str) -> str:
    return " ".join(_fold(text).replace(".", "").split())


def _team_index(
    teams: Sequence[TeamRecord],
    attr: str,
) -> dict[str, TeamRecord]:
    """Index teams by one field. A duplicated key is omitted."""
    index: dict[str, TeamRecord] = {}
    duplicated: set[str] = set()
    for team in teams:
        key = _team_key(getattr(team, attr))
        if not key or key in duplicated:
            continue
        if key in index:
            duplicated.add(key)
            del index[key]
            continue
        index[key] = team
    return index


def resolve_team(team_text: str, teams: Sequence[TeamRecord]) -> TeamRecord | None:
    """Resolve a PDF team to ``teams``.

    Full name wins, then abbreviation, then a short alias such as
    ``LA Clippers`` for the ``LAC`` row.
    """
    key = _team_key(team_text)
    if not key:
        return None
    by_name = _team_index(teams, "full_name")
    if key in by_name:
        return by_name[key]
    by_abbr = _team_index(teams, "abbreviation")
    if key in by_abbr:
        return by_abbr[key]
    for abbreviation in _TEAM_ALIASES.get(key, ()):
        found = by_abbr.get(_team_key(abbreviation))
        if found is not None:
            return found
    return None


def _walk_glyphs(obj: object) -> list[_Glyph]:
    glyphs: list[_Glyph] = []
    stack: list[object] = [obj]
    while stack:
        current = stack.pop()
        if isinstance(current, LTChar):
            text = current.get_text()
            if text:
                glyphs.append(_Glyph(text, current.x0, current.x1, current.y0))
            continue
        if isinstance(current, str | bytes) or not isinstance(current, LTComponent):
            continue
        try:
            children = list(current)
        except TypeError:
            continue
        stack.extend(reversed(children))
    return glyphs


def _line_groups(glyphs: Sequence[_Glyph]) -> list[tuple[float, list[_Glyph]]]:
    ordered = sorted(glyphs, key=lambda glyph: (-round(glyph.y0, 1), glyph.x0))
    lines: list[tuple[float, list[_Glyph]]] = []
    current: list[_Glyph] = []
    anchor: float | None = None
    for glyph in ordered:
        if anchor is None or abs(glyph.y0 - anchor) <= 2.5:
            current.append(glyph)
            if anchor is None:
                anchor = glyph.y0
        else:
            if anchor is not None:
                lines.append((anchor, current))
            current = [glyph]
            anchor = glyph.y0
    if current and anchor is not None:
        lines.append((anchor, current))
    return lines


def _tokens(glyphs: Sequence[_Glyph]) -> list[tuple[float, str]]:
    """Split a baseline into words.

    Letters in one ``drawString`` touch. A space glyph, or a gap wider than
    a letter, starts a new word. Column gaps are wider still and start a
    new word the same way.
    """
    ordered = sorted(glyphs, key=lambda glyph: glyph.x0)
    chunks: list[list[_Glyph]] = []
    for glyph in ordered:
        if not chunks or glyph.x0 - chunks[-1][-1].x1 > _WORD_GAP:
            chunks.append([glyph])
        else:
            chunks[-1].append(glyph)
    tokens: list[tuple[float, str]] = []
    for chunk in chunks:
        chars: list[str] = []
        word_x: float | None = None
        for glyph in chunk:
            if glyph.text.isspace():
                if chars and word_x is not None:
                    tokens.append((word_x, "".join(chars)))
                chars = []
                word_x = None
                continue
            if word_x is None:
                word_x = glyph.x0
            chars.append(glyph.text)
        if chars and word_x is not None:
            tokens.append((word_x, "".join(chars)))
    return tokens


def _header_anchors(tokens: Sequence[tuple[float, str]]) -> dict[str, float] | None:
    anchors: dict[str, float] = {}
    words = [(x, text.casefold()) for x, text in tokens]
    index = 0
    while index < len(words):
        matched = False
        for name, phrase in _HEADER_PHRASES:
            width = len(phrase)
            window = tuple(text for _x, text in words[index : index + width])
            if window == phrase and name not in anchors:
                anchors[name] = words[index][0]
                index += width
                matched = True
                break
        if not matched:
            index += 1
    if _REQUIRED_HEADERS <= anchors.keys():
        return anchors
    return None


def _cells(tokens: Sequence[tuple[float, str]], anchors: dict[str, float]) -> dict[str, str]:
    ordered = sorted(anchors.items(), key=lambda item: item[1])
    buckets: dict[str, list[str]] = {name: [] for name in anchors}
    for x, text in tokens:
        chosen = ordered[0][0]
        for name, anchor in ordered:
            if x + 4 >= anchor:
                chosen = name
            else:
                break
        buckets[chosen].append(text)
    return {name: _clean(" ".join(parts)) for name, parts in buckets.items()}


def _accept(row: ParsedInjuryRow) -> bool:
    name = _clean(row.player_name).casefold()
    return bool(name) and name != "not yet submitted"


def _new_row(cells: dict[str, str]) -> ParsedInjuryRow:
    game = cells["matchup"]
    if not game:
        game = _clean(" ".join(part for part in (cells["game_date"], cells["game_time"]) if part))
    return ParsedInjuryRow(
        game=game,
        game_date=cells["game_date"],
        game_time=cells["game_time"],
        team=cells["team"],
        player_name=cells["player_name"],
        status=cells["status"],
        reason=cells["reason"],
    )


@dataclass
class _TextLine:
    y: float
    tokens: list[tuple[float, str]]


@dataclass
class _OpenRow:
    """One player baseline, plus reason fragments that belong on that name."""

    y: float
    row: ParsedInjuryRow
    baseline_reason: str
    pieces: list[tuple[float, str]]


# A wrapped reason sits about 7pt from the centered name. Synthetic rows are
# 16pt apart, so a continuation one line under a name stays outside this band.
_REASON_BAND = 10.5
_CARRY = ("game_date", "game_time", "matchup", "team")


def _pages(pdf: bytes) -> list[list[_TextLine]]:
    try:
        extracted = list(extract_pages(BytesIO(pdf), laparams=LAParams()))
    except Exception as exc:
        raise InjuryParseError("injury report PDF could not be read") from exc
    pages: list[list[_TextLine]] = []
    for page in extracted:
        lines: list[_TextLine] = []
        for y, group in _line_groups(_walk_glyphs(page)):
            tokens = _tokens(group)
            if tokens:
                lines.append(_TextLine(y, tokens))
        pages.append(lines)
    return pages


def _not_yet(text: str) -> bool:
    return _clean(text).casefold() == "not yet submitted"


def _placeholder(cells: dict[str, str]) -> bool:
    """True for a ``NOT YET SUBMITTED`` line that names no player."""
    if _not_yet(cells["player_name"]):
        return True
    if _clean(cells["player_name"]):
        return False
    return _not_yet(cells["status"]) or _not_yet(cells["reason"])


def _continuation(cells: dict[str, str]) -> bool:
    """True when the line is only more reason text for a nearby player."""
    if not _clean(cells["reason"]):
        return False
    return not any(
        _clean(cells[name])
        for name in ("game_date", "game_time", "matchup", "team", "player_name", "status")
    )


def _remember(carry: dict[str, str], cells: dict[str, str]) -> None:
    for name in _CARRY:
        cleaned = _clean(cells[name])
        if cleaned:
            carry[name] = cleaned


def _filled(carry: dict[str, str], cells: dict[str, str]) -> dict[str, str]:
    merged = {name: _clean(value) for name, value in cells.items()}
    for name in _CARRY:
        if not merged[name]:
            merged[name] = carry[name]
    return merged


def _nearest(y: float, rows: Sequence[_OpenRow]) -> _OpenRow | None:
    """Choose the player row that owns a reason-only line.

    Inside the tight band, a name whose own baseline has no reason wins, so
    the upper half of a wrap centered on that name does not stick to the
    player above. Outside the band, the line stays with the nearest player
    above it. That keeps a reason printed under the name with the name.
    """
    if not rows:
        return None
    band = [row for row in rows if abs(row.y - y) <= _REASON_BAND]
    bare = [row for row in band if not _clean(row.baseline_reason)]
    pool = bare or band
    if pool:
        return min(pool, key=lambda row: (abs(row.y - y), -row.y))
    above = [row for row in rows if row.y > y]
    if above:
        return min(above, key=lambda row: row.y)
    return max(rows, key=lambda row: row.y)


def _finish(open_row: _OpenRow) -> ParsedInjuryRow:
    ordered = sorted(open_row.pieces, key=lambda piece: -piece[0])
    reason = _clean(" ".join(text for _y, text in ordered if _clean(text)))
    base = open_row.row
    return ParsedInjuryRow(
        game=base.game,
        game_date=base.game_date,
        game_time=base.game_time,
        team=base.team,
        player_name=base.player_name,
        status=base.status,
        reason=reason,
    )


def parse_injury_pdf(pdf: bytes) -> tuple[ParsedInjuryRow, ...]:
    """Read player rows from one injury-report PDF.

    Column x positions come from the first header. Later pages that omit the
    header keep those positions. A blank game date, time, matchup, or team
    repeats the last value, including across a page break. A new player, team,
    or game starts a new row. ``NOT YET SUBMITTED`` with no player name is
    dropped and does not extend the previous reason. A reason-only line joins
    the player it sits nearest. A PDF that has the header and no players
    returns an empty tuple. Bytes that are not a PDF, or a PDF with no header,
    raise ``InjuryParseError``.
    """
    if not pdf.startswith(b"%PDF-"):
        raise InjuryParseError("injury report body is not a PDF")
    anchors: dict[str, float] | None = None
    saw_header = False
    carry = dict.fromkeys(_CARRY, "")
    rows: list[ParsedInjuryRow] = []
    for page in _pages(pdf):
        opens: list[_OpenRow] = []
        fragments: list[tuple[float, str]] = []
        for line in page:
            folded = _clean(" ".join(text for _x, text in line.tokens)).casefold()
            if folded.startswith("injury report") or _PAGE.fullmatch(folded):
                continue
            found = _header_anchors(line.tokens)
            if found is not None:
                anchors = found
                saw_header = True
                continue
            if anchors is None:
                continue
            cells = _cells(line.tokens, anchors)
            if _placeholder(cells):
                _remember(carry, cells)
                continue
            if _continuation(cells):
                fragments.append((line.y, cells["reason"]))
                continue
            _remember(carry, cells)
            if not _clean(cells["player_name"]):
                continue
            merged = _filled(carry, cells)
            reason = merged["reason"]
            opens.append(
                _OpenRow(
                    y=line.y,
                    row=_new_row(merged),
                    baseline_reason=reason,
                    pieces=[(line.y, reason)] if _clean(reason) else [],
                )
            )
        for y, reason in fragments:
            target = _nearest(y, opens)
            if target is not None:
                target.pieces.append((y, reason))
        for open_row in opens:
            finished = _finish(open_row)
            if _accept(finished):
                rows.append(finished)
    if not saw_header:
        raise InjuryParseError("injury report PDF has no table header")
    return tuple(rows)


def select_injury_report_as_of(conn: Any, target: datetime) -> SelectedInjuryReport | None:
    """Return the latest report that was public at ``target``.

    That is the greatest ``published_at_et`` at or before ``latest_public(target)``.

    ``target`` may be Eastern or UTC. Both are turned into one UTC instant
    before the comparison, so noon in January (UTC-5) and noon in July
    (UTC-4) do not share an offset. The spring-forward gap is the instant
    ``zoneinfo`` assigns to that wall time. The two fall-back 1:30 AM values
    differ by ``fold`` and select different rows. Equal instants use the
    higher ``report_id``, including when that row's ``parse_status`` is
    ``failed``.
    """
    row = conn.execute(
        """
        SELECT report_id, url, published_at_et, sha256, s3_key, parse_status
        FROM injury_reports
        WHERE published_at_et <= %(target)s
        ORDER BY published_at_et DESC, report_id DESC
        LIMIT 1
        """,
        {"target": latest_public(target)},
    ).fetchone()
    if row is None:
        return None
    return SelectedInjuryReport(
        report_id=int(row["report_id"]),
        url=row["url"],
        published_at=row["published_at_et"],
        sha256=row["sha256"],
        s3_key=row["s3_key"],
        parse_status=row["parse_status"],
    )


def injury_unmatched_metrics(conn: Any, *, report_id: int | None = None) -> UnmatchedMetrics:
    """Count stored rows with a null ``player_id``.

    Pass ``report_id`` to limit the rate to one report. Names stay in
    ``injury_report_rows``. ``COLLATE "C"`` keeps name order on code points,
    so ``en_US.utf8`` and ``C`` databases return the same sequence.
    """
    counts = conn.execute(
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE player_id IS NULL) AS unmatched
        FROM injury_report_rows
        WHERE %(report_id)s IS NULL OR report_id = %(report_id)s
        """,
        {"report_id": report_id},
    ).fetchone()
    name_rows = conn.execute(
        """
        SELECT report_id, team_id, player_raw
        FROM injury_report_rows
        WHERE player_id IS NULL
          AND (%(report_id)s IS NULL OR report_id = %(report_id)s)
        ORDER BY report_id, team_id, player_raw COLLATE "C"
        """,
        {"report_id": report_id},
    ).fetchall()
    names = tuple(
        UnmatchedName(int(item["report_id"]), int(item["team_id"]), item["player_raw"])
        for item in name_rows
    )
    return UnmatchedMetrics(
        total=int(counts["total"]),
        unmatched=int(counts["unmatched"]),
        names=names,
        report_id=report_id,
    )


def _load_report(conn: Any, report_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT report_id, sha256, s3_key
        FROM injury_reports
        WHERE report_id = %(report_id)s
        """,
        {"report_id": report_id},
    ).fetchone()
    if row is None:
        raise InjuryParseError("injury report was not found")
    return row


def _set_parse_status(conn: Any, report_id: int, status: str) -> None:
    conn.execute(
        """
        UPDATE injury_reports
        SET parse_status = %(status)s
        WHERE report_id = %(report_id)s
        """,
        {"status": status, "report_id": report_id},
    )


def _failed(report_id: int, unresolved: tuple[str, ...] = ()) -> ParseOutcome:
    return ParseOutcome(report_id, "failed", 0, 0, unresolved)


def _read_local(path: Path) -> bytes:
    if path_inside_repository(path):
        raise ValueError("injury report path is inside the git repository")
    if not path.is_file():
        raise InjuryParseError("injury report file was not found")
    return path.read_bytes()


def _read_s3(s3_client: Any, bucket: str | None, key: str) -> bytes:
    if s3_client is None or not bucket:
        raise ValueError("s3 bucket is required")
    response = s3_client.get_object(Bucket=bucket, Key=key)
    body = response["Body"]
    data = body.read() if hasattr(body, "read") else body
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise InjuryParseError("injury report body is not a PDF")
    return data


def _blank(text: str) -> str | None:
    cleaned = _clean(text)
    return cleaned or None


def _write_rows(conn: Any, report_id: int, rows: Sequence[dict[str, Any]]) -> None:
    """Replace every player row for this report. A second call with the same PDF matches."""
    conn.execute(
        "DELETE FROM injury_report_rows WHERE report_id = %(report_id)s",
        {"report_id": report_id},
    )
    for row in rows:
        conn.execute(
            """
            INSERT INTO injury_report_rows (
                report_id, team_id, player_raw, player_id, status, reason, match_method
            ) VALUES (
                %(report_id)s, %(team_id)s, %(player_raw)s, %(player_id)s,
                %(status)s, %(reason)s, %(match_method)s
            )
            """,
            row,
        )


def _load_players(conn: Any) -> list[PlayerRecord]:
    rows = conn.execute(
        """
        SELECT player_id, first_name, last_name, full_name, team_id
        FROM players
        ORDER BY player_id
        """
    ).fetchall()
    return [
        PlayerRecord(
            int(row["player_id"]),
            row["first_name"],
            row["last_name"],
            row["full_name"],
            None if row["team_id"] is None else int(row["team_id"]),
        )
        for row in rows
    ]


def _load_teams(conn: Any) -> list[TeamRecord]:
    rows = conn.execute(
        """
        SELECT team_id, abbreviation, full_name
        FROM teams
        ORDER BY team_id
        """
    ).fetchall()
    return [TeamRecord(int(row["team_id"]), row["abbreviation"], row["full_name"]) for row in rows]


def parse_archived_injury_report(
    conn: Any,
    report_id: int,
    *,
    s3_client: Any | None = None,
    bucket: str | None = None,
    local_path: Path | None = None,
) -> ParseOutcome:
    """Load one archived PDF, match players, and upsert ``injury_report_rows``.

    ``local_path`` wins when it is set and must sit outside the git checkout.
    Otherwise the bytes come from ``s3_client.get_object`` using the key
    already stored on the report. The SHA-256 must equal ``injury_reports.sha256``.
    The caller commits. A content failure sets ``parse_status`` to ``failed``
    and does not delete rows that a previous successful parse stored.
    """
    if local_path is not None and path_inside_repository(Path(local_path)):
        raise ValueError("injury report path is inside the git repository")
    report = _load_report(conn, report_id)
    if local_path is not None:
        pdf = _read_local(Path(local_path))
    else:
        pdf = _read_s3(s3_client, bucket, report["s3_key"])
    digest = hashlib.sha256(pdf).hexdigest()
    if digest != str(report["sha256"]).strip().casefold():
        _set_parse_status(conn, report_id, "failed")
        return _failed(report_id)
    try:
        parsed = parse_injury_pdf(pdf)
    except InjuryParseError:
        _set_parse_status(conn, report_id, "failed")
        return _failed(report_id)

    players = _load_players(conn)
    teams = _load_teams(conn)
    pending: list[dict[str, Any]] = []
    unresolved: list[str] = []
    for item in parsed:
        team = resolve_team(item.team, teams)
        if team is None:
            unresolved.append(item.player_name)
            continue
        matched = match_player(item.player_name, team.team_id, players)
        pending.append(
            {
                "report_id": report_id,
                "team_id": team.team_id,
                "player_raw": item.player_name,
                "player_id": matched.player_id,
                "status": _blank(item.status),
                "reason": _blank(item.reason),
                "match_method": matched.match_method,
            }
        )
    if parsed and not pending:
        _set_parse_status(conn, report_id, "failed")
        return _failed(report_id, tuple(unresolved))

    deduped: dict[tuple[int, str], dict[str, Any]] = {}
    for row in pending:
        deduped[(int(row["team_id"]), str(row["player_raw"]))] = row
    written = list(deduped.values())
    _write_rows(conn, report_id, written)
    status = "empty_valid" if not written else "ok"
    _set_parse_status(conn, report_id, status)
    unmatched = sum(1 for row in written if row["player_id"] is None)
    return ParseOutcome(report_id, status, len(written), unmatched, tuple(unresolved))
