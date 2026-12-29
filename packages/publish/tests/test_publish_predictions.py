"""Publisher reads active snapshot rows and writes public JSON."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from db.constants import MARKETS, SNAPSHOT_POINTS
from publish.build import build_publication
from publish.publish import (
    LATEST_CACHE_CONTROL,
    DataCheckError,
    LocalDirectoryTarget,
    publish_predictions,
)
from publish.query import load_active_predictions
from publish.schema import (
    PublishSchemaError,
    validate_game_point,
    validate_slate,
)
from publish_db import admin_url, conn, migrated_database
from publish_seed import (
    DATE_ET,
    GAME_ID,
    NOW,
    TIP,
    as_of,
    insert_live_observation,
    insert_median,
    insert_quote,
    seed_active_slate,
    seed_gate,
)

# Imported fixtures stay in this module so pytest registers them here.
_FIXTURES = (admin_url, conn, migrated_database)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _public(root: Path, *parts: str) -> Path:
    return root.joinpath("data", "v1", "public", *parts)


def test_query_returns_active_rows_and_ignores_superseded(conn: object) -> None:
    seed_active_slate(conn)
    rows = load_active_predictions(conn)
    assert rows
    assert all(row["status"] == "active" for row in rows)
    assert all(row["tip_utc"] == TIP for row in rows)
    assert {row["prediction"] for row in rows} == {28.5}
    assert 11.0 not in {row["prediction"] for row in rows}


def test_null_line_and_edge_stay_null_in_json(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    waiting = [prop for prop in slate["props"] if prop["market"] == "fg3m"]
    posted = [prop for prop in slate["props"] if prop["market"] == "pts"]
    assert waiting
    assert all(prop["line"] is None and prop["edge"] is None for prop in waiting)
    assert all(prop["line"] == 25.5 and prop["edge"] == 3.0 for prop in posted)
    dumped = json.dumps(slate)
    assert "p_over" not in dumped
    game = _read(_public(tmp_path, "games", str(GAME_ID), "6h.json"))
    assert "p_over" not in json.dumps(game)
    assert all("p_over" not in prop for prop in game["props"])


def test_every_stored_row_still_publishes(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    assert slate["props"]
    combos = {(prop["market"], prop["snapshot_point"]) for prop in slate["props"]}
    expected = {(market, point) for market in MARKETS for point in SNAPSHOT_POINTS}
    assert combos == expected
    assert len(expected) == 40
    for point in SNAPSHOT_POINTS:
        game = _read(_public(tmp_path, "games", str(GAME_ID), f"{point}.json"))
        markets = {prop["market"] for prop in game["props"]}
        assert markets == set(MARKETS)


def test_form_block_uses_the_same_as_of_and_median_line(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "games", str(GAME_ID), "6h.json"))
    assert "form" in game
    pts = next(item for item in game["form"] if item["market"] == "pts")
    prop = next(item for item in game["props"] if item["market"] == "pts")
    assert pts["as_of"] == prop["as_of"] == as_of(TIP, "6h").isoformat()
    assert pts["line"] == prop["line"] == 25.5
    assert pts["l10_n"] == 10
    assert pts["l10_hits"] == 5
    assert prop["l10_hits"] == 5
    assert prop["l10_n"] == 10
    threes = next(item for item in game["form"] if item["market"] == "fg3m")
    waiting = next(item for item in game["props"] if item["market"] == "fg3m")
    assert threes["line"] is None
    assert waiting["line"] is None
    assert threes["as_of"] == waiting["as_of"]


def test_props_carry_the_push_count_and_the_spread(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots SET line = 20, edge = prediction - 20
         WHERE market = 'pts' AND status = 'active'
        """
    )
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "games", str(GAME_ID), "6h.json"))
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    in_game = next(item for item in game["props"] if item["market"] == "pts")
    in_slate = next(
        item
        for item in slate["props"]
        if item["market"] == "pts" and item["snapshot_point"] == "6h"
    )
    for prop in (in_game, in_slate):
        assert (prop["l10_hits"], prop["l10_pushes"], prop["l10_n"]) == (5, 5, 10)
        assert prop["std_10"] == pytest.approx(5.270, abs=0.001)


def test_a_steady_player_publishes_the_floor_of_their_own_prediction(conn: object) -> None:
    """Every seeded game has 4 rebounds and the prediction is 28.5."""
    seed_active_slate(conn)
    slate = build_publication(conn, now=NOW).latest
    spreads = [prop["std_10"] for prop in slate["props"] if prop["market"] == "reb"]
    assert spreads == pytest.approx([4.111] * len(SNAPSHOT_POINTS), abs=0.001)


def test_form_rows_stay_free_of_the_spread(conn: object, tmp_path: Path) -> None:
    """The site's form schema is strict and has no ``std_10`` key."""
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "games", str(GAME_ID), "6h.json"))
    assert all("std_10" not in row for row in game["form"])


