"""Parse archived injury PDFs, match BDL players, and select a report as of T."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from ingest.cli import main
from ingest.injury_parse import (
    InjuryParseError,
    PlayerRecord,
    TeamRecord,
    injury_unmatched_metrics,
    match_player,
    parse_archived_injury_report,
    parse_injury_pdf,
    resolve_team,
    select_injury_report_as_of,
)
from injury_pdf import PdfRow, build_injury_pdf

ET = ZoneInfo("America/New_York")
REPO_ROOT = Path(__file__).resolve().parents[3]
MICRO = timedelta(microseconds=1)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _player(
    player_id: int,
    first: str,
    last: str,
    full: str,
    team_id: int | None,
) -> PlayerRecord:
    return PlayerRecord(player_id, first, last, full, team_id)


def _insert_report(
    conn: object,
    *,
    url: str,
    published: datetime,
    sha: str,
    key: str,
    status: str = "ok",
) -> int:
    row = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(published)s, %(sha)s, %(key)s, %(status)s)
        RETURNING report_id
        """,
        {
            "url": url,
            "published": published,
            "sha": sha,
            "key": key,
            "status": status,
        },
    ).fetchone()
    return int(row["report_id"])


def _seed_teams(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name) VALUES
            (1, 'NSQ', 'North Squad'),
            (2, 'SSQ', 'South Squad'),
            (3, 'ESQ', 'East Squad'),
            (4, 'LAC', 'Los Angeles Clippers')
        """
    )


def _seed_player(
    conn: object,
    player_id: int,
    first: str,
    last: str,
    full: str,
    team_id: int,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%(player_id)s, %(first)s, %(last)s, %(full)s, %(team_id)s)
        """,
        {
            "player_id": player_id,
            "first": first,
            "last": last,
            "full": full,
            "team_id": team_id,
        },
    )


