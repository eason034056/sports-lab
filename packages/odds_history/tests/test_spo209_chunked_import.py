"""SPO-209: chunked median rebuild, bulk COPY upsert, durable batch commits.

These tests describe bounded-memory median writes, per-batch commits, and
O(1) PostgresResolver lookups. They fail on the importer that rebuilds every
touched game in one query and holds the whole season in one transaction.
"""

from __future__ import annotations

import gc
import importlib.util
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from builders import MapResolver, bookmaker, envelope, market, ou, write_snapshot
from support import insert_game, insert_player, insert_teams

SEEN = datetime(2024, 11, 12, 11, 57, 20, tzinfo=UTC)
TIP = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
MIDNIGHT_TIP = datetime(2024, 11, 12, 23, 55, tzinfo=UTC)
MIDNIGHT_COMMENCE = datetime(2024, 11, 13, 0, 5, tzinfo=UTC)


def _db_helpers():
    path = Path(__file__).resolve().parents[2] / "db" / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("sports_lab_db_conftest_spo209", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("db test helpers are missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def odds_conn() -> Iterator[object]:
    helpers = _db_helpers()
    admin = helpers._admin_url()
    name = f"spo209_{uuid.uuid4().hex[:8]}"
    url = helpers._create_database(admin, name)
    helpers.upgrade(url)
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    helpers._drop_database(admin, name)


def _points_payload(
    *,
    event_id: str,
    timestamp: str,
    over: int | None = -110,
    under: int | None = -110,
    player: str = "Jayson Tatum",
    line: float = 25.5,
    vendor_key: str = "draftkings",
    vendor_title: str = "DraftKings",
    point: str = "12h",
    commence_time: str = "2024-11-13T00:00:00Z",
) -> dict:
    return envelope(
        [
            bookmaker(
                vendor_key,
                vendor_title,
                [market("player_points", ou(player, line, over, under))],
            )
        ],
        event_id=event_id,
        timestamp=timestamp,
        point=point,
        commence_time=commence_time,
    )


def _insert_raw(
    conn: Any,
    *,
    game_id: int,
    player_id: int = 10,
    vendor: str = "DraftKings",
    line: str = "25.5",
    seen: datetime = SEEN,
    point: str = "12h",
) -> None:
    conn.execute(
        """
        INSERT INTO odds_raw (
            game_id, player_id, market, vendor, line, observed_at,
            over_odds, under_odds, snapshot_point, market_type, available_at
        ) VALUES (
            %s, %s, 'pts', %s, %s, %s,
            -110, -110, %s, 'over_under', %s
        )
        """,
        (game_id, player_id, vendor, Decimal(line), seen, point, seen),
    )


def _seed_games(conn: Any, game_ids: Sequence[int]) -> None:
    insert_teams(conn)
    insert_player(conn, 10)
    for offset, game_id in enumerate(game_ids):
        insert_game(conn, game_id, TIP + timedelta(hours=offset), season="2024-25")


class _CopySink:
    def __init__(self, owner: _RecordingConn) -> None:
        self._owner = owner

    def __enter__(self) -> _CopySink:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def write_row(self, row: Sequence[object]) -> None:
        self._owner.copied_rows.append(tuple(row))

    def write(self, data: object) -> None:
        self._owner.copied_bytes.append(data)


class _RecordingCursor:
    def __init__(self, owner: _RecordingConn) -> None:
        self._owner = owner
        self.rowcount = 0
        self._rows: list[object] = []

    def __enter__(self) -> _RecordingCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: object, params: object = None) -> _RecordingCursor:
        return self._owner.execute(sql, params)

    def copy(self, sql: object) -> _CopySink:
        self._owner.statements.append(str(sql))
        self._owner.copy_statements.append(str(sql))
        return _CopySink(self._owner)

    def fetchall(self) -> list[object]:
        return list(self._rows)

    def fetchone(self) -> object:
        return self._rows[0] if self._rows else None


class _RecordingConn:
    """psycopg stand-in that records SQL, COPY, commits, and per-row inserts."""

    def __init__(self, *, copy: bool = True) -> None:
        self.statements: list[str] = []
        self.copy_statements: list[str] = []
        self.copied_rows: list[tuple[object, ...]] = []
        self.copied_bytes: list[object] = []
        self.commits = 0
        self.rowcount = 0
        self._copy = copy
        self.query_rows: list[dict[str, Any]] = []
        self.distinct_game_ids: list[int] = []

    def execute(self, sql: object, params: object = None) -> SimpleNamespace:
        text = str(sql)
        self.statements.append(text)
        upper = text.upper()
        if "INSERT INTO" in upper and "ODDS_MEDIAN" in upper and "VALUES" in upper:
            self.rowcount = 1
        elif "INSERT INTO" in upper and "ODDS_MEDIAN" in upper:
            self.rowcount = len(self.copied_rows) or 1
        else:
            self.rowcount = 0
        cursor = SimpleNamespace(rowcount=self.rowcount)
        cursor.fetchall = lambda: list(self.query_rows)  # type: ignore[attr-defined]
        cursor.fetchone = lambda: (  # type: ignore[attr-defined]
            {"n": len(self.copied_rows)} if self.copied_rows else {"n": 0}
        )
        return cursor

    def cursor(self, *_args: object, **_kwargs: object) -> Any:
        if not self._copy:
            return _NoCopyCursor(self)
        return _RecordingCursor(self)

    def commit(self) -> None:
        self.commits += 1

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class _NoCopyCursor:
    def __init__(self, owner: _RecordingConn) -> None:
        self._owner = owner

    def __enter__(self) -> _NoCopyCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: object, params: object = None) -> Any:
        return self._owner.execute(sql, params)

    def fetchall(self) -> list[object]:
        return list(self._owner.query_rows)

    def fetchone(self) -> None:
        return None


