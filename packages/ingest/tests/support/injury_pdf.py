"""Build an in-memory injury-report PDF for tests.

The bytes are a positioned table: Game Date, Game Time, Matchup, Team,
Player Name, Current Status, Reason. Nothing is written under the checkout.
The font is a DejaVu Sans subset so accented names survive text extraction
on a machine that does not have system fonts installed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

_FONT_PATH = Path(__file__).resolve().parent / "fonts" / "DejaVuSans-subset.ttf"
_FONT_NAME = "InjuryDejaVu"
_PAGE_SIZE = (1000, 792)
_COLUMNS = (
    ("game_date", 36, "Game Date"),
    ("game_time", 120, "Game Time"),
    ("matchup", 210, "Matchup"),
    ("team", 300, "Team"),
    ("player_name", 460, "Player Name"),
    ("status", 610, "Current Status"),
    ("reason", 720, "Reason"),
)


@dataclass(frozen=True)
class PdfRow:
    """One visual line. Empty fields are not drawn, so a reason-only line wraps."""

    game_date: str = ""
    game_time: str = ""
    matchup: str = ""
    team: str = ""
    player_name: str = ""
    status: str = ""
    reason: str = ""


def _font() -> str:
    """Register the subset once per process and return its reportlab name."""
    if _FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(_FONT_NAME, str(_FONT_PATH)))
    return _FONT_NAME


def build_injury_pdf(
    pages: Sequence[Sequence[PdfRow]] | None = None,
    *,
    rows: Sequence[PdfRow] | None = None,
    title: str = "Injury Report: 01/15/2026 05:00 PM",
    header: bool = True,
) -> bytes:
    """Return a PDF whose text sits on the official injury-report columns.

    ``pages`` is one list of lines per page. ``rows`` is a one-page shortcut.
    ``header`` False draws the title and the lines but not the column titles,
    which is how a headerless file is produced.
    """
    if pages is None:
        pages = [list(rows or ())]
    buffer = BytesIO()
    document = canvas.Canvas(buffer, pagesize=_PAGE_SIZE)
    font = _font()
    total = len(pages)
    for number, lines in enumerate(pages, start=1):
        document.setFont(font, 9)
        document.drawString(36, 750, title)
        if header:
            for _key, x, label in _COLUMNS:
                document.drawString(x, 724, label)
        y = 704
        for line in lines:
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
            y -= 16
        document.drawString(36, 24, f"Page {number} of {total}")
        document.showPage()
    document.save()
    return buffer.getvalue()
