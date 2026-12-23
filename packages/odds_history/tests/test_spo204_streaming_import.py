"""SPO-204: streaming import and bulk insert into append-only odds_raw.

These tests describe the bounded-batch importer. They fail on the loader that
materializes every snapshot and inserts one row per observation.
"""

from __future__ import annotations

import gc
import importlib.util
import uuid
import weakref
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
BATCH_FILES = 4
FILE_COUNT = 12


def _db_helpers():
    path = Path(__file__).resolve().parents[2] / "db" / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("sports_lab_db_conftest_spo204", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("db test helpers are missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def odds_conn() -> Iterator[object]:
    helpers = _db_helpers()
    admin = helpers._admin_url()
    name = f"spo204_{uuid.uuid4().hex[:8]}"
    url = helpers._create_database(admin, name)
    helpers.upgrade(url)
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    helpers._drop_database(admin, name)


def _seed(conn: object, *, extra_game: bool = False) -> None:
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP, season="2024-25")
    if extra_game:
        insert_game(conn, 200, TIP + timedelta(hours=3), season="2024-25")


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
    )


def _write_many(root: Path, count: int) -> None:
    for index in range(count):
        event_id = f"evt{index:03d}"
        stamp = (SEEN + timedelta(seconds=index)).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_snapshot(
            root,
            _points_payload(event_id=event_id, timestamp=stamp),
            season="2024-25",
            event_id=event_id,
            filename="T-12h.json",
        )


def _resolver_for(count: int) -> MapResolver:
    return MapResolver({f"evt{index:03d}": 100 for index in range(count)}, {"Jayson Tatum": 10})


def _observation(
    *,
    game_id: int | None = 100,
    player_id: int | None = 10,
    over: int | None = -110,
    under: int | None = -110,
    line: str = "25.5",
    vendor: str = "DraftKings",
    seen: datetime = SEEN,
) -> Any:
    from odds_history.importer import PropLineObservation

    return PropLineObservation(
        season="2024-25",
        event_id="evt1",
        snapshot_point="12h",
        market="pts",
        vendor=vendor,
        vendor_key=vendor.casefold(),
        player_name="Jayson Tatum",
        line=Decimal(line),
        over_odds=over,
        under_odds=under,
        available_at=seen,
        observed_at=seen,
        bdl_overlap=True,
        game_id=game_id,
        player_id=player_id,
        commence_time=TIP,
    )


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
        return []

    def fetchone(self) -> None:
        return None


class _RecordingConn:
    """psycopg stand-in that records SQL, COPY, and per-row INSERT traffic."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.copy_statements: list[str] = []
        self.copied_rows: list[tuple[object, ...]] = []
        self.copied_bytes: list[object] = []
        self.rowcount = 0

    def execute(self, sql: object, params: object = None) -> SimpleNamespace:
        text = str(sql)
        self.statements.append(text)
        upper = text.upper()
        if "INSERT INTO" in upper and "ODDS_RAW" in upper and "VALUES" in upper:
            self.rowcount = 1
        elif "INSERT INTO" in upper and "ODDS_RAW" in upper:
            self.rowcount = len(self.copied_rows)
        else:
            self.rowcount = 0
        return SimpleNamespace(rowcount=self.rowcount)

    def cursor(self, *_args: object, **_kwargs: object) -> _RecordingCursor:
        return _RecordingCursor(self)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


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
        self._owner._note(sql)
        return self._inner.execute(sql, params)

    def copy(self, sql: object) -> Any:
        self._owner.copy_statements.append(str(sql))
        self._owner._note(sql)
        return self._inner.copy(sql)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _CountingConn:
    """Wrap a live connection and count single-row odds_raw INSERT statements."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.statements: list[str] = []
        self.copy_statements: list[str] = []
        self.single_row_inserts = 0

    def _note(self, sql: object) -> None:
        text = str(sql)
        self.statements.append(text)
        compact = " ".join(text.split()).upper()
        if "INSERT INTO ODDS_RAW" in compact and "VALUES" in compact:
            self.single_row_inserts += 1
        if compact.startswith("COPY ") or " COPY " in f" {compact}":
            self.copy_statements.append(text)

    def execute(self, sql: object, params: object = None, **kwargs: object) -> Any:
        self._note(sql)
        return self._inner.execute(sql, params, **kwargs)

    def cursor(self, *args: object, **kwargs: object) -> _CountingCursor:
        return _CountingCursor(self, self._inner.cursor(*args, **kwargs))

    def transaction(self) -> Any:
        return self._inner.transaction()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def test_insert_observations_does_not_issue_one_insert_per_row() -> None:
    """Eight mapped rows must not become eight INSERT ... VALUES round trips."""
    from odds_history.importer import insert_observations

    conn = _RecordingConn()
    rows = [_observation(line=str(20.5 + index)) for index in range(8)]
    result = insert_observations(conn, rows)
    single_row = [
        sql
        for sql in conn.statements
        if "INSERT INTO" in sql.upper() and "ODDS_RAW" in sql.upper() and "VALUES" in sql.upper()
    ]
    assert len(single_row) < 8
    assert result.inserted + result.already_stored == 8
    assert result.skipped_unmapped == 0


