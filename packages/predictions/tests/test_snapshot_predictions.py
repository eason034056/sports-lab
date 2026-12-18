"""Four snapshot points, ten markets, and the append-only tip rules."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from db.constants import MARKETS, SNAPSHOT_POINTS
from features import FEATURE_NAMES, build_roster_features
from models import load_registered_model, register_model
from predictions import NoLiveModelError, write_snapshot_predictions
from snapshot_db import admin_url, conn, migrated_database, model_bundles

# Imported fixtures stay in this module so pytest registers them here.
_FIXTURES = (admin_url, conn, migrated_database, model_bundles)

TIP = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)
PRIOR_TIP = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def _as_of(tip: datetime, point: str) -> datetime:
    return tip - timedelta(hours=HOURS[point])


def _register(conn: object, bundles: object, market: str, generation: str = "v1") -> str:
    uri, feature_hash = bundles.versions[market][generation]
    version = f"{market}-{generation}"
    register_model(
        conn,
        version=version,
        market=market,
        family="lightgbm",
        trained_through=date(2026, 1, 1),
        code_sha="spo193",
        feature_hash=feature_hash,
        metrics={"mae": 1.0},
        s3_uri=uri,
        status="live",
    )
    return version


def _register_all(conn: object, bundles: object) -> None:
    for market in MARKETS:
        _register(conn, bundles, market)


def _team(conn: object, team_id: int, abbr: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (%(team_id)s, %(abbr)s, %(abbr)s)
        ON CONFLICT (team_id) DO NOTHING
        """,
        {"team_id": team_id, "abbr": abbr},
    )


def _player(conn: object, player_id: int, team_id: int, name: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%(player_id)s, %(name)s, 'Player', %(full)s, %(team_id)s)
        ON CONFLICT (player_id) DO NOTHING
        """,
        {"player_id": player_id, "name": name, "full": f"{name} Player", "team_id": team_id},
    )


def _game(conn: object, game_id: int, tip: datetime, *, home: int = 1, away: int = 2) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, '2025-26', 'regular', %(tip)s, 'scheduled',
            %(home)s, %(away)s, %(stamp)s
        )
        """,
        {"game_id": game_id, "tip": tip, "home": home, "away": away, "stamp": VISIBLE},
    )


def _box(
    conn: object,
    game_id: int,
    player_id: int,
    stamp: datetime,
    *,
    pts: float,
) -> None:
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = %(game_id)s",
        {"game_id": game_id},
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(game_date)s, TRUE, 32,
            %(pts)s, 4, 3, 1, 1, 0, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "game_date": game_date,
            "pts": pts,
            "stamp": stamp,
        },
    )


def _line(
    conn: object,
    game_id: int,
    player_id: int,
    market: str,
    point: str,
    tip: datetime,
    line: Decimal,
    stamp: datetime,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(point)s, %(tip)s, %(line)s,
            2, 2, %(vendors)s, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "point": point,
            "tip": tip,
            "line": line,
            "vendors": ["book_a", "book_b"],
            "stamp": stamp,
        },
    )


def _slate(conn: object, tip: datetime = TIP, *, game_id: int = 100) -> None:
    """Home player 10 has a line. Away player 11 does not. Outsider 12 has points only."""
    _team(conn, 1, "HOM")
    _team(conn, 2, "AWY")
    _team(conn, 3, "OUT")
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _player(conn, 12, 3, "Quoted")
    _player(conn, 13, 3, "Silent")
    _game(conn, 1, PRIOR_TIP, home=1, away=3)
    _box(conn, 1, 10, VISIBLE, pts=10)
    _game(conn, game_id, tip)
    for point in SNAPSHOT_POINTS:
        stamp = _as_of(tip, point) - timedelta(minutes=1)
        for index, market in enumerate(MARKETS):
            _line(
                conn,
                game_id,
                10,
                market,
                point,
                tip,
                Decimal(index + 1) + Decimal("0.5"),
                stamp,
            )
        _line(conn, game_id, 12, "pts", point, tip, Decimal("19.5"), stamp)


def _rows(conn: object, game_id: int = 100) -> list[dict]:
    return list(
        conn.execute(  # type: ignore[attr-defined]
            """
            SELECT game_id, player_id, market, snapshot_point, tip_utc,
                   as_of, model_version, prediction, line, edge, gate_open, status
            FROM prediction_snapshots
            WHERE game_id = %(game_id)s
            ORDER BY tip_utc, player_id, market, snapshot_point
            """,
            {"game_id": game_id},
        ).fetchall()
    )