def test_public_paths_and_reserved_pro_path(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    latest = _public(tmp_path, "latest", "slate.json")
    dated = _public(tmp_path, "slates", f"{DATE_ET}.json")
    game = _public(tmp_path, "games", str(GAME_ID), "6h.json")
    assert latest.is_file()
    assert dated.is_file()
    assert game.is_file()
    assert _read(latest)["date_et"] == DATE_ET
    assert _read(dated)["date_et"] == DATE_ET
    pro = tmp_path / "data" / "v1" / "pro"
    assert pro.is_dir()
    assert list(pro.rglob("*.json")) == []
    versioned = tmp_path / "v" / "v1" / "public" / "latest" / "slate.json"
    assert versioned.is_file()
    manifest = _read(tmp_path / "manifest.json")
    assert manifest["version"] == "v1"


def test_publish_writes_only_the_files_a_reader_can_request(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    seed_gate(conn, decided_at=NOW, passed=set())
    publish_predictions(conn, tmp_path, now=NOW)
    written = {
        path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file()
    }
    points = {f"{GAME_ID}/{point}.json" for point in SNAPSHOT_POINTS}
    assert written == {
        "data/v1/public/gate.json",
        "data/v1/public/latest/slate.json",
        f"data/v1/public/slates/{DATE_ET}.json",
        *(f"data/v1/public/games/{name}" for name in points),
        *(f"data/v1/public/latest/games/{name}" for name in points),
    }


def test_a_second_publish_adds_no_files(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW)
    before = {path for path in tmp_path.rglob("*") if path.is_file()}
    publish_predictions(conn, tmp_path, now=NOW + timedelta(minutes=5))
    assert {path for path in tmp_path.rglob("*") if path.is_file()} == before


def test_schema_accepts_published_files_and_rejects_p_over(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    game = _read(_public(tmp_path, "games", str(GAME_ID), "12h.json"))
    validate_slate(slate)
    validate_game_point(game)
    broken = json.loads(json.dumps(slate))
    broken["props"][0]["p_over"] = 0.61
    with pytest.raises(PublishSchemaError, match="p_over"):
        validate_slate(broken)
    missing_form = json.loads(json.dumps(game))
    del missing_form["form"]
    with pytest.raises(PublishSchemaError):
        validate_game_point(missing_form)


def test_failed_daily_check_does_not_overwrite_latest(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    latest = _public(tmp_path, "latest", "slate.json")
    before = latest.read_text(encoding="utf-8")
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            900, '2025-26', 'preseason', %(tip)s, 'scheduled',
            1, 2, %(stamp)s
        )
        """,
        {"tip": TIP + timedelta(days=1), "stamp": NOW},
    )
    with pytest.raises(DataCheckError):
        publish_predictions(conn, tmp_path, now=NOW, version="v2")
    assert latest.read_text(encoding="utf-8") == before
    assert _read(tmp_path / "manifest.json")["version"] == "v1"
    assert not (tmp_path / "v" / "v2").exists()


def test_refuses_to_overwrite_the_live_version(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    with pytest.raises(Exception, match="active version"):
        publish_predictions(conn, tmp_path, now=NOW, version="v1")


def test_build_publication_omits_superseded_and_keeps_nulls(conn: object) -> None:
    seed_active_slate(conn)
    publication = build_publication(conn, now=NOW)
    slate = publication.slates[DATE_ET]
    assert all(prop["prediction"] == 28.5 for prop in slate["props"])
    assert any(prop["line"] is None for prop in slate["props"])
    game = publication.games[(str(GAME_ID), "6h")]
    validate_game_point(game)
    validate_slate(slate)


def test_latest_cache_control_is_sixty_seconds() -> None:
    assert LATEST_CACHE_CONTROL == "public, max-age=60"
    target = LocalDirectoryTarget
    assert target is not None


def test_output_inside_the_repository_is_refused(conn: object) -> None:
    seed_active_slate(conn)
    with pytest.raises(Exception, match="git repository"):
        publish_predictions(conn, REPO_ROOT / "packages" / "publish", now=NOW, version="v1")


def test_invented_line_is_not_written_when_median_is_missing(conn: object) -> None:
    seed_active_slate(conn, include_null_line=False)
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots
           SET line = NULL, edge = NULL
         WHERE game_id = 100 AND market = 'stl' AND snapshot_point = '1h'
           AND status = 'active'
        """
    )
    rows = load_active_predictions(conn)
    stl = next(row for row in rows if row["market"] == "stl" and row["snapshot_point"] == "1h")
    assert stl["line"] is None
    assert stl["edge"] is None
    publication = build_publication(conn, now=NOW)
    prop = next(
        item for item in publication.games[(str(GAME_ID), "1h")]["props"] if item["market"] == "stl"
    )
    assert prop["line"] is None
    assert prop["edge"] is None


def test_live_observation_quote_is_published_in_books(conn: object, tmp_path: Path) -> None:
    """Live snapshots store the ladder in prop_line_observations, not odds_raw."""
    seed_active_slate(conn)
    late = as_of(TIP, "6h") + timedelta(minutes=5)
    insert_live_observation(conn, market="pts", point="6h", line=Decimal("25.5"), stamp=late)
    insert_live_observation(conn, market="pts", point="3h", line=Decimal("24.5"), stamp=late)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "latest", "games", str(GAME_ID), "6h.json"))
    pts = next(prop for prop in game["props"] if prop["market"] == "pts")
    assert pts["line"] == 25.5
    assert pts["books"]
    assert pts["books"][0]["bookmaker"] == "DraftKings"
    assert pts["books"][0]["line"] == 25.5
    assert all(book["line"] != 24.5 for book in pts["books"])
    threes = next(prop for prop in game["props"] if prop["market"] == "fg3m")
    assert threes["line"] is None
    assert threes["books"] == []


