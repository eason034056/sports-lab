"""QA probes for the official injury-report layout and Last, First names."""

from __future__ import annotations

from io import BytesIO

from ingest.injury_parse import PlayerRecord, match_player, parse_injury_pdf
from injury_pdf import _COLUMNS, _PAGE_SIZE, PdfRow, _font
from reportlab.pdfgen import canvas


def _placed_pdf(pages: list[tuple[bool, list[tuple[float, PdfRow]]]]) -> bytes:
    """Draw rows at caller y positions. A false header flag omits column titles."""
    buffer = BytesIO()
    document = canvas.Canvas(buffer, pagesize=_PAGE_SIZE)
    font = _font()
    total = len(pages)
    for number, (header, lines) in enumerate(pages, start=1):
        document.setFont(font, 9)
        document.drawString(36, 750, "Injury Report: 11/04/2026 01:30 PM")
        if header:
            for _key, x, label in _COLUMNS:
                document.drawString(x, 724, label)
        for y, line in lines:
            values = {
                "game_date": line.game_date,
                "game_time": line.game_time,
                "matchup": line.matchup,
                "team": line.team,
                "player_name": line.player_name,
                "status": line.status,
                "reason": line.reason,
            }
            for key, x, _label in _COLUMNS:
                text = values[key]
                if text:
                    document.drawString(x, y, text)
        document.drawString(36, 24, f"Page {number} of {total}")
        document.showPage()
    document.save()
    return buffer.getvalue()


def test_blank_date_rows_stay_separate_and_keep_the_team() -> None:
    """A blank date, time, matchup, or team repeats the last one, including page 2."""
    hawks = PdfRow(
        "11/04/2026",
        "07:00 (ET)",
        "ATL@WAS",
        "Atlanta Hawks",
        "Dennis, RayJ",
        "Questionable",
        "G League - Two-Way",
    )
    gilbert = PdfRow(
        player_name="Gilbert, Keshon",
        status="Doubtful",
        reason="G League - Two-Way",
    )
    beekman = PdfRow(
        team="Washington Wizards",
        player_name="Beekman, Reece",
        status="Out",
        reason="Injury/Illness - Right AC Joint Injury",
    )
    nets = PdfRow(team="Brooklyn Nets", reason="NOT YET SUBMITTED")
    duren = PdfRow(
        team="Detroit Pistons",
        player_name="Duren, Jalen",
        status="Out",
        reason="Injury/Illness - Right Hamstring Strain",
    )
    harkless = PdfRow(
        player_name="Harkless, Elijah",
        status="Questionable",
        reason="G League - Two-Way",
    )
    pdf = _placed_pdf(
        [
            (True, [(700, hawks), (678, gilbert), (656, beekman), (634, nets), (612, duren)]),
            (False, [(700, harkless)]),
        ]
    )
    rows = parse_injury_pdf(pdf)
    assert [(row.team, row.player_name, row.status, row.reason) for row in rows] == [
        ("Atlanta Hawks", "Dennis, RayJ", "Questionable", "G League - Two-Way"),
        ("Atlanta Hawks", "Gilbert, Keshon", "Doubtful", "G League - Two-Way"),
        ("Washington Wizards", "Beekman, Reece", "Out", "Injury/Illness - Right AC Joint Injury"),
        ("Detroit Pistons", "Duren, Jalen", "Out", "Injury/Illness - Right Hamstring Strain"),
        ("Detroit Pistons", "Harkless, Elijah", "Questionable", "G League - Two-Way"),
    ]


def test_wrapped_reason_above_the_name_stays_with_that_player() -> None:
    """A reason wrapped around a centered name stays on that name."""
    vukcevic = PdfRow(
        "01/15/2026",
        "07:00 (ET)",
        "WAS@LAL",
        "Washington Wizards",
        "Vukcevic, Tristan",
        "Out",
        "Injury/Illness - Left Hip Impingement",
    )
    watkins = PdfRow(player_name="Watkins, Jamir", status="Out")
    upper = PdfRow(reason="Injury/Illness - Left ACL Repair /")
    lower = PdfRow(reason="Surgery")
    pdf = _placed_pdf([(True, [(400, vukcevic), (378, upper), (371, watkins), (364, lower)])])
    rows = parse_injury_pdf(pdf)
    assert len(rows) == 2
    assert rows[0].reason == "Injury/Illness - Left Hip Impingement"
    assert rows[1].player_name == "Watkins, Jamir"
    assert rows[1].status == "Out"
    assert "Left ACL Repair" in rows[1].reason
    assert "Surgery" in rows[1].reason