def _stored_rows(conn: object, report_id: int) -> list[dict[str, object]]:
    """Return one report's rows in code-point order.

    Postgres ``en_US.utf8`` ignores punctuation, so ``Pat Unknown`` sorts
    before ``P.J. Washington``. ``C`` does the opposite. Sorting here keeps
    the comparison the same on both.
    """
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT team_id, player_raw, player_id, status, reason, match_method
        FROM injury_report_rows
        WHERE report_id = %(report_id)s
        """,
        {"report_id": report_id},
    ).fetchall()
    return sorted(rows, key=lambda row: (str(row["player_raw"]), int(row["team_id"])))


def _roster() -> list[PlayerRecord]:
    return [
        _player(11, "Nikola", "Jokić", "Nikola Jokić", 1),
        _player(12, "Luka", "Dončić", "Luka Dončić", 2),
        _player(13, "Dennis", "Schröder", "Dennis Schröder", 1),
        _player(14, "PJ", "Washington", "PJ Washington", 1),
        _player(15, "Karl", "Anthony Towns", "Karl Anthony Towns", 2),
        _player(16, "DeAaron", "Fox", "DeAaron Fox", 3),
        _player(17, "Robert", "Williams", "Robert Williams", 2),
        _player(20, "Gary", "Trent Jr.", "Gary Trent Jr.", 1),
    ]


def test_names_fold_accents_suffixes_punctuation_and_spacing() -> None:
    """Diacritics, Jr/Sr/II/III/IV, hyphens, apostrophes, and spaces still match."""
    players = _roster()
    players.extend(
        [
            _player(31, "Lane", "Brooks II", "Lane Brooks II", 1),
            _player(32, "Noah", "IV", "Noah IV", 1),
            _player(33, "Ace", "Sr.", "Ace Sr.", 1),
            _player(34, "Robert", "Williams III", "Robert Williams III", 2),
        ]
    )
    cases = [
        ("Nikola Jokić", 1, 11, "exact"),
        ("nikola jokic", 1, 11, "normalized"),
        ("Luka   Doncic", 2, 12, "normalized"),
        ("Luka Dončić", 2, 12, "exact"),
        ("Dennis Schroder Jr.", 1, 13, "normalized"),
        ("Dennis Schröder", 1, 13, "exact"),
        ("P.J. Washington", 1, 14, "normalized"),
        ("PJ Washington", 1, 14, "exact"),
        ("Karl-Anthony Towns", 2, 15, "normalized"),
        ("De'Aaron Fox", 3, 16, "normalized"),
        ("Robert Williams", 2, 17, "exact"),
        ("Gary Trent Jr.", 1, 20, "exact"),
        ("Gary Trent", 1, 20, "normalized"),
        ("Lane Brooks II", 1, 31, "exact"),
        ("Lane Brooks", 1, 31, "normalized"),
        ("Noah IV", 1, 32, "exact"),
        ("Ace Sr.", 1, 33, "exact"),
        ("Ace Sr", 1, 33, "normalized"),
        ("Ace", 1, 33, "normalized"),
        ("Robert Williams III", 2, 34, "exact"),
        ("Pat Unknown", 1, None, "unmatched"),
    ]
    for name, team_id, player_id, method in cases:
        found = match_player(name, team_id, players)
        assert found.player_id == player_id
        assert found.match_method == method
    only_root = [_player(17, "Robert", "Williams", "Robert Williams", 2)]
    roman = match_player("Robert Williams III", 2, only_root)
    fourth = match_player("Robert Williams IV", 2, only_root)
    assert (roman.player_id, roman.match_method) == (17, "normalized")
    assert (fourth.player_id, fourth.match_method) == (17, "normalized")


def test_shared_names_use_the_team_and_ties_stay_unmatched() -> None:
    """Two Alex Rivers split by team. Two Sam Twins on one team stay unmatched."""
    players = [
        _player(18, "Alex", "River", "Alex River", 1),
        _player(19, "Alex", "River", "Alex River", 2),
        _player(22, "Sam", "Twin", "Sam Twin", 1),
        _player(23, "Sam", "Twin", "Sam Twin", 1),
    ]
    north = match_player("Alex River", 1, list(reversed(players)))
    south = match_player("Alex River", 2, players)
    neither = match_player("Alex River", 3, players)
    twins = match_player("Sam Twin", 1, players)
    assert (north.player_id, north.match_method) == (18, "team")
    assert (south.player_id, south.match_method) == (19, "team")
    assert (neither.player_id, neither.match_method) == (None, "unmatched")
    assert (twins.player_id, twins.match_method) == (None, "unmatched")


def test_a_unique_name_matches_when_the_roster_team_differs() -> None:
    """One Solo Trade still matches after a trade moves the PDF team."""
    players = [_player(24, "Solo", "Trade", "Solo Trade", 2)]
    found = match_player("Solo Trade", 1, players)
    assert found.player_id == 24
    assert found.match_method == "exact"


def test_team_text_uses_full_name_abbreviation_and_clippers_alias() -> None:
    """PDF team strings resolve through full_name, abbreviation, then LA Clippers."""
    teams = [
        TeamRecord(1, "NSQ", "North Squad"),
        TeamRecord(4, "LAC", "Los Angeles Clippers"),
    ]
    assert resolve_team("North Squad", teams) == teams[0]
    assert resolve_team("  nsq ", teams) == teams[0]
    assert resolve_team("LA Clippers", teams) == teams[1]
    assert resolve_team("L.A. Clippers", teams) == teams[1]
    assert resolve_team("Nowhere FC", teams) is None


def test_pdf_extracts_game_team_player_status_reason_and_wrapped_text() -> None:
    """Positioned columns, accents, a wrapped reason, and a second page are rows."""
    pages = [
        [
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Nikola Jokić",
                "Out",
                "Injury/Illness - Right Ankle;",
            ),
            PdfRow(reason="sprain"),
            PdfRow(
                "01/15/2026",
                "08:00 (ET)",
                "ESQ@SSQ",
                "LA Clippers",
                "NOT YET SUBMITTED",
                "",
                "",
            ),
            PdfRow(
                "01/15/2026",
                "09:00 (ET)",
                "NSQ@ESQ",
                "South Squad",
                "Dennis Schröder Jr.",
                "Out",
                "Back",
            ),
        ],
        [
            PdfRow(
                "01/16/2026",
                "07:00 (ET)",
                "SSQ@NSQ",
                "East Squad",
                "De'Aaron Fox",
                "Questionable",
                "Ankle",
            ),
        ],
    ]
    rows = parse_injury_pdf(build_injury_pdf(pages))
    assert [(row.game, row.team, row.player_name, row.status, row.reason) for row in rows] == [
        (
            "NSQ@SSQ",
            "North Squad",
            "Nikola Jokić",
            "Out",
            "Injury/Illness - Right Ankle; sprain",
        ),
        ("NSQ@ESQ", "South Squad", "Dennis Schröder Jr.", "Out", "Back"),
        ("SSQ@NSQ", "East Squad", "De'Aaron Fox", "Questionable", "Ankle"),
    ]
    assert rows[0].game_date == "01/15/2026"
    assert rows[0].game_time == "07:30 (ET)"
    assert rows[2].game_date == "01/16/2026"


def test_header_only_pdf_has_no_player_rows() -> None:
    """A real table with no players is an empty report, not a parse error."""
    assert parse_injury_pdf(build_injury_pdf(rows=[])) == ()


def test_non_pdf_and_headerless_pdf_raise() -> None:
    """Bytes that are not a PDF, and a PDF with no header, are errors."""
    with pytest.raises(InjuryParseError, match="not a PDF"):
        parse_injury_pdf(b"hello")
    with pytest.raises(InjuryParseError, match="not a PDF"):
        parse_injury_pdf(b"")
    headerless = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", "Ankle"
            )
        ],
        header=False,
    )
    with pytest.raises(InjuryParseError, match="header"):
        parse_injury_pdf(headerless)


def _rich_pages() -> list[list[PdfRow]]:
    return [
        [
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Nikola Jokić",
                "Out",
                "Injury/Illness - Right Ankle;",
            ),
            PdfRow(reason="sprain"),
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "South Squad",
                "Luka  Doncic",
                "Questionable",
                "Knee",
            ),
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Dennis Schroder Jr.",
                "Out",
                "Back",
            ),
            PdfRow(
                "01/15/2026",
                "08:00 (ET)",
                "ESQ@SSQ",
                "North Squad",
                "P.J. Washington",
                "Doubtful",
                "Rest",
            ),
            PdfRow(
                "01/15/2026",
                "08:00 (ET)",
                "ESQ@SSQ",
                "South Squad",
                "Karl-Anthony Towns",
                "Available",
                "Illness",
            ),
            PdfRow("01/15/2026", "08:00 (ET)", "ESQ@SSQ", "North Squad", "NOT YET SUBMITTED"),
        ],
        [
            PdfRow(
                "01/16/2026", "07:00 (ET)", "SSQ@NSQ", "East Squad", "De'Aaron Fox", "Out", "Ankle"
            ),
            PdfRow(
                "01/16/2026",
                "07:00 (ET)",
                "SSQ@NSQ",
                "South Squad",
                "Robert Williams III",
                "Out",
                "Knee",
            ),
            PdfRow(
                "01/16/2026", "09:00 (ET)", "NSQ@ESQ", "North Squad", "Alex River", "Out", "Rest"
            ),
            PdfRow(
                "01/16/2026",
                "09:00 (ET)",
                "NSQ@ESQ",
                "South Squad",
                "Alex River",
                "Questionable",
                "Rest",
            ),
            PdfRow("01/16/2026", "09:00 (ET)", "NSQ@ESQ", "NSQ", "Gary Trent Jr.", "Out", "Ankle"),
            PdfRow(
                "01/16/2026",
                "09:00 (ET)",
                "NSQ@ESQ",
                "North Squad",
                "Pat Unknown",
                "Out",
                "Illness",
            ),
            PdfRow(
                "01/16/2026", "10:00 (ET)", "LAC@NSQ", "LA Clippers", "Chris Alias", "Out", "Rest"
            ),
            PdfRow("01/16/2026", "10:00 (ET)", "LAC@NSQ", "North Squad", "Sam Twin", "Out", "Rest"),
            PdfRow(
                "01/16/2026",
                "10:00 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Solo Trade",
                "Doubtful",
                "Ankle",
            ),
            PdfRow(
                "01/16/2026", "10:00 (ET)", "NSQ@SSQ", "Nowhere FC", "Pat Missing", "Out", "Rest"
            ),
        ],
    ]


def _seed_roster(conn: object) -> None:
    _seed_teams(conn)
    roster = [
        (11, "Nikola", "Jokić", "Nikola Jokić", 1),
        (12, "Luka", "Dončić", "Luka Dončić", 2),
        (13, "Dennis", "Schröder", "Dennis Schröder", 1),
        (14, "PJ", "Washington", "PJ Washington", 1),
        (15, "Karl", "Anthony Towns", "Karl Anthony Towns", 2),
        (16, "DeAaron", "Fox", "DeAaron Fox", 3),
        (17, "Robert", "Williams", "Robert Williams", 2),
        (18, "Alex", "River", "Alex River", 1),
        (19, "Alex", "River", "Alex River", 2),
        (20, "Gary", "Trent Jr.", "Gary Trent Jr.", 1),
        (21, "Chris", "Alias", "Chris Alias", 4),
        (22, "Sam", "Twin", "Sam Twin", 1),
        (23, "Sam", "Twin", "Sam Twin", 1),
        (24, "Solo", "Trade", "Solo Trade", 2),
    ]
    for player_id, first, last, full, team_id in roster:
        _seed_player(conn, player_id, first, last, full, team_id)


_EXPECTED_ROWS = [
    {
        "team_id": 1,
        "player_raw": "Alex River",
        "player_id": 18,
        "status": "Out",
        "reason": "Rest",
        "match_method": "team",
    },
    {
        "team_id": 2,
        "player_raw": "Alex River",
        "player_id": 19,
        "status": "Questionable",
        "reason": "Rest",
        "match_method": "team",
    },
    {
        "team_id": 4,
        "player_raw": "Chris Alias",
        "player_id": 21,
        "status": "Out",
        "reason": "Rest",
        "match_method": "exact",
    },
    {
        "team_id": 3,
        "player_raw": "De'Aaron Fox",
        "player_id": 16,
        "status": "Out",
        "reason": "Ankle",
        "match_method": "normalized",
    },
    {
        "team_id": 1,
        "player_raw": "Dennis Schroder Jr.",
        "player_id": 13,
        "status": "Out",
        "reason": "Back",
        "match_method": "normalized",
    },
    {
        "team_id": 1,
        "player_raw": "Gary Trent Jr.",
        "player_id": 20,
        "status": "Out",
        "reason": "Ankle",
        "match_method": "exact",
    },
    {
        "team_id": 2,
        "player_raw": "Karl-Anthony Towns",
        "player_id": 15,
        "status": "Available",
        "reason": "Illness",
        "match_method": "normalized",
    },
    {
        "team_id": 2,
        "player_raw": "Luka Doncic",
        "player_id": 12,
        "status": "Questionable",
        "reason": "Knee",
        "match_method": "normalized",
    },
    {
        "team_id": 1,
        "player_raw": "Nikola Jokić",
        "player_id": 11,
        "status": "Out",
        "reason": "Injury/Illness - Right Ankle; sprain",
        "match_method": "exact",
    },
    {
        "team_id": 1,
        "player_raw": "P.J. Washington",
        "player_id": 14,
        "status": "Doubtful",
        "reason": "Rest",
        "match_method": "normalized",
    },
    {
        "team_id": 1,
        "player_raw": "Pat Unknown",
        "player_id": None,
        "status": "Out",
        "reason": "Illness",
        "match_method": "unmatched",
    },
    {
        "team_id": 2,
        "player_raw": "Robert Williams III",
        "player_id": 17,
        "status": "Out",
        "reason": "Knee",
        "match_method": "normalized",
    },
    {
        "team_id": 1,
        "player_raw": "Sam Twin",
        "player_id": None,
        "status": "Out",
        "reason": "Rest",
        "match_method": "unmatched",
    },
    {
        "team_id": 1,
        "player_raw": "Solo Trade",
        "player_id": 24,
        "status": "Doubtful",
        "reason": "Ankle",
        "match_method": "exact",
    },
]


def test_local_pdf_matches_players_and_a_rerun_does_not_duplicate(conn, tmp_path) -> None:
    """The same file writes the same rows twice. The PDF title does not move published_at."""
    _seed_roster(conn)
    pdf = build_injury_pdf(_rich_pages(), title="Injury Report: 12/01/1999 01:00 AM")
    published = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-rich.pdf",
        published=published,
        sha=_sha(pdf),
        key="nba/injury-reports/2026/01/15/Injury-Report_2026-01-15_12_00PM.pdf",
    )
    path = tmp_path / "rich.pdf"
    path.write_bytes(pdf)
    first = parse_archived_injury_report(conn, report_id, local_path=path)
    second = parse_archived_injury_report(conn, report_id, local_path=path)
    assert first.parse_status == "ok"
    assert second.parse_status == "ok"
    assert first.stored == 14
    assert first.unmatched == 2
    assert first.unresolved == ("Pat Missing",)
    assert _stored_rows(conn, report_id) == _EXPECTED_ROWS
    assert conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()["n"] == 1  # type: ignore[attr-defined]
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT published_at_et, sha256, parse_status FROM injury_reports WHERE report_id = %(id)s",
        {"id": report_id},
    ).fetchone()
    assert stored["published_at_et"].astimezone(UTC) == published
    assert stored["sha256"] == _sha(pdf)
    assert stored["parse_status"] == "ok"
    metrics = injury_unmatched_metrics(conn, report_id=report_id)
    assert metrics.total == 14
    assert metrics.unmatched == 2
    assert metrics.rate == Fraction(2, 14)
    assert [(item.team_id, item.player_raw) for item in metrics.names] == [
        (1, "Pat Unknown"),
        (1, "Sam Twin"),
    ]


def test_s3_pdf_is_read_from_the_stored_key(conn) -> None:
    """The parser GETs injury_reports.s3_key. It does not rebuild the fetcher key."""
    _seed_teams(conn)
    _seed_player(conn, 11, "Nikola", "Jokić", "Nikola Jokić", 1)
    pdf = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", "Ankle"
            )
        ]
    )
    key = "nba/injury-reports/2026/01/15/stored-not-recomputed.pdf"

    class _Body:
        def read(self) -> bytes:
            return pdf

    class _S3:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def get_object(self, **kwargs: object) -> dict[str, object]:
            self.calls.append(kwargs)
            return {"Body": _Body()}

    s3 = _S3()
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-s3.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha=_sha(pdf),
        key=key,
    )
    outcome = parse_archived_injury_report(conn, report_id, s3_client=s3, bucket="raw-bucket")
    assert s3.calls == [{"Bucket": "raw-bucket", "Key": key}]
    assert outcome.parse_status == "ok"
    assert _stored_rows(conn, report_id)[0]["player_id"] == 11


def test_sha_mismatch_and_a_bad_pdf_keep_existing_rows(conn, tmp_path) -> None:
    """A bad body sets parse_status to failed and leaves the previous players in place."""
    _seed_teams(conn)
    _seed_player(conn, 11, "Nikola", "Jokić", "Nikola Jokić", 1)
    pdf = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", "Ankle"
            )
        ]
    )
    path = tmp_path / "good.pdf"
    path.write_bytes(pdf)
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-bad.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha=_sha(pdf),
        key="nba/injury-reports/2026/01/15/good.pdf",
    )
    assert parse_archived_injury_report(conn, report_id, local_path=path).parse_status == "ok"
    other = tmp_path / "other.pdf"
    other.write_bytes(build_injury_pdf(rows=[]))
    mismatch = parse_archived_injury_report(conn, report_id, local_path=other)
    assert mismatch.parse_status == "failed"
    assert _stored_rows(conn, report_id)[0]["player_raw"] == "Nikola Jokić"
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not-a-pdf")
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE injury_reports SET sha256 = %(sha)s WHERE report_id = %(id)s",
        {"sha": _sha(b"not-a-pdf"), "id": report_id},
    )
    failed = parse_archived_injury_report(conn, report_id, local_path=bad)
    assert failed.parse_status == "failed"
    assert _stored_rows(conn, report_id)[0]["player_raw"] == "Nikola Jokić"
    status = conn.execute(  # type: ignore[attr-defined]
        "SELECT parse_status FROM injury_reports WHERE report_id = %(id)s",
        {"id": report_id},
    ).fetchone()
    assert status["parse_status"] == "failed"


def test_a_revised_pdf_replaces_rows_for_the_same_report(conn, tmp_path) -> None:
    """A second file for the same report_id updates status and drops a removed name."""
    _seed_teams(conn)
    _seed_player(conn, 11, "Nikola", "Jokić", "Nikola Jokić", 1)
    first_pdf = build_injury_pdf(
        rows=[
            PdfRow("01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", ""),
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Pat Unknown",
                "Out",
                "Illness",
            ),
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Nikola Jokić",
                "Questionable",
                "Knee",
            ),
        ]
    )
    # The duplicate Nikola line is last, so Questionable replaces Out, and the
    # blank reason on the first line does not survive.
    path = tmp_path / "first.pdf"
    path.write_bytes(first_pdf)
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-revise.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha=_sha(first_pdf),
        key="nba/injury-reports/2026/01/15/revise.pdf",
    )
    parse_archived_injury_report(conn, report_id, local_path=path)
    assert _stored_rows(conn, report_id) == [
        {
            "team_id": 1,
            "player_raw": "Nikola Jokić",
            "player_id": 11,
            "status": "Questionable",
            "reason": "Knee",
            "match_method": "exact",
        },
        {
            "team_id": 1,
            "player_raw": "Pat Unknown",
            "player_id": None,
            "status": "Out",
            "reason": "Illness",
            "match_method": "unmatched",
        },
    ]
    revised = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026",
                "07:30 (ET)",
                "NSQ@SSQ",
                "North Squad",
                "Nikola Jokić",
                "Available",
                "",
            )
        ]
    )
    revised_path = tmp_path / "revised.pdf"
    revised_path.write_bytes(revised)
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE injury_reports SET sha256 = %(sha)s WHERE report_id = %(id)s",
        {"sha": _sha(revised), "id": report_id},
    )
    outcome = parse_archived_injury_report(conn, report_id, local_path=revised_path)
    assert outcome.parse_status == "ok"
    assert _stored_rows(conn, report_id) == [
        {
            "team_id": 1,
            "player_raw": "Nikola Jokić",
            "player_id": 11,
            "status": "Available",
            "reason": None,
            "match_method": "exact",
        }
    ]


def test_header_only_file_sets_empty_valid_and_clears_rows(conn, tmp_path) -> None:
    """A later empty table is empty_valid and removes players from the earlier file."""
    _seed_teams(conn)
    _seed_player(conn, 11, "Nikola", "Jokić", "Nikola Jokić", 1)
    pdf = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", "Ankle"
            )
        ]
    )
    path = tmp_path / "players.pdf"
    path.write_bytes(pdf)
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-empty.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha=_sha(pdf),
        key="nba/injury-reports/2026/01/15/empty.pdf",
    )
    parse_archived_injury_report(conn, report_id, local_path=path)
    empty = build_injury_pdf(rows=[])
    empty_path = tmp_path / "empty.pdf"
    empty_path.write_bytes(empty)
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE injury_reports SET sha256 = %(sha)s WHERE report_id = %(id)s",
        {"sha": _sha(empty), "id": report_id},
    )
    outcome = parse_archived_injury_report(conn, report_id, local_path=empty_path)
    assert outcome.parse_status == "empty_valid"
    assert _stored_rows(conn, report_id) == []
    metrics = injury_unmatched_metrics(conn, report_id=report_id)
    assert metrics.total == 0
    assert metrics.unmatched == 0
    assert metrics.rate == Fraction(0, 1)
    assert metrics.names == ()


def test_a_checkout_path_is_rejected_before_the_row_changes(conn) -> None:
    """A path inside the git checkout raises and leaves parse_status alone."""
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-checkout.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha="abc",
        key="nba/injury-reports/2026/01/15/checkout.pdf",
    )
    with pytest.raises(ValueError, match="git"):
        parse_archived_injury_report(conn, report_id, local_path=REPO_ROOT / "pyproject.toml")
    status = conn.execute(  # type: ignore[attr-defined]
        "SELECT parse_status FROM injury_reports WHERE report_id = %(id)s",
        {"id": report_id},
    ).fetchone()
    assert status["parse_status"] == "ok"


def test_missing_report_file_and_bucket_are_errors(conn, tmp_path) -> None:
    """A missing report, a missing file, and a missing bucket do not look like a parsed row."""
    with pytest.raises(InjuryParseError, match="report was not found"):
        parse_archived_injury_report(conn, 999999, local_path=tmp_path / "no.pdf")
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-missing-file.pdf",
        published=datetime(2026, 1, 15, 17, 0, tzinfo=UTC),
        sha="abc",
        key="nba/injury-reports/2026/01/15/missing.pdf",
    )
    with pytest.raises(InjuryParseError, match="file was not found"):
        parse_archived_injury_report(conn, report_id, local_path=tmp_path / "no.pdf")
    with pytest.raises(ValueError, match="bucket"):
        parse_archived_injury_report(conn, report_id)


def test_as_of_orders_by_published_at_then_report_id(conn) -> None:
    """The newest published_at at or before T wins. Equal times use the higher report_id."""
    instant = datetime(2026, 6, 1, 15, 0, tzinfo=UTC)
    low = _insert_report(
        conn,
        url="https://example.test/asof-low",
        published=instant,
        sha="a",
        key="nba/injury-reports/low.pdf",
        status="ok",
    )
    mid = _insert_report(
        conn,
        url="https://example.test/asof-mid",
        published=instant + timedelta(hours=1),
        sha="b",
        key="nba/injury-reports/mid.pdf",
        status="ok",
    )
    high = _insert_report(
        conn,
        url="https://example.test/asof-high",
        published=instant,
        sha="c",
        key="nba/injury-reports/high.pdf",
        status="failed",
    )
    assert high > low
    at_tie = select_injury_report_as_of(conn, instant)
    assert at_tie is not None
    assert at_tie.report_id == high
    assert at_tie.parse_status == "failed"
    assert select_injury_report_as_of(conn, instant) == at_tie
    later = select_injury_report_as_of(conn, instant + timedelta(hours=1))
    assert later is not None
    assert later.report_id == mid
    assert select_injury_report_as_of(conn, instant - MICRO) is None
    assert select_injury_report_as_of(conn, instant + MICRO) is not None
    assert select_injury_report_as_of(conn, instant + MICRO).report_id == high  # type: ignore[union-attr]
    with pytest.raises(ValueError, match="timezone-aware"):
        select_injury_report_as_of(conn, datetime(2026, 6, 1, 15, 0))


def test_as_of_spring_forward_and_fall_back(conn) -> None:
    """Spring-forward and fall-back compare in UTC, including the gap and the repeated hour."""
    before = datetime(2026, 3, 8, 6, 30, tzinfo=UTC)
    after = datetime(2026, 3, 8, 7, 15, tzinfo=UTC)
    later = datetime(2026, 3, 8, 7, 45, tzinfo=UTC)
    id_before = _insert_report(
        conn,
        url="https://example.test/spring-before",
        published=before,
        sha="a",
        key="k-before",
    )
    id_after = _insert_report(
        conn,
        url="https://example.test/spring-after",
        published=after,
        sha="b",
        key="k-after",
    )
    id_later = _insert_report(
        conn,
        url="https://example.test/spring-later",
        published=later,
        sha="c",
        key="k-later",
    )
    assert (
        select_injury_report_as_of(conn, datetime(2026, 3, 8, 1, 30, tzinfo=ET)).report_id
        == id_before
    )  # type: ignore[union-attr]
    assert (
        select_injury_report_as_of(conn, datetime(2026, 3, 8, 7, 0, tzinfo=UTC)).report_id
        == id_before
    )  # type: ignore[union-attr]
    assert (
        select_injury_report_as_of(conn, datetime(2026, 3, 8, 3, 15, tzinfo=ET)).report_id
        == id_after
    )  # type: ignore[union-attr]
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=ET)
    assert gap.astimezone(UTC) == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    assert select_injury_report_as_of(conn, gap).report_id == id_after  # type: ignore[union-attr]
    assert (
        select_injury_report_as_of(conn, datetime(2026, 3, 8, 3, 45, tzinfo=ET)).report_id
        == id_later
    )  # type: ignore[union-attr]

    first = datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=0)
    second = datetime(2026, 11, 1, 1, 30, tzinfo=ET, fold=1)
    assert first.astimezone(UTC) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert second.astimezone(UTC) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    id_first = _insert_report(
        conn,
        url="https://example.test/fall-first",
        published=first,
        sha="d",
        key="k-first",
    )
    id_second = _insert_report(
        conn,
        url="https://example.test/fall-second",
        published=second,
        sha="e",
        key="k-second",
    )
    assert select_injury_report_as_of(conn, first).report_id == id_first  # type: ignore[union-attr]
    assert (
        select_injury_report_as_of(conn, datetime(2026, 11, 1, 6, 0, tzinfo=UTC)).report_id
        == id_first
    )  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, second).report_id == id_second  # type: ignore[union-attr]
    assert id_first != id_second


def test_as_of_uses_the_same_instant_in_eastern_and_utc(conn) -> None:
    """Noon Eastern is 17:00 UTC in January and 16:00 UTC in July. A fixed offset would miss."""
    winter_et = datetime(2026, 1, 15, 12, 0, tzinfo=ET)
    winter_utc = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    summer_et = datetime(2026, 7, 15, 12, 0, tzinfo=ET)
    summer_utc = datetime(2026, 7, 15, 16, 0, tzinfo=UTC)
    assert winter_et.astimezone(UTC) == winter_utc
    assert summer_et.astimezone(UTC) == summer_utc
    winter_decoy = _insert_report(
        conn,
        url="https://example.test/winter-decoy",
        published=datetime(2026, 1, 15, 16, 0, tzinfo=UTC),
        sha="a",
        key="winter-decoy",
    )
    winter = _insert_report(
        conn,
        url="https://example.test/winter",
        published=winter_utc,
        sha="b",
        key="winter",
    )
    summer = _insert_report(
        conn,
        url="https://example.test/summer",
        published=summer_utc,
        sha="c",
        key="summer",
    )
    summer_decoy = _insert_report(
        conn,
        url="https://example.test/summer-decoy",
        published=datetime(2026, 7, 15, 17, 0, tzinfo=UTC),
        sha="d",
        key="summer-decoy",
    )
    assert select_injury_report_as_of(conn, winter_et).report_id == winter  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, winter_utc).report_id == winter  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, winter_et).report_id != winter_decoy  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, summer_et).report_id == summer  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, summer_utc).report_id == summer  # type: ignore[union-attr]
    assert select_injury_report_as_of(conn, summer_et).report_id != summer_decoy  # type: ignore[union-attr]


def test_cli_parses_a_local_pdf_and_selects_as_of(conn, tmp_path, capsys) -> None:
    """injury-parse and injury-as-of do not need a BDL key. A bad path exits 2."""
    _seed_teams(conn)
    _seed_player(conn, 11, "Nikola", "Jokić", "Nikola Jokić", 1)
    pdf = build_injury_pdf(
        rows=[
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Nikola Jokić", "Out", "Ankle"
            ),
            PdfRow(
                "01/15/2026", "07:30 (ET)", "NSQ@SSQ", "North Squad", "Pat Unknown", "Out", "Rest"
            ),
        ]
    )
    path = tmp_path / "cli.pdf"
    path.write_bytes(pdf)
    published = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    report_id = _insert_report(
        conn,
        url="https://example.test/injury-cli.pdf",
        published=published,
        sha=_sha(pdf),
        key="nba/injury-reports/2026/01/15/cli.pdf",
    )
    code = main(
        ["injury-parse", "--report-id", str(report_id), "--pdf", str(path)],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 0
    text = capsys.readouterr().out
    assert f"report_id={report_id}" in text
    assert "parse_status=ok" in text
    assert "rows=2" in text
    assert "unmatched=1" in text
    assert "rate=1/2" in text
    code = main(
        ["injury-as-of", "--at", "2026-01-15T17:00:00Z"],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 0
    assert f"report_id={report_id}" in capsys.readouterr().out
    code = main(
        ["injury-as-of", "--at", "2026-01-15T16:59:59Z"],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 1
    assert "missing" in capsys.readouterr().err
    code = main(
        ["injury-as-of", "--at", "2026-01-15T17:00:00"],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 2
    code = main(
        ["injury-parse", "--report-id", str(report_id), "--pdf", str(REPO_ROOT / "pyproject.toml")],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 2
    code = main(
        ["injury-parse", "--report-id", str(report_id)],
        env={},
        connect=lambda: conn,
        commit=False,
    )
    assert code == 2
