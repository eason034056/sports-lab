"""Backend form for the shared fixture matches the numbers the frontend scores.

``apps/web/tests/game-log-contract.test.ts`` loads this same file and runs
``filterGameLog``, ``summarizeGames``, ``sideAgainstLine``, and
``formatHitRate``. The two suites agree when both equal ``expected``.
"""

from __future__ import annotations

import json
from pathlib import Path

from gamelog.build import build_team_log, to_document
from gamelog.form import LogForm
from gamelog.schema import validate_team_log

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "game-log-contract.json"


def _assert_form(form: LogForm, expected: dict[str, object]) -> None:
    assert form.default_line == expected["default_line"]
    assert form.l10_hits == expected["l10_hits"]
    assert form.l10_unders == expected["l10_unders"]
    assert form.l10_pushes == expected["l10_pushes"]
    assert form.l10_n == expected["l10_n"]
    assert form.average == expected["average"]
    assert form.delta == expected["delta"]
    assert form.form == expected["form"]


def test_contract_form_and_published_shape() -> None:
    """DNP sentinels stay in the file and out of the L10 default line."""
    payload = json.loads(FIXTURE.read_text())
    logs = build_team_log(payload["rows"], payload["through"])
    document = to_document(logs["NYK"])
    validate_team_log(document)
    by_name = {player.player: player for player in logs["NYK"].players}
    casey = by_name["Casey North"]
    casey_expected = payload["expected"]["Casey North"]
    played = [game for game in casey.games if game["minutes"] > 0]
    assert [game["date_et"] for game in played[:10]] == casey_expected["l10_dates"]
    assert casey.games[0]["date_et"] == "2026-11-11"
    assert casey.games[0]["minutes"] == 0
    assert casey.games[0]["stats"]["pts"] == 99
    assert played[-1]["date_et"] == "2026-10-31"
    assert played[-1]["stats"]["pts"] == 40
    nov10 = next(game for game in casey.games if game["date_et"] == "2026-11-10")
    assert nov10["home"] is True
    assert nov10["opponent"] == "BOS"
    assert nov10["minutes"] == 30
    assert nov10["stats"]["pts"] == 22
    assert nov10["stats"]["pra"] == 34
    assert casey.position == "G"
    for market in ("pts", "fg3m", "pra"):
        _assert_form(casey.form[market], casey_expected[market])

    eden = by_name["Eden Brooks"]
    eden_expected = payload["expected"]["Eden Brooks"]
    eden_played = [game for game in eden.games if game["minutes"] > 0]
    assert [game["date_et"] for game in eden_played] == eden_expected["l10_dates"]
    assert eden.position == "F"
    dnp = next(game for game in eden.games if game["date_et"] == "2026-11-10")
    assert dnp["minutes"] == 0
    _assert_form(eden.form["pts"], eden_expected["pts"])
    assert "Micah Lang" in by_name
    assert by_name["Micah Lang"].position == "C"

    nolan = by_name["Nolan Peck"]
    nolan_expected = payload["expected"]["Nolan Peck"]
    dnp_dates = [game["date_et"] for game in nolan.games if game["minutes"] == 0]
    assert dnp_dates == nolan_expected["dnp_dates"]
    nolan_played = [game for game in nolan.games if game["minutes"] > 0]
    assert [game["date_et"] for game in nolan_played[:10]] == nolan_expected["l10_dates"]
    assert nolan_played[10]["date_et"] == nolan_expected["outside_l10"]
    assert nolan_played[10]["stats"]["pts"] == 40
    for market in ("pts", "pra"):
        _assert_form(nolan.form[market], nolan_expected[market])