def test_insert_observations_copies_into_temp_staging_then_inserts_odds_raw() -> None:
    """The bulk path is COPY into a temp table, then INSERT ... SELECT ... ON CONFLICT."""
    from odds_history.importer import insert_observations

    conn = _RecordingConn()
    insert_observations(conn, [_observation(), _observation(line="26.5")])
    joined = "\n".join(conn.statements).upper()
    assert conn.copy_statements, "expected COPY into a staging table"
    assert any("TEMP" in sql.upper() or "TEMPORARY" in sql.upper() for sql in conn.statements)
    assert "INSERT INTO" in joined and "ODDS_RAW" in joined
    assert "SELECT" in joined
    assert "ON CONFLICT" in joined
    assert "DO NOTHING" in joined
    assert "GAME_ID, PLAYER_ID, MARKET, VENDOR, LINE, OBSERVED_AT" in joined.replace("\n", " ")
    assert "DO UPDATE" not in joined
    assert "DELETE FROM ODDS_RAW" not in joined
    assert "UPDATE ODDS_RAW" not in joined


def test_insert_observations_empty_batch_writes_nothing() -> None:
    from odds_history.importer import InsertResult, insert_observations

    conn = _RecordingConn()
    result = insert_observations(conn, [])
    assert result == InsertResult(inserted=0, already_stored=0, skipped_unmapped=0)
    assert conn.copied_rows == []
    assert not any(
        "INSERT INTO" in sql.upper() and "ODDS_RAW" in sql.upper() for sql in conn.statements
    )


def test_insert_observations_counts_unmapped_rows_without_writing_them() -> None:
    from odds_history.importer import insert_observations

    conn = _RecordingConn()
    rows = [
        _observation(),
        _observation(game_id=None, line="26.5"),
        _observation(player_id=None, line="27.5"),
        _observation(game_id=None, player_id=None, line="28.5"),
    ]
    result = insert_observations(conn, rows)
    assert result.skipped_unmapped == 3
    assert result.inserted + result.already_stored == 1