def test_late_quote_after_scheduled_as_of_is_published_in_books(
    conn: object, tmp_path: Path
) -> None:
    """A live stamp a few minutes after the 6h instant still belongs on that point."""
    seed_active_slate(conn)
    late = as_of(TIP, "6h") + timedelta(minutes=5)
    insert_quote(conn, market="pts", point="6h", line=Decimal("25.5"), stamp=late)
    insert_quote(conn, market="pts", point="3h", line=Decimal("24.5"), stamp=late)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "games", str(GAME_ID), "6h.json"))
    pts = next(prop for prop in game["props"] if prop["market"] == "pts")
    assert pts["line"] == 25.5
    assert pts["books"]
    assert pts["books"][0]["bookmaker"] == "DraftKings"
    assert pts["books"][0]["line"] == 25.5
    assert all(book["line"] != 24.5 for book in pts["books"])
    threes = next(prop for prop in game["props"] if prop["market"] == "fg3m")
    assert threes["line"] is None
    assert threes["books"] == []


def test_quote_after_stored_line_does_not_enter_books(conn: object, tmp_path: Path) -> None:
    """Books follow the quotes behind the stored line, not a later quote."""
    seed_active_slate(conn)
    stored_at = as_of(TIP, "6h") + timedelta(minutes=5)
    later = stored_at + timedelta(minutes=10)
    insert_median(conn, market="pts", point="6h", line=Decimal("25.5"), stamp=stored_at)
    insert_quote(conn, market="pts", point="6h", line=Decimal("25.5"), stamp=stored_at)
    insert_quote(conn, market="pts", point="6h", line=Decimal("26.5"), stamp=later)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "latest", "games", str(GAME_ID), "6h.json"))
    pts = next(prop for prop in game["props"] if prop["market"] == "pts")
    assert pts["line"] == 25.5
    assert pts["books"]
    assert pts["books"][0]["bookmaker"] == "DraftKings"
    assert pts["books"][0]["line"] == 25.5
    assert all(book["line"] != 26.5 for book in pts["books"])


def test_books_pick_the_main_rung_not_a_later_alternate(conn: object, tmp_path: Path) -> None:
    """One rung per book uses the same main-line rule as the median."""
    seed_active_slate(conn)
    stored_at = as_of(TIP, "6h") + timedelta(minutes=5)
    later = stored_at + timedelta(minutes=1)
    insert_median(conn, market="pts", point="6h", line=Decimal("25.5"), stamp=later)
    insert_quote(
        conn,
        market="pts",
        point="6h",
        line=Decimal("25.5"),
        stamp=stored_at,
        over_odds=-110,
        under_odds=-110,
    )
    insert_quote(
        conn,
        market="pts",
        point="6h",
        line=Decimal("30.5"),
        stamp=later,
        over_odds=-200,
        under_odds=150,
    )
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    game = _read(_public(tmp_path, "latest", "games", str(GAME_ID), "6h.json"))
    pts = next(prop for prop in game["props"] if prop["market"] == "pts")
    assert pts["line"] == 25.5
    assert len(pts["books"]) == 1
    assert pts["books"][0]["bookmaker"] == "DraftKings"
    assert pts["books"][0]["line"] == 25.5
    assert pts["books"][0]["over_odds"] == -110
    assert pts["books"][0]["under_odds"] == -110


def test_later_line_fill_does_not_rewrite_an_immutable_game_url(
    conn: object, tmp_path: Path
) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    immutable = _public(tmp_path, "games", str(GAME_ID), "6h.json")
    before = immutable.read_text(encoding="utf-8")
    first = json.loads(before)
    waiting = next(prop for prop in first["props"] if prop["market"] == "fg3m")
    assert waiting["line"] is None
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots
           SET line = 3.5, edge = prediction - 3.5
         WHERE game_id = 100 AND market = 'fg3m' AND snapshot_point = '6h'
           AND status = 'active'
        """
    )
    publish_predictions(conn, tmp_path, now=NOW, version="v2")
    assert immutable.read_text(encoding="utf-8") == before
    current = _read(_public(tmp_path, "latest", "games", str(GAME_ID), "6h.json"))
    filled = next(prop for prop in current["props"] if prop["market"] == "fg3m")
    assert filled["line"] == 3.5
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    slate_fill = next(
        prop
        for prop in slate["props"]
        if prop["market"] == "fg3m" and prop["snapshot_point"] == "6h"
    )
    assert slate_fill["line"] == 3.5


def test_slate_as_of_is_the_newest_active_snapshot_instant(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    assert slate["as_of"] == as_of(TIP, "1h").isoformat()
    assert slate["as_of"] != as_of(TIP, "12h").isoformat()