def _signature(rows: list[dict]) -> list[tuple]:
    return [
        (
            row["player_id"],
            row["market"],
            row["snapshot_point"],
            row["prediction"],
            row["line"],
            row["edge"],
            row["model_version"],
            row["as_of"],
        )
        for row in rows
    ]


def _write(conn: object, bundles: object, point: str, now: datetime, **kwargs: object):
    return write_snapshot_predictions(
        conn,
        kwargs.pop("game_id", 100),
        point,
        now=now,
        store=bundles.store,
        gate=kwargs.pop("gate", None),
    )


def test_writes_every_market_and_snapshot_point(conn: object, model_bundles: object) -> None:
    """Each roster player and each quoted outsider gets one finite prediction."""
    _slate(conn)
    _register_all(conn, model_bundles)
    for point in SNAPSHOT_POINTS:
        written = _write(conn, model_bundles, point, _as_of(TIP, point) + timedelta(minutes=20))
        assert written
        assert all("p_over" not in row for row in written)
    rows = _rows(conn)
    assert len(rows) == 4 * (10 + 10 + 1)
    by_player: dict[int, list[dict]] = {}
    for row in rows:
        by_player.setdefault(row["player_id"], []).append(row)
    assert set(by_player) == {10, 11, 12}
    assert {row["market"] for row in by_player[10]} == set(MARKETS)
    assert {row["market"] for row in by_player[11]} == set(MARKETS)
    assert {row["market"] for row in by_player[12]} == {"pts"}
    assert {row["snapshot_point"] for row in rows} == set(SNAPSHOT_POINTS)
    columns = {
        row["column_name"]
        for row in conn.execute(  # type: ignore[attr-defined]
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'prediction_snapshots'
            """
        ).fetchall()
    }
    assert "p_over" not in columns
    assert "prediction" in columns
    for row in rows:
        assert isinstance(row["prediction"], float)
        assert math.isfinite(row["prediction"])
        assert row["status"] == "active"
        assert row["gate_open"] is False
        assert row["model_version"] == f"{row['market']}-v1"
        assert row["as_of"] == _as_of(TIP, row["snapshot_point"])
        if row["player_id"] == 11:
            assert row["line"] is None
            assert row["edge"] is None
        else:
            assert row["line"] is not None
            assert row["edge"] == float(row["prediction"]) - float(row["line"])


def test_rerun_keeps_the_stored_prediction(conn: object, model_bundles: object) -> None:
    """The same tip and snapshot point does not insert or replace a row."""
    _slate(conn)
    _register_all(conn, model_bundles)
    now = _as_of(TIP, "12h") + timedelta(minutes=15)
    _write(conn, model_bundles, "12h", now)
    before = _rows(conn)
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE odds_median
        SET line = line + 3
        WHERE game_id = 100 AND snapshot_point = '12h'
        """
    )
    _register(conn, model_bundles, "pts", "v2")
    _write(conn, model_bundles, "12h", now + timedelta(minutes=5))
    after = _rows(conn)
    assert len(after) == len(before)
    assert _signature(after) == _signature(before)
    assert {row["model_version"] for row in after if row["market"] == "pts"} == {"pts-v1"}


def test_tip_change_supersedes_and_restore_reactivates(conn: object, model_bundles: object) -> None:
    """A new tip keeps the old rows and marks them superseded. Restoring reactivates them."""
    _slate(conn)
    _register_all(conn, model_bundles)
    for point in SNAPSHOT_POINTS:
        _write(conn, model_bundles, point, _as_of(TIP, point) + timedelta(minutes=10))
    original = _rows(conn)
    original_count = len(original)
    original_signature = _signature(original)
    postponed = TIP + timedelta(days=1)
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE games SET tip_utc = %(tip)s WHERE game_id = 100",
        {"tip": postponed},
    )
    for point in SNAPSHOT_POINTS:
        stamp = _as_of(postponed, point) - timedelta(minutes=1)
        for index, market in enumerate(MARKETS):
            _line(
                conn,
                100,
                10,
                market,
                point,
                postponed,
                Decimal(index + 1) + Decimal("0.5"),
                stamp,
            )
        _line(conn, 100, 12, "pts", point, postponed, Decimal("19.5"), stamp)
    _write(conn, model_bundles, "1h", postponed - timedelta(minutes=20))
    stored = _rows(conn)
    old = [row for row in stored if row["tip_utc"] == TIP]
    new = [row for row in stored if row["tip_utc"] == postponed]
    assert len(old) == original_count
    assert _signature(old) == original_signature
    assert {row["status"] for row in old} == {"superseded"}
    assert len(new) == original_count
    assert {row["status"] for row in new} == {"active"}
    assert len(stored) == original_count * 2
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE games SET tip_utc = %(tip)s WHERE game_id = 100",
        {"tip": TIP},
    )
    _write(conn, model_bundles, "1h", TIP - timedelta(minutes=20))
    restored = _rows(conn)
    brought_back = [row for row in restored if row["tip_utc"] == TIP]
    pushed_aside = [row for row in restored if row["tip_utc"] == postponed]
    assert len(restored) == original_count * 2
    assert len(brought_back) == original_count
    assert _signature(brought_back) == original_signature
    assert {row["status"] for row in brought_back} == {"active"}
    assert {row["status"] for row in pushed_aside} == {"superseded"}


