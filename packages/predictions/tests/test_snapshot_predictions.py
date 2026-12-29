"""Four snapshot points, ten markets, and the append-only tip rules."""

from __future__ import annotations

import json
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
        approved=True,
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
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            %(game_id)s, %(player_id)s, %(game_date)s, TRUE, 32,
            %(pts)s, 4, 3, 1, 1, 0, %(stamp)s,
            (SELECT team_id FROM players WHERE player_id = %(player_id)s)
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
    _box(conn, 1, 11, VISIBLE, pts=8)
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
                   as_of, model_version, prediction, line, edge, status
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
        assert row["model_version"] == f"{row['market']}-v1"
        assert row["as_of"] == _as_of(TIP, row["snapshot_point"])
        if row["player_id"] == 11:
            assert row["line"] is None
            assert row["edge"] is None
        else:
            assert row["line"] is not None
            assert row["edge"] == float(row["prediction"]) - float(row["line"])


def test_a_live_model_from_another_feature_version_writes_nothing(
    conn: object, model_bundles: object
) -> None:
    """One model trained on other features stops the game instead of scoring wrong inputs."""
    _slate(conn)
    _register_all(conn, model_bundles)
    store = model_bundles.store
    files = store.read_files(model_bundles.versions["pts"]["v1"][0])
    manifest = {**json.loads(files["manifest.json"]), "feature_version": 1}
    older = store.write_files(
        "pts-older", {**files, "manifest.json": json.dumps(manifest).encode()}
    )
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE model_versions SET s3_uri = %s WHERE version = 'pts-v1'", (older,)
    )

    with pytest.raises(ValueError, match="trained on feature version 1"):
        _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=10))

    assert _rows(conn) == []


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


def test_every_market_row_stays_after_the_write(conn: object, model_bundles: object) -> None:
    """A snapshot write keeps every scored market. Gate decisions live in market_gate."""
    _slate(conn)
    _register_all(conn, model_bundles)
    now = _as_of(TIP, "12h") + timedelta(minutes=5)
    written = _write(conn, model_bundles, "12h", now)
    assert written
    rows = _rows(conn)
    assert {row["player_id"] for row in rows} == {10, 11, 12}
    assert {row["market"] for row in rows if row["player_id"] == 11} == set(MARKETS)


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
    early_reb = [
        row for row in _rows(conn, 100) if row["player_id"] == 10 and row["market"] == "reb"
    ][0]
    assert reb["prediction"] == early_reb["prediction"]
    assert reb["line"] == Decimal("99.5")
    assert reb["edge"] == float(reb["prediction"]) - 99.5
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


def _bare(conn: object) -> None:
    """Two clubs and one prior game, with no odds median."""
    _team(conn, 1, "HOM")
    _team(conn, 2, "AWY")
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _game(conn, 1, PRIOR_TIP)
    _box(conn, 1, 10, VISIBLE, pts=10)
    _box(conn, 1, 11, VISIBLE, pts=8)
    _game(conn, 100, TIP)


def _pick(
    conn: object,
    player_id: int,
    market: str,
    point: str,
    tip: datetime = TIP,
) -> dict:
    matched = [
        row
        for row in _rows(conn)
        if row["player_id"] == player_id
        and row["market"] == market
        and row["snapshot_point"] == point
        and row["tip_utc"] == tip
    ]
    assert len(matched) == 1
    return matched[0]