def _player(player_id: int, first: str, last: str, team_id: int) -> PlayerRecord:
    return PlayerRecord(player_id, first, last, f"{first} {last}", team_id)


def test_last_comma_first_matches_the_bdl_player() -> None:
    """Official ``Last, First`` lines map to BDL ``First Last``, suffixes included."""
    players = [
        _player(1, "Nikola", "Jokić", 1),
        _player(2, "Luka", "Dončić", 2),
        _player(3, "Dennis", "Schröder", 1),
        _player(4, "Jusuf", "Nurkić", 1),
        _player(5, "Jonas", "Valančiūnas", 1),
        _player(6, "Kristaps", "Porziņģis", 1),
        _player(7, "Alperen", "Şengün", 1),
        _player(8, "Shai", "Gilgeous-Alexander", 1),
        _player(9, "Royce", "O'Neale", 1),
        _player(10, "Karl-Anthony", "Towns", 1),
        _player(11, "P.J.", "Washington", 1),
        _player(12, "D'Angelo", "Russell", 1),
        _player(13, "Seth", "Curry", 21),
        _player(14, "Stephen", "Curry", 10),
        _player(15, "Gary", "Payton", 1),
        _player(16, "Gary", "Payton II", 1),
        _player(17, "Nae'Qwan", "Tomlin", 1),
        _player(18, "Christopher", "Cenac Jr.", 1),
        _player(19, "Ernest", "Udeh Jr.", 1),
        _player(31, "Jalen", "Williams", 1),
        _player(32, "Jalen", "Williams", 2),
        _player(33, "Jaylin", "Williams", 1),
        _player(34, "Robert", "Williams", 1),
        _player(35, "Robert", "Williams III", 1),
        _player(36, "Jalen", "Johnson", 1),
        _player(37, "RayJ", "Dennis", 1),
        _player(38, "Jayson", "Tatum", 1),
    ]
    cases = [
        ("Jokić, Nikola", 1, 1),
        ("Jokic, Nikola", 1, 1),
        ("Dončić, Luka", 2, 2),
        ("Schröder, Dennis", 1, 3),
        ("Nurkić, Jusuf", 1, 4),
        ("Valančiūnas, Jonas", 1, 5),
        ("Porziņģis, Kristaps", 1, 6),
        ("Şengün, Alperen", 1, 7),
        ("Gilgeous-Alexander, Shai", 1, 8),
        ("O'Neale, Royce", 1, 9),
        ("Towns, Karl-Anthony", 1, 10),
        ("Washington, P.J.", 1, 11),
        ("Russell, D'Angelo", 1, 12),
        ("Curry, Seth", 20, 13),
        ("Curry, Stephen", 10, 14),
        ("Payton II, Gary", 1, 16),
        ("Payton, Gary", 1, 15),
        ("Tomlin, Nae'Qwan", 1, 17),
        ("Cenac Jr., Christopher", 1, 18),
        ("Udeh, Jr., Ernest", 1, 19),
        ("Williams, Jalen", 1, 31),
        ("Williams, Jalen", 2, 32),
        ("Williams, Jaylin", 1, 33),
        ("Williams III, Robert", 1, 35),
        ("Williams, Robert", 1, 34),
        ("Dennis, RayJ", 1, 37),
        ("Tatum, Jayson", 1, 38),
        ("Johnson, Jalen", 1, 36),
    ]
    misses = [
        (name, team_id, expected, match_player(name, team_id, players).player_id)
        for name, team_id, expected in cases
        if match_player(name, team_id, players).player_id != expected
    ]
    assert misses == []