def test_four_points_keep_the_first_model_version(conn: object, model_bundles: object) -> None:
    """A promotion after the first point does not change the version used later."""
    _slate(conn)
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=10))
    _register(conn, model_bundles, "pts", "v2")
    for point in ("6h", "3h", "1h"):
        _write(conn, model_bundles, point, _as_of(TIP, point) + timedelta(minutes=10))
    rows = _rows(conn)
    assert {row["snapshot_point"] for row in rows if row["market"] == "pts"} == set(SNAPSHOT_POINTS)
    assert {row["model_version"] for row in rows if row["market"] == "pts"} == {"pts-v1"}
    assert {row["model_version"] for row in rows if row["market"] == "reb"} == {"reb-v1"}


def test_gate_open_is_false_and_rows_stay(conn: object, model_bundles: object) -> None:
    """A closed gate is stored and does not remove the row. A passed gate is only a flag."""
    _slate(conn)
    _register_all(conn, model_bundles)
    now = _as_of(TIP, "12h") + timedelta(minutes=5)
    gate = {("pts", "12h"): True, ("reb", "12h"): False}
    written = _write(conn, model_bundles, "12h", now, gate=gate)
    assert written
    rows = _rows(conn)
    assert {row["player_id"] for row in rows} == {10, 11, 12}
    assert {row["market"] for row in rows if row["player_id"] == 11} == set(MARKETS)
    assert all(row["gate_open"] is True for row in rows if row["market"] == "pts")
    assert all(row["gate_open"] is False for row in rows if row["market"] != "pts")