class _CountingConn:
    """Wrap a live connection and record commits, COPY, and odds_raw queries."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.statements: list[str] = []
        self.copy_statements: list[str] = []
        self.commits = 0
        self.query_game_id_batches: list[list[int]] = []

    def _note(self, sql: object, params: object = None) -> None:
        text = str(sql)
        self.statements.append(text)
        compact = " ".join(text.split()).upper()
        if compact.startswith("COPY ") or " COPY " in f" {compact}":
            self.copy_statements.append(text)
        if "FROM ODDS_RAW" in compact and params:
            game_ids = None
            if isinstance(params, dict):
                game_ids = params.get("game_ids")
            elif isinstance(params, (list, tuple)) and params:
                game_ids = params[0] if isinstance(params[0], (list, tuple)) else None
            if game_ids is not None:
                self.query_game_id_batches.append([int(item) for item in game_ids])

    def execute(self, sql: object, params: object = None, **kwargs: object) -> Any:
        self._note(sql, params)
        return self._inner.execute(sql, params, **kwargs)

    def cursor(self, *args: object, **kwargs: object) -> Any:
        return _CountingCursor(self, self._inner.cursor(*args, **kwargs))

    def commit(self) -> None:
        self.commits += 1
        self._inner.commit()

    def transaction(self) -> Any:
        return self._inner.transaction()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _CountingCursor:
    def __init__(self, owner: _CountingConn, inner: Any) -> None:
        self._owner = owner
        self._inner = inner

    def __enter__(self) -> _CountingCursor:
        self._inner.__enter__()
        return self

    def __exit__(self, *args: object) -> object:
        return self._inner.__exit__(*args)

    def execute(self, sql: object, params: object = None) -> Any:
        self._owner._note(sql, params)
        return self._inner.execute(sql, params)

    def copy(self, sql: object) -> Any:
        self._owner.copy_statements.append(str(sql))
        self._owner._note(sql)
        return self._inner.copy(sql)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _ResolverConn:
    """Minimal connection that serves games and players rows to PostgresResolver."""

    def __init__(self, games: list[dict[str, Any]], players: list[dict[str, Any]]) -> None:
        self.games = games
        self.players = players
        self.loads = {"games": 0, "players": 0}

    def cursor(self, *_args: object, **_kwargs: object) -> _ResolverCursor:
        return _ResolverCursor(self)


class _ResolverCursor:
    def __init__(self, owner: _ResolverConn) -> None:
        self._owner = owner
        self._rows: list[dict[str, Any]] = []

    def __enter__(self) -> _ResolverCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: object, params: object = None) -> _ResolverCursor:
        text = " ".join(str(sql).split()).lower()
        if "from games" in text:
            self._owner.loads["games"] += 1
            self._rows = list(self._owner.games)
        elif "from players" in text:
            self._owner.loads["players"] += 1
            self._rows = list(self._owner.players)
        else:
            self._rows = []
        return self

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


def _median(
    *,
    game_id: int = 100,
    player_id: int = 10,
    vendors: tuple[str, ...] = ("DraftKings", "FanDuel"),
) -> Any:
    from odds_history.median_builder import HistoricalMedian

    return HistoricalMedian(
        game_id=game_id,
        player_id=player_id,
        market="pts",
        snapshot_point="12h",
        tip_utc=TIP,
        line=Decimal("25.5"),
        book_count=len(vendors),
        bdl_overlap_book_count=len(vendors),
        vendors=vendors,
        available_at=SEEN,
    )


def test_median_game_batch_size_is_twenty_five() -> None:
    from odds_history.median_builder import MEDIAN_GAME_BATCH_SIZE

    assert MEDIAN_GAME_BATCH_SIZE == 25


def test_rebuild_and_persist_medians_returns_zero_for_empty_game_ids() -> None:
    from odds_history.median_builder import rebuild_and_persist_medians

    conn = _RecordingConn()
    assert rebuild_and_persist_medians(conn, game_ids=[]) == 0
    assert rebuild_and_persist_medians(conn, game_ids=()) == 0


def test_rebuild_medians_stays_backward_compatible(odds_conn: object) -> None:
    from odds_history.median_builder import rebuild_medians

    _seed_games(odds_conn, [100])
    _insert_raw(odds_conn, game_id=100)
    _insert_raw(odds_conn, game_id=100, vendor="FanDuel", line="26.5")
    rows = rebuild_medians(odds_conn, game_ids=[100])
    assert len(rows) == 1
    assert rows[0].game_id == 100
    assert rows[0].line == Decimal("26.0")
    assert rebuild_medians(odds_conn, game_ids=[]) == []


def test_rebuild_and_persist_medians_chunks_queries_to_batch_size(odds_conn: object) -> None:
    from odds_history.median_builder import rebuild_and_persist_medians

    game_ids = [100, 200, 300, 400, 500]
    _seed_games(odds_conn, game_ids)
    for game_id in game_ids:
        _insert_raw(odds_conn, game_id=game_id)
        _insert_raw(odds_conn, game_id=game_id, vendor="FanDuel", line="26.5")
    counted = _CountingConn(odds_conn)
    stored = rebuild_and_persist_medians(counted, game_ids=game_ids, batch_size=2)
    assert stored == 5
    assert counted.query_game_id_batches
    assert all(len(batch) <= 2 for batch in counted.query_game_id_batches)
    queried = [game_id for batch in counted.query_game_id_batches for game_id in batch]
    assert queried == game_ids


def test_rebuild_and_persist_medians_matches_rebuild_then_persist(odds_conn: object) -> None:
    from odds_history.median_builder import (
        load_historical_medians,
        persist_medians,
        rebuild_and_persist_medians,
        rebuild_medians,
    )

    game_ids = [100, 200, 300]
    _seed_games(odds_conn, game_ids)
    for game_id in game_ids:
        _insert_raw(odds_conn, game_id=game_id)
        _insert_raw(odds_conn, game_id=game_id, vendor="FanDuel", line="26.5")
        _insert_raw(odds_conn, game_id=game_id, vendor="BetMGM", line="10.5")
    expected = rebuild_medians(odds_conn, game_ids=game_ids)
    persist_medians(odds_conn, expected)
    baseline = load_historical_medians(odds_conn)
    odds_conn.execute("DELETE FROM odds_median")  # type: ignore[attr-defined]
    stored = rebuild_and_persist_medians(odds_conn, game_ids=list(reversed(game_ids)), batch_size=2)
    rebuilt = load_historical_medians(odds_conn)
    assert stored == len(expected)
    assert rebuilt == baseline


def test_rebuild_and_persist_medians_commits_once_per_chunk(odds_conn: object) -> None:
    from odds_history.median_builder import rebuild_and_persist_medians

    game_ids = [100, 200, 300]
    _seed_games(odds_conn, game_ids)
    for game_id in game_ids:
        _insert_raw(odds_conn, game_id=game_id)
    counted = _CountingConn(odds_conn)
    rebuild_and_persist_medians(counted, game_ids=game_ids, batch_size=2)
    assert counted.commits == 2


def test_rebuild_and_persist_medians_loads_distinct_game_ids_when_none(
    odds_conn: object,
) -> None:
    from odds_history.median_builder import load_historical_medians, rebuild_and_persist_medians

    _seed_games(odds_conn, [300, 100])
    _insert_raw(odds_conn, game_id=300)
    _insert_raw(odds_conn, game_id=100)
    stored = rebuild_and_persist_medians(odds_conn, game_ids=None, batch_size=1)
    assert stored == 2
    assert [row.game_id for row in load_historical_medians(odds_conn)] == [100, 300]


def test_rebuild_and_persist_medians_collects_garbage_between_chunks(
    odds_conn: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odds_history import median_builder

    game_ids = [100, 200, 300]
    _seed_games(odds_conn, game_ids)
    for game_id in game_ids:
        _insert_raw(odds_conn, game_id=game_id)
    calls = {"n": 0}
    original = gc.collect

    def _count() -> int:
        calls["n"] += 1
        return original()

    monkeypatch.setattr(gc, "collect", _count)
    median_builder.rebuild_and_persist_medians(odds_conn, game_ids=game_ids, batch_size=1)
    assert calls["n"] >= 3


def test_rebuild_and_persist_medians_logs_chunk_progress(
    odds_conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    from odds_history.median_builder import rebuild_and_persist_medians

    game_ids = [100, 200, 300]
    _seed_games(odds_conn, game_ids)
    for game_id in game_ids:
        _insert_raw(odds_conn, game_id=game_id)
    rebuild_and_persist_medians(odds_conn, game_ids=game_ids, batch_size=2)
    out = capsys.readouterr().out.lower()
    assert "medians chunk" in out
    assert "1/2" in out or "chunk 1" in out


def test_persist_medians_uses_copy_staging_upsert_when_supported() -> None:
    from odds_history.median_builder import MEDIAN_STAGING_TABLE, persist_medians

    conn = _RecordingConn(copy=True)
    stored = persist_medians(
        conn,
        [
            _median(vendors=("DraftKings", "FanDuel")),
            _median(game_id=200, vendors=("Caesars",)),
        ],
    )
    joined = "\n".join(conn.statements).upper()
    copies = "\n".join(conn.copy_statements).upper()
    assert stored == 2
    assert conn.copy_statements, "expected COPY into a median staging table"
    assert MEDIAN_STAGING_TABLE.upper() in copies or MEDIAN_STAGING_TABLE.upper() in joined
    assert any("TEMP" in sql.upper() or "TEMPORARY" in sql.upper() for sql in conn.statements)
    assert "INSERT INTO" in joined and "ODDS_MEDIAN" in joined
    assert "SELECT" in joined
    assert "ON CONFLICT" in joined
    assert "DO UPDATE" in joined
    assert "VENDORS" in joined
    single_row = [
        sql
        for sql in conn.statements
        if "INSERT INTO" in sql.upper() and "ODDS_MEDIAN" in sql.upper() and "VALUES" in sql.upper()
    ]
    assert single_row == []
    assert conn.copied_rows
    vendors_values = [row[8] if len(row) > 8 else row[-2] for row in conn.copied_rows]
    for value in vendors_values:
        if isinstance(value, str):
            assert value.startswith("{") and value.endswith("}")
        else:
            assert isinstance(value, (list, tuple))
            assert all(isinstance(item, str) for item in value)


def test_persist_medians_falls_back_to_row_upserts_without_copy() -> None:
    from odds_history.median_builder import persist_medians

    conn = _RecordingConn(copy=False)
    stored = persist_medians(conn, [_median(), _median(game_id=200)])
    single_row = [
        sql
        for sql in conn.statements
        if "INSERT INTO" in sql.upper() and "ODDS_MEDIAN" in sql.upper() and "VALUES" in sql.upper()
    ]
    assert stored == 2
    assert len(single_row) == 2
    assert conn.copy_statements == []
    assert conn.copied_rows == []


def test_persist_medians_copy_upsert_round_trips_text_array_vendors(odds_conn: object) -> None:
    from odds_history.median_builder import load_historical_medians, persist_medians

    _seed_games(odds_conn, [100])
    stored = persist_medians(
        odds_conn,
        [_median(vendors=("Caesars", "DraftKings", "FanDuel"))],
    )
    assert stored == 1
    loaded = load_historical_medians(odds_conn)
    assert loaded[0].vendors == ("Caesars", "DraftKings", "FanDuel")
    persist_medians(
        odds_conn,
        [_median(vendors=("DraftKings",))],
    )
    again = load_historical_medians(odds_conn)
    assert again[0].vendors == ("DraftKings",)
    assert again[0].bdl_overlap_book_count == 1


def test_run_import_commits_per_file_batch_and_median_chunk(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odds_history import importer, median_builder

    game_ids = [100, 200, 300]
    _seed_games(odds_conn, game_ids)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", 1, raising=False)
    monkeypatch.setattr(median_builder, "MEDIAN_GAME_BATCH_SIZE", 2, raising=False)
    mapping = {}
    for index, game_id in enumerate(game_ids):
        event_id = f"evt{index}"
        mapping[event_id] = game_id
        stamp = (SEEN + timedelta(seconds=index)).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_snapshot(
            tmp_path,
            _points_payload(event_id=event_id, timestamp=stamp),
            season="2024-25",
            event_id=event_id,
            filename="T-12h.json",
        )
    counted = _CountingConn(odds_conn)
    result = importer.run_import(
        tmp_path,
        counted,
        resolver=MapResolver(mapping, {"Jayson Tatum": 10}),
    )
    assert result.insert.inserted == 3
    # Three file batches plus two median chunks (games 100-200, then 300).
    assert counted.commits >= 5


def test_run_import_keeps_earlier_batches_after_interruption(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odds_history import importer

    _seed_games(odds_conn, [100])
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", 1, raising=False)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-a", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt-a",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-b", timestamp="2024-11-12T11:57:21Z", line=26.5),
        season="2024-25",
        event_id="evt-b",
        filename="T-12h.json",
    )
    original = importer._copy_rows
    calls = {"n": 0}

    def _boom(conn: object, rows: object) -> None:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("simulated mid-import interruption")
        original(conn, rows)

    monkeypatch.setattr(importer, "_copy_rows", _boom)
    with pytest.raises(RuntimeError, match="simulated mid-import interruption"):
        importer.run_import(
            tmp_path,
            odds_conn,
            resolver=MapResolver({"evt-a": 100, "evt-b": 100}, {"Jayson Tatum": 10}),
        )
    stored = odds_conn.execute("SELECT count(*) AS n FROM odds_raw").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 1


def test_run_import_is_idempotent_after_per_batch_commits(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odds_history import importer
    from odds_history.median_builder import load_historical_medians

    _seed_games(odds_conn, [100])
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", 1, raising=False)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-a", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt-a",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        _points_payload(
            event_id="evt-b",
            timestamp="2024-11-12T11:57:21Z",
            vendor_key="fanduel",
            vendor_title="FanDuel",
            line=26.5,
        ),
        season="2024-25",
        event_id="evt-b",
        filename="T-12h.json",
    )
    resolver = MapResolver({"evt-a": 100, "evt-b": 100}, {"Jayson Tatum": 10})
    first = importer.run_import(tmp_path, odds_conn, resolver=resolver)
    assert first.insert.inserted == 2
    assert first.insert.already_stored == 0
    medians = load_historical_medians(odds_conn)
    assert len(medians) == 1
    assert medians[0].line == Decimal("26.0")
    second = importer.run_import(tmp_path, odds_conn, resolver=resolver)
    assert second.insert.inserted == 0
    assert second.insert.already_stored == 2
    assert second.medians_stored >= 1
    again = odds_conn.execute("SELECT count(*) AS n FROM odds_raw").fetchone()  # type: ignore[attr-defined]
    assert again["n"] == 2


def test_run_import_counts_duplicate_keys_across_file_batches(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odds_history import importer

    _seed_games(odds_conn, [100])
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", 1, raising=False)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-a", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt-a",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-b", timestamp="2024-11-12T11:57:20Z", line=25.5),
        season="2024-25",
        event_id="evt-b",
        filename="T-12h.json",
    )
    result = importer.run_import(
        tmp_path,
        odds_conn,
        resolver=MapResolver({"evt-a": 100, "evt-b": 100}, {"Jayson Tatum": 10}),
    )
    stored = odds_conn.execute("SELECT count(*) AS n FROM odds_raw").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 1
    assert result.insert.inserted == 1
    assert result.insert.already_stored == 1


def test_run_import_progress_lines_flush(
    odds_conn: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from odds_history import importer

    _seed_games(odds_conn, [100])
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt1", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    flushed: list[str] = []
    original = print

    def _capture(*args: object, **kwargs: object) -> None:
        if kwargs.get("flush"):
            flushed.append(" ".join(str(arg) for arg in args))
        original(*args, **kwargs)

    monkeypatch.setattr("builtins.print", _capture)
    importer.run_import(
        tmp_path,
        odds_conn,
        resolver=MapResolver({"evt1": 100}, {"Jayson Tatum": 10}),
    )
    joined = "\n".join(flushed).lower()
    assert "batch" in joined
    assert "medians chunk" in joined


def _resolver_games() -> list[dict[str, Any]]:
    return [
        {
            "game_id": 100,
            "tip_utc": TIP,
            "season": "2024-25",
            "home_full_name": "Boston Celtics",
            "home_abbreviation": "BOS",
            "away_full_name": "New York Knicks",
            "away_abbreviation": "NYK",
        },
        {
            "game_id": 200,
            "tip_utc": MIDNIGHT_TIP,
            "season": "2024-25",
            "home_full_name": "Los Angeles Lakers",
            "home_abbreviation": "LAL",
            "away_full_name": "Miami Heat",
            "away_abbreviation": "MIA",
        },
        {
            "game_id": 300,
            "tip_utc": TIP,
            "season": "2024-25",
            "home_full_name": "New York Knicks",
            "home_abbreviation": "NYK",
            "away_full_name": "Boston Celtics",
            "away_abbreviation": "BOS",
        },
    ]


def _resolver_players() -> list[dict[str, Any]]:
    return [
        {
            "player_id": 10,
            "full_name": "Jayson Tatum",
            "first_name": "Jayson",
            "last_name": "Tatum",
        },
        {
            "player_id": 11,
            "full_name": "PJ Washington",
            "first_name": "PJ",
            "last_name": "Washington",
        },
        {
            "player_id": 12,
            "full_name": "Jayson Tatum",
            "first_name": "Jayson",
            "last_name": "Tatum",
        },
    ]


def test_postgres_resolver_indexes_players_and_games() -> None:
    from odds_history.importer import PostgresResolver

    conn = _ResolverConn(_resolver_games(), _resolver_players())
    resolver = PostgresResolver(conn)
    assert resolver.resolve_player(name="P.J. Washington", game_id=100) == 11
    player_index = getattr(resolver, "_player_index", None)
    assert isinstance(player_index, dict)
    assert player_index.get("pj washington") == 11
    assert player_index.get("jayson tatum") is None
    memo = getattr(resolver, "_player_memo", None)
    assert isinstance(memo, dict)
    assert memo.get("P.J. Washington") == 11
    assert resolver.game_tip_utc(100) == TIP
    tip_index = getattr(resolver, "_tips_by_game_id", None)
    assert isinstance(tip_index, dict)
    assert tip_index[100] == TIP
    games_by_date = getattr(resolver, "_games_by_date", None)
    assert isinstance(games_by_date, dict)
    assert conn.loads["players"] == 1
    resolver.resolve_player(name="P.J. Washington", game_id=100)
    resolver.resolve_player(name="Nobody", game_id=100)
    assert conn.loads["players"] == 1


def test_postgres_resolver_player_lookup_matches_match_player_id() -> None:
    from odds_history.importer import PlayerCandidate, PostgresResolver, match_player_id

    players = _resolver_players()
    candidates = [
        PlayerCandidate(row["player_id"], row["full_name"], row["first_name"], row["last_name"])
        for row in players
    ]
    resolver = PostgresResolver(_ResolverConn(_resolver_games(), players))
    names = ["Jayson Tatum", "P.J. Washington", "PJ Washington", "Nobody", "", "  "]
    for name in names:
        assert resolver.resolve_player(name=name, game_id=100) == match_player_id(candidates, name)
    assert resolver.resolve_player(name="Jayson Tatum", game_id=100) is None


def test_postgres_resolver_game_lookup_matches_match_game_id_across_midnight() -> None:
    from odds_history.importer import GameCandidate, PostgresResolver, match_game_id

    games = _resolver_games()
    candidates = [
        GameCandidate(
            row["game_id"],
            row["tip_utc"],
            row["season"],
            row["home_full_name"],
            row["home_abbreviation"],
            row["away_full_name"],
            row["away_abbreviation"],
        )
        for row in games
    ]
    resolver = PostgresResolver(_ResolverConn(games, _resolver_players()))
    kwargs = {
        "event_id": "evt1",
        "home_team": "Boston Celtics",
        "away_team": "New York Knicks",
        "season": "2024-25",
    }
    assert resolver.resolve_game(commence_time=TIP, **kwargs) == match_game_id(
        candidates,
        commence_time=TIP,
        home_team="Boston Celtics",
        away_team="New York Knicks",
        season="2024-25",
    )
    midnight_kwargs = {
        "event_id": "evt2",
        "home_team": "Los Angeles Lakers",
        "away_team": "Miami Heat",
        "season": "2024-25",
    }
    midnight = resolver.resolve_game(commence_time=MIDNIGHT_COMMENCE, **midnight_kwargs)
    assert midnight == match_game_id(
        candidates,
        commence_time=MIDNIGHT_COMMENCE,
        home_team="Los Angeles Lakers",
        away_team="Miami Heat",
        season="2024-25",
    )
    assert midnight == 200
    assert resolver.game_tip_utc(200) == MIDNIGHT_TIP
    assert resolver.game_tip_utc(999) is None
    swapped = resolver.resolve_game(
        event_id="evt1",
        commence_time=TIP,
        home_team="New York Knicks",
        away_team="Boston Celtics",
        season="2024-25",
    )
    assert swapped == 300