def test_run_import_inserts_every_file_when_batch_size_is_small(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A small file batch still appends every mapped observation."""
    from odds_history import importer

    _seed(odds_conn)
    _write_many(tmp_path, FILE_COUNT)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", BATCH_FILES, raising=False)
    result = importer.run_import(tmp_path, odds_conn, resolver=_resolver_for(FILE_COUNT))
    assert result.insert.inserted == FILE_COUNT
    stored = odds_conn.execute("SELECT count(*) AS n FROM odds_raw").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == FILE_COUNT


def test_run_import_does_not_retain_every_parsed_snapshot(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The returned run must not keep every snapshot from a multi-batch prefix."""
    from odds_history import importer

    _seed(odds_conn)
    _write_many(tmp_path, FILE_COUNT)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", BATCH_FILES, raising=False)
    result = importer.run_import(tmp_path, odds_conn, resolver=_resolver_for(FILE_COUNT))
    assert len(result.batch.snapshots) <= BATCH_FILES
    assert len(result.batch.observations) <= BATCH_FILES


def test_run_import_peak_live_snapshots_stay_within_one_batch(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The importer must not hold every parsed snapshot until the prefix is done."""
    from odds_history import importer

    _seed(odds_conn)
    _write_many(tmp_path, FILE_COUNT)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", BATCH_FILES, raising=False)

    refs: list[weakref.ref[object]] = []
    peak = {"value": 0}
    original = importer.parse_snapshot

    def _track(payload: object, *, source: str = "") -> object:
        snapshot = original(payload, source=source)
        refs.append(weakref.ref(snapshot))
        gc.collect()
        alive = sum(1 for ref in refs if ref() is not None)
        peak["value"] = max(peak["value"], alive)
        return snapshot

    monkeypatch.setattr(importer, "parse_snapshot", _track)
    importer.run_import(tmp_path, odds_conn, resolver=_resolver_for(FILE_COUNT))
    assert len(refs) == FILE_COUNT
    assert peak["value"] <= BATCH_FILES


def test_two_sided_price_beats_one_sided_across_file_batches(
    odds_conn: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later two-sided quote still wins when the one-sided quote was in an earlier batch."""
    from odds_history import importer

    _seed(odds_conn)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", 1, raising=False)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-a", timestamp="2024-11-12T11:57:20Z", over=-110, under=None),
        season="2024-25",
        event_id="evt-a",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt-b", timestamp="2024-11-12T11:57:20Z", over=-105, under=-115),
        season="2024-25",
        event_id="evt-b",
        filename="T-12h.json",
    )
    result = importer.run_import(
        tmp_path,
        odds_conn,
        resolver=MapResolver({"evt-a": 100, "evt-b": 100}, {"Jayson Tatum": 10}),
    )
    row = odds_conn.execute(  # type: ignore[attr-defined]
        """
        SELECT over_odds, under_odds FROM odds_raw
        WHERE game_id = 100 AND player_id = 10 AND market = 'pts' AND vendor = 'DraftKings'
        """
    ).fetchone()
    assert row["over_odds"] == -105
    assert row["under_odds"] == -115
    assert result.insert.inserted == 1
    assert result.insert.already_stored == 0


def test_bulk_insert_uses_copy_on_postgres_and_counts_conflicts(
    odds_conn: object, tmp_path: Path
) -> None:
    from odds_history.importer import run_import

    _seed(odds_conn)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt1", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "fanduel",
                    "FanDuel",
                    [market("player_rebounds", ou("Jayson Tatum", 9.5, -110, -110))],
                )
            ],
            event_id="evt1",
            timestamp="2024-11-12T11:57:21Z",
            point="6h",
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-6h.json",
    )
    counted = _CountingConn(odds_conn)
    first = run_import(
        tmp_path,
        counted,
        resolver=MapResolver({"evt1": 100}, {"Jayson Tatum": 10}),
    )
    assert first.insert.inserted == 2
    assert first.insert.already_stored == 0
    assert first.insert.skipped_unmapped == 0
    assert counted.single_row_inserts == 0
    assert counted.copy_statements
    joined = "\n".join(counted.statements).upper()
    assert "ON CONFLICT" in joined
    assert "DO NOTHING" in joined
    assert "UPDATE ODDS_RAW" not in joined
    assert "DELETE FROM ODDS_RAW" not in joined

    counted_again = _CountingConn(odds_conn)
    second = run_import(
        tmp_path,
        counted_again,
        resolver=MapResolver({"evt1": 100}, {"Jayson Tatum": 10}),
    )
    assert second.insert.inserted == 0
    assert second.insert.already_stored == 2
    stored = odds_conn.execute(  # type: ignore[attr-defined]
        "SELECT over_odds FROM odds_raw WHERE vendor = 'DraftKings'"
    ).fetchone()
    assert stored["over_odds"] == -110