def test_median_stamped_after_the_scheduled_instant_is_stored(
    conn: object, model_bundles: object
) -> None:
    """A median a few minutes after the snapshot instant is stored with the prediction."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    stamp = as_of + timedelta(minutes=3)
    _line(conn, 100, 10, "reb", "12h", TIP, Decimal("7.5"), stamp)
    _write(conn, model_bundles, "12h", stamp)
    row = _pick(conn, 10, "reb", "12h")
    assert row["as_of"] == as_of
    assert math.isfinite(row["prediction"])
    assert row["line"] == Decimal("7.5")
    assert row["edge"] == float(row["prediction"]) - 7.5


def test_rerun_fills_a_null_line_without_a_new_row(conn: object, model_bundles: object) -> None:
    """A later median fills line and edge on the same row and keeps the stored prediction."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=1))
    before = _pick(conn, 10, "reb", "12h")
    assert before["line"] is None
    assert before["edge"] is None
    count = len(_rows(conn))
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots
        SET prediction = 40
        WHERE game_id = 100 AND player_id = 10 AND market = 'reb' AND snapshot_point = '12h'
        """
    )
    stamp = as_of + timedelta(minutes=3)
    _line(conn, 100, 10, "reb", "12h", TIP, Decimal("12.5"), stamp)
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=4))
    after = _pick(conn, 10, "reb", "12h")
    assert len(_rows(conn)) == count
    assert after["prediction"] == 40.0
    assert after["line"] == Decimal("12.5")
    assert after["edge"] == 27.5
    assert after["model_version"] == before["model_version"]
    assert after["as_of"] == before["as_of"]
    assert after["status"] == "active"


def test_rerun_does_not_replace_a_stored_line(conn: object, model_bundles: object) -> None:
    """A median that changes later does not replace a line already stored."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    _line(conn, 100, 10, "reb", "12h", TIP, Decimal("6.5"), as_of - timedelta(minutes=1))
    now = as_of + timedelta(minutes=2)
    _write(conn, model_bundles, "12h", now)
    stored = _pick(conn, 10, "reb", "12h")
    count = len(_rows(conn))
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE odds_median
        SET line = 30
        WHERE game_id = 100 AND player_id = 10 AND market = 'reb' AND snapshot_point = '12h'
        """
    )
    _write(conn, model_bundles, "12h", now + timedelta(minutes=1))
    again = _pick(conn, 10, "reb", "12h")
    assert len(_rows(conn)) == count
    assert again["line"] == stored["line"]
    assert again["edge"] == stored["edge"]
    assert again["prediction"] == stored["prediction"]
    assert again["model_version"] == stored["model_version"]
    assert again["as_of"] == stored["as_of"]


def test_median_from_another_snapshot_point_is_not_attached(
    conn: object, model_bundles: object
) -> None:
    """A median stored for 6h is not the 12h line."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    _line(conn, 100, 10, "reb", "6h", TIP, Decimal("9.5"), as_of + timedelta(minutes=1))
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=5))
    row = _pick(conn, 10, "reb", "12h")
    assert row["line"] is None
    assert row["edge"] is None


def test_median_after_the_writer_clock_is_not_attached(conn: object, model_bundles: object) -> None:
    """A median stamped after now is left empty."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    now = as_of + timedelta(minutes=5)
    _line(conn, 100, 10, "reb", "12h", TIP, Decimal("4.5"), now + timedelta(minutes=1))
    _write(conn, model_bundles, "12h", now)
    row = _pick(conn, 10, "reb", "12h")
    assert row["line"] is None
    assert row["edge"] is None


def test_restored_tip_fills_a_null_line_and_the_old_tip_stays_empty(
    conn: object, model_bundles: object
) -> None:
    """A superseded tip is not filled. Restoring that tip can fill its NULL line."""
    _bare(conn)
    _register_all(conn, model_bundles)
    as_of = _as_of(TIP, "12h")
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=1))
    original = _pick(conn, 10, "reb", "12h")
    assert original["line"] is None
    postponed = TIP + timedelta(days=1)
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE games SET tip_utc = %(tip)s WHERE game_id = 100",
        {"tip": postponed},
    )
    _line(conn, 100, 10, "reb", "12h", TIP, Decimal("8.5"), as_of + timedelta(minutes=3))
    _write(conn, model_bundles, "1h", postponed - timedelta(minutes=20))
    pushed = _pick(conn, 10, "reb", "12h", TIP)
    assert pushed["status"] == "superseded"
    assert pushed["line"] is None
    assert pushed["edge"] is None
    assert pushed["prediction"] == original["prediction"]
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE games SET tip_utc = %(tip)s WHERE game_id = 100",
        {"tip": TIP},
    )
    before = len(_rows(conn))
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=10))
    restored = _pick(conn, 10, "reb", "12h", TIP)
    assert len(_rows(conn)) == before
    assert restored["status"] == "active"
    assert restored["line"] == Decimal("8.5")
    assert restored["edge"] == float(restored["prediction"]) - 8.5
    assert restored["prediction"] == original["prediction"]
    assert restored["model_version"] == original["model_version"]
    assert restored["as_of"] == original["as_of"]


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