def test_late_information_does_not_change_the_prediction(
    conn: object, model_bundles: object
) -> None:
    """Rows published after the scheduled instant leave the prediction unchanged."""
    _slate(conn, game_id=100)
    _slate_second = 200
    _game(conn, _slate_second, TIP)
    stamp = _as_of(TIP, "12h") - timedelta(minutes=1)
    for index, market in enumerate(MARKETS):
        if market == "reb":
            continue
        _line(
            conn,
            200,
            10,
            market,
            "12h",
            TIP,
            Decimal(index + 1) + Decimal("0.5"),
            stamp,
        )
    _line(conn, 200, 12, "pts", "12h", TIP, Decimal("19.5"), stamp)
    _register_all(conn, model_bundles)
    early_rows = build_roster_features(conn, 100, _as_of(TIP, "12h"), "12h")
    model = load_registered_model(conn, "pts-v1", model_bundles.store)
    early_vector = [row for row in early_rows if row.player_id == 10 and row.market == "pts"][0]
    early_prediction = model.predict(
        [
            _score_row(
                early_vector,
                _component_maps(early_rows, 10, "pts"),
            )
        ]
    )[0]
    now = _as_of(TIP, "12h") + timedelta(minutes=20)
    _write(conn, model_bundles, "12h", now)
    stored_early = [
        row for row in _rows(conn, 100) if row["player_id"] == 10 and row["market"] == "pts"
    ][0]
    assert stored_early["prediction"] == early_prediction
    assert stored_early["as_of"] == _as_of(TIP, "12h")
    leaked_at = _as_of(TIP, "12h") + timedelta(minutes=1)
    _game(conn, 50, PRIOR_TIP + timedelta(days=3), home=1, away=2)
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE games SET available_at = %(stamp)s WHERE game_id = 50",
        {"stamp": leaked_at},
    )
    _box(conn, 50, 10, leaked_at, pts=100)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES ('https://example.test/late.pdf', %(stamp)s, %(sha)s, 'late.pdf', 'ok')
        """,
        {"stamp": leaked_at, "sha": "ab" * 32},
    )
    report_id = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id FROM injury_reports"
    ).fetchone()["report_id"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%(report_id)s, 1, 'Home Player', 10, 'Out', 'ankle', 'exact')
        """,
        {"report_id": report_id},
    )
    _line(conn, 200, 10, "reb", "12h", TIP, Decimal("99.5"), leaked_at)
    late_rows = build_roster_features(conn, 100, _as_of(TIP, "12h") + timedelta(hours=2), "12h")
    late_vector = [row for row in late_rows if row.player_id == 10 and row.market == "pts"][0]
    late_prediction = model.predict(
        [_score_row(late_vector, _component_maps(late_rows, 10, "pts"))]
    )[0]
    assert late_prediction != early_prediction
    same_cutoff = build_roster_features(conn, 100, _as_of(TIP, "12h"), "12h")
    assert _feature_tuple(same_cutoff, 10, "pts") == _feature_tuple(early_rows, 10, "pts")
    _write(conn, model_bundles, "12h", now, game_id=200)
    stored_late = [
        row for row in _rows(conn, 200) if row["player_id"] == 10 and row["market"] == "pts"
    ][0]
    assert stored_late["prediction"] == stored_early["prediction"]
    reb = [row for row in _rows(conn, 200) if row["player_id"] == 10 and row["market"] == "reb"][0]
    assert reb["line"] is None
    assert reb["edge"] is None
    _write(conn, model_bundles, "12h", now + timedelta(minutes=5), game_id=100)
    rerun = [row for row in _rows(conn, 100) if row["player_id"] == 10 and row["market"] == "pts"][
        0
    ]
    assert rerun["prediction"] == stored_early["prediction"]
    assert rerun["line"] == stored_early["line"]
    assert rerun["edge"] == stored_early["edge"]
    assert rerun["model_version"] == stored_early["model_version"]
    assert rerun["as_of"] == stored_early["as_of"]


def test_skips_a_point_that_is_not_due(conn: object, model_bundles: object) -> None:
    """Nothing is written before the snapshot instant or at and after tip."""
    _slate(conn)
    _register_all(conn, model_bundles)
    assert _write(conn, model_bundles, "12h", _as_of(TIP, "12h") - timedelta(seconds=1)) == ()
    assert _rows(conn) == []
    assert _write(conn, model_bundles, "1h", TIP) == ()
    assert _write(conn, model_bundles, "1h", TIP + timedelta(minutes=1)) == ()
    assert _rows(conn) == []
    written = _write(conn, model_bundles, "12h", _as_of(TIP, "12h"))
    assert written
    assert {row["snapshot_point"] for row in _rows(conn)} == {"12h"}
    with pytest.raises(ValueError):
        _write(conn, model_bundles, "2h", TIP - timedelta(hours=1))


def test_missing_live_model_writes_nothing(conn: object, model_bundles: object) -> None:
    """A market with no live version raises, and this call stores no rows."""
    _slate(conn)
    for market in MARKETS:
        if market == "stl":
            continue
        _register(conn, model_bundles, market)
    with pytest.raises(NoLiveModelError, match="stl"):
        _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=5))
    assert _rows(conn) == []


class _ScoreRow:
    def __init__(self, source: object, component_features: dict) -> None:
        self.game_id = source.game_id
        self.player_id = source.player_id
        self.market = source.market
        self.snapshot_point = source.snapshot_point
        self.features = source.features
        self.component_features = component_features


def _component_maps(rows: object, player_id: int, market: str) -> dict:
    from features import MARKET_COMPONENTS

    names = MARKET_COMPONENTS[market]
    if len(names) <= 1:
        return {}
    found = {}
    for name in names:
        matched = [row for row in rows if row.player_id == player_id and row.market == name]
        found[name] = {column: float(matched[0].features[column]) for column in matched[0].features}
    return found


def _feature_tuple(rows: object, player_id: int, market: str) -> tuple[float, ...]:
    matched = [row for row in rows if row.player_id == player_id and row.market == market]
    return tuple(float(matched[0].features[name]) for name in FEATURE_NAMES)


def _score_row(source: object, component_features: dict) -> _ScoreRow:
    return _ScoreRow(source, component_features)