def test_run_import_reports_unmapped_already_stored_and_medians(
    odds_conn: object, tmp_path: Path
) -> None:
    from odds_history.importer import run_import
    from odds_history.median_builder import load_historical_medians

    _seed(odds_conn, extra_game=True)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="known", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="known",
        filename="T-12h.json",
    )
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "fanduel",
                    "FanDuel",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ],
            event_id="known",
            timestamp="2024-11-12T17:57:20Z",
            point="6h",
        ),
        season="2024-25",
        event_id="known",
        filename="T-6h.json",
    )
    write_snapshot(
        tmp_path,
        _points_payload(
            event_id="missing",
            timestamp="2024-11-12T10:00:00Z",
            player="Rookie X",
        ),
        season="2024-25",
        event_id="missing",
        filename="T-12h.json",
    )
    resolver = MapResolver({"known": 100}, {"Jayson Tatum": 10})
    first = run_import(tmp_path, odds_conn, resolver=resolver)
    assert first.insert.inserted == 2
    assert first.insert.skipped_unmapped == 1
    assert first.insert.already_stored == 0
    assert first.medians_stored >= 1
    medians = load_historical_medians(odds_conn)
    assert {row.game_id for row in medians} == {100}
    assert all(row.game_id != 200 for row in medians)

    second = run_import(tmp_path, odds_conn, resolver=resolver)
    assert second.insert.inserted == 0
    assert second.insert.already_stored == 2
    assert second.insert.skipped_unmapped == 1
    assert second.medians_stored >= 1


def test_run_import_logs_progress_for_each_batch(
    odds_conn: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from odds_history import importer

    _seed(odds_conn)
    _write_many(tmp_path, FILE_COUNT)
    monkeypatch.setattr(importer, "IMPORT_FILE_BATCH_SIZE", BATCH_FILES, raising=False)
    importer.run_import(tmp_path, odds_conn, resolver=_resolver_for(FILE_COUNT))
    out = capsys.readouterr().out.lower()
    assert "batch" in out
    assert str(FILE_COUNT) in out or "file" in out


def test_import_cli_dry_run_still_prints_counts_without_postgres(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import psycopg
    from odds_history.cli import main

    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt1", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("dry run must not open Postgres")

    monkeypatch.setattr(psycopg, "connect", boom)
    code = main(["import", "--source", str(tmp_path), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "snapshots: 1" in out
    assert "observations: 1" in out


def test_import_cli_prints_insert_counts_after_a_real_run(
    odds_conn: object,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psycopg
    from odds_history.cli import main

    _seed(odds_conn)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt1", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )

    class _KeepOpen:
        def __init__(self, inner: object) -> None:
            self._inner = inner

        def __enter__(self) -> object:
            return self._inner

        def __exit__(self, *_args: object) -> None:
            return None

        def __getattr__(self, name: str) -> object:
            return getattr(self._inner, name)

    monkeypatch.setattr(psycopg, "connect", lambda *_args, **_kwargs: _KeepOpen(odds_conn))
    code = main(["import", "--source", str(tmp_path), "--database-url", "postgresql://unused"])
    out = capsys.readouterr().out
    assert code == 0
    assert "snapshots: 1" in out
    assert "observations: 1" in out
    assert "inserted: 1" in out
    assert "already stored: 0" in out
    assert "medians stored:" in out


def test_append_only_triggers_reject_updates_after_bulk_import(
    odds_conn: object, tmp_path: Path
) -> None:
    from odds_history.importer import run_import

    _seed(odds_conn)
    write_snapshot(
        tmp_path,
        _points_payload(event_id="evt1", timestamp="2024-11-12T11:57:20Z"),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    run_import(
        tmp_path,
        odds_conn,
        resolver=MapResolver({"evt1": 100}, {"Jayson Tatum": 10}),
    )
    with pytest.raises(Exception, match="append-only"):
        odds_conn.execute("UPDATE odds_raw SET over_odds = -120")  # type: ignore[attr-defined]
    odds_conn.rollback()  # type: ignore[attr-defined]
