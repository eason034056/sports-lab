"""Batched roster cutoffs match the per-cutoff builder and stay point-in-time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from features import build_roster_features, build_roster_features_for_cutoffs
from features.builder import _Archive
from features.contract import FEATURE_NAMES

TIP_A = datetime(2025, 11, 10, 0, 0, tzinfo=UTC)
TIP_B = datetime(2025, 11, 12, 0, 0, tzinfo=UTC)
TIP_C = datetime(2025, 11, 14, 0, 0, tzinfo=UTC)
PRIOR = datetime(2025, 11, 1, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2025, 10, 20, 0, 0, tzinfo=UTC)
LATE_BOX = TIP_A - timedelta(hours=4)
LATE_REPORT = TIP_B - timedelta(hours=8)
LATE_GAME_STAMP = TIP_C - timedelta(hours=2)


def _insert_game(conn: object, game_id: int, tip: datetime, stamp: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, '2025-26', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (game_id, tip, stamp),
    )


def _insert_box(
    conn: object,
    game_id: int,
    player_id: int,
    pts: float,
    stamp: datetime,
    minutes: float = 30.0,
) -> None:
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = %s",
        (game_id,),
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (%s, %s, %s, true, %s, %s, 4, 3, 1, 1, 0, %s,
            (SELECT team_id FROM players WHERE player_id = %s))
        """,
        (game_id, player_id, game_date, minutes, pts, stamp, player_id),
    )


def _insert_median(
    conn: object, game_id: int, player_id: int, snapshot_point: str, stamp: datetime
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            %s, %s, 'pts', %s, (SELECT tip_utc FROM games WHERE game_id = %s),
            19.5, 1, 1, ARRAY['book_a'], %s
        )
        """,
        (game_id, player_id, snapshot_point, game_id, stamp),
    )


def _seed(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away'), (3, 'OUT', 'Outside')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES
            (10, 'Home', 'Star', 'Home Star', 1),
            (11, 'Away', 'Star', 'Away Star', 2),
            (12, 'Home', 'Mate', 'Home Mate', 1),
            (13, 'Away', 'Mate', 'Away Mate', 2),
            (99, 'Free', 'Agent', 'Free Agent', 3)
        """
    )
    _insert_game(conn, 1, PRIOR, VISIBLE)
    _insert_game(conn, 2, TIP_A, VISIBLE)
    _insert_game(conn, 3, TIP_B, VISIBLE)
    _insert_game(conn, 4, TIP_C, VISIBLE)
    for player_id, pts in ((10, 10.0), (11, 8.0), (12, 6.0), (13, 4.0)):
        _insert_box(conn, 1, player_id, pts, PRIOR)
    for player_id, pts in ((10, 20.0), (11, 12.0), (12, 7.0), (13, 5.0)):
        _insert_box(conn, 2, player_id, pts, TIP_A)
    # The prior box for player 10 is rewritten and restamped between the 12h
    # and 1h cutoffs of game 2. The 12h cutoff must not see that box at all.
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE player_game_stats
        SET pts = 99, available_at = %s
        WHERE game_id = 1 AND player_id = 10
        """,
        (LATE_BOX,),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES
            ('https://example.test/early.pdf', %s, %s, 'early.pdf', 'ok'),
            ('https://example.test/late.pdf', %s, %s, 'late.pdf', 'ok')
        """,
        (VISIBLE, "aa" * 32, LATE_REPORT, "bb" * 32),
    )
    early_id, late_id = [
        row["report_id"]
        for row in conn.execute(  # type: ignore[attr-defined]
            "SELECT report_id FROM injury_reports ORDER BY published_at_et, report_id"
        ).fetchall()
    ]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES
            (%s, 1, 'Home Mate', 12, 'Out', 'rest', 'exact'),
            (%s, 1, 'Home Star', 10, 'Available', 'listed', 'exact'),
            (%s, 1, 'Home Star', 10, 'Out', 'ankle', 'exact')
        """,
        (early_id, early_id, late_id),
    )
    # A later game and box that must stay invisible to earlier cutoffs.
    _insert_game(conn, 50, TIP_A - timedelta(days=1), LATE_GAME_STAMP)
    _insert_box(conn, 50, 10, 80.0, LATE_GAME_STAMP)


def _cutoffs() -> tuple[tuple[int, datetime, str], ...]:
    return (
        (2, TIP_A - timedelta(hours=12), "12h"),
        (2, TIP_A - timedelta(hours=1), "1h"),
        (3, TIP_B - timedelta(hours=12), "12h"),
        (3, TIP_B - timedelta(hours=3), "3h"),
        (4, TIP_C - timedelta(hours=6), "6h"),
        (4, TIP_C - timedelta(hours=1), "1h"),
    )


def _row_key(row: object) -> tuple:
    return (
        row.tip_utc,  # type: ignore[attr-defined]
        row.game_id,  # type: ignore[attr-defined]
        row.as_of,  # type: ignore[attr-defined]
        row.snapshot_point,  # type: ignore[attr-defined]
        row.player_id,  # type: ignore[attr-defined]
        row.market,  # type: ignore[attr-defined]
    )


def _per_cutoff_rows(
    conn: object,
    cutoffs: tuple[tuple[int, datetime, str], ...],
    *,
    markets: tuple[str, ...] = ("pts", "reb"),
    extras: dict[int, tuple[int, ...]] | None = None,
) -> tuple:
    extras = extras or {}
    rows = []
    for game_id, as_of, snapshot_point in cutoffs:
        rows.extend(
            build_roster_features(
                conn,
                game_id,
                as_of,
                snapshot_point,
                markets=markets,
                extra_player_ids=extras.get(game_id, ()),
            )
        )
    rows.sort(key=_row_key)
    return tuple(rows)


def _packed(rows: tuple) -> list[tuple]:
    packed = []
    for row in rows:
        packed.append(
            (
                row.game_id,
                row.player_id,
                row.team_id,
                row.opponent_team_id,
                row.market,
                row.snapshot_point,
                row.tip_utc,
                row.as_of,
                tuple(row.features[name] for name in FEATURE_NAMES),
            )
        )
    return packed


class _VisitLog(list):
    """Count how many times a batched build walks archive rows."""

    def __init__(self, rows: list) -> None:
        super().__init__(rows)
        self.visits = 0

    def __iter__(self):
        for row in super().__iter__():
            self.visits += 1
            yield row

    def __getitem__(self, index):
        item = super().__getitem__(index)
        if isinstance(index, slice):
            self.visits += len(item)
        else:
            self.visits += 1
        return item


class _CountedRow(dict):
    """Count how many times a batched build reads one archive row."""

    def __init__(self, row: dict) -> None:
        super().__init__(row)
        self.reads = 0

    def __getitem__(self, name):
        self.reads += 1
        return super().__getitem__(name)


def _median_reads(
    conn: object, monkeypatch, cutoffs: tuple[tuple[int, datetime, str], ...], game_id: int
) -> int:
    """Build the cutoffs and return how often the medians of one game were read."""
    medians: list[_CountedRow] = []
    original = _Archive.load

    def wrapped(connection: object) -> _Archive:
        archive = original(connection)
        medians.extend(_CountedRow(row) for row in archive.odds)
        archive.odds = list(medians)
        return archive

    with monkeypatch.context() as patch:
        patch.setattr(_Archive, "load", wrapped)
        assert build_roster_features_for_cutoffs(conn, cutoffs, markets=("pts",))
    return sum(row.reads for row in medians if row.get("game_id") == game_id)


def test_batched_features_equal_per_cutoff_builder(conn: object) -> None:
    _seed(conn)
    cutoffs = _cutoffs()
    extras = {2: (99,), 3: (99,), 4: (99,)}
    expected = _per_cutoff_rows(conn, cutoffs, extras=extras)
    batched = build_roster_features_for_cutoffs(
        conn,
        cutoffs,
        markets=("pts", "reb"),
        extra_player_ids_by_game=extras,
    )
    assert _packed(batched) == _packed(expected)
    assert [_row_key(row) for row in batched] == [_row_key(row) for row in expected]


def test_batched_cutoffs_keep_later_rows_invisible(conn: object) -> None:
    _seed(conn)
    cutoffs = _cutoffs()
    batched = build_roster_features_for_cutoffs(conn, cutoffs, markets=("pts",))
    early = [
        row
        for row in batched
        if row.game_id == 2 and row.snapshot_point == "12h" and row.player_id == 10
    ]
    late = [
        row
        for row in batched
        if row.game_id == 2 and row.snapshot_point == "1h" and row.player_id == 10
    ]
    assert len(early) == 1
    assert len(late) == 1
    # Player 10's only prior box is restamped after the 12h cutoff, so that
    # cutoff stays cold. The early report still lists player 10, so the player
    # remains a candidate. The later stamped game 50 must stay hidden, and the
    # late injury report must stay hidden there too.
    assert early[0].features["player_games_played"] == 0.0
    assert early[0].features["player_target_mean_5"] == 0.0
    assert early[0].features["player_injury_out"] == 0.0
    assert early[0].features["team_teammates_out"] == 1.0
    assert late[0].features["player_games_played"] == 1.0
    assert late[0].features["player_target_mean_5"] == 99.0
    per_cutoff_early = build_roster_features(
        conn, 2, TIP_A - timedelta(hours=12), "12h", markets=("pts",)
    )
    per_cutoff_late = build_roster_features(
        conn, 2, TIP_A - timedelta(hours=1), "1h", markets=("pts",)
    )
    early_ref = [row for row in per_cutoff_early if row.player_id == 10][0]
    late_ref = [row for row in per_cutoff_late if row.player_id == 10][0]
    assert dict(early[0].features) == dict(early_ref.features)
    assert dict(late[0].features) == dict(late_ref.features)
    after_report = [
        row
        for row in batched
        if row.game_id == 3 and row.snapshot_point == "3h" and row.player_id == 10
    ][0]
    assert after_report.features["player_injury_out"] == 1.0
    assert after_report.as_of > LATE_REPORT
    hidden_game = [
        row
        for row in batched
        if row.game_id == 4 and row.snapshot_point == "6h" and row.player_id == 10
    ][0]
    # Game 50 tips before game 4, but it is stamped after the 6h cutoff of game 4.
    assert hidden_game.as_of < LATE_GAME_STAMP
    assert hidden_game.features["player_games_played"] == 2.0
    visible_later = build_roster_features(conn, 4, LATE_GAME_STAMP, "6h", markets=("pts",))
    seen = [row for row in visible_later if row.player_id == 10][0]
    assert seen.features["player_games_played"] == 3.0
    assert seen.features["player_target_mean_5"] != hidden_game.features["player_target_mean_5"]


def test_batched_cutoffs_do_not_rescan_archive_rows_per_cutoff(conn: object, monkeypatch) -> None:
    _seed(conn)
    cutoffs = _cutoffs()
    loaded: dict[str, _VisitLog] = {}
    original = _Archive.load

    def wrapped(connection: object) -> _Archive:
        archive = original(connection)
        games = _VisitLog(list(archive.games))
        stats = _VisitLog(list(archive.stats))
        archive.games = games
        archive.stats = stats
        loaded["games"] = games
        loaded["stats"] = stats
        return archive

    monkeypatch.setattr(_Archive, "load", wrapped)
    rows = build_roster_features_for_cutoffs(conn, cutoffs, markets=("pts",))
    assert rows
    games = loaded["games"]
    stats = loaded["stats"]
    assert games.visits <= len(games) * 2
    assert stats.visits <= len(stats) * 2
    assert games.visits < len(games) * len(cutoffs)
    assert stats.visits < len(stats) * len(cutoffs)


def test_batched_medians_add_the_same_players_as_the_per_cutoff_builder(conn: object) -> None:
    _seed(conn)
    # Player 99 is on neither club and has no box, so only a median adds them.
    _insert_median(conn, 2, 99, "12h", TIP_A - timedelta(hours=12))
    _insert_median(conn, 2, 99, "1h", TIP_A - timedelta(hours=1))
    # Posted before game 2 tips and still needed after it.
    _insert_median(conn, 3, 99, "12h", TIP_A - timedelta(hours=2))
    # Posted after the 3h cutoff of game 3.
    _insert_median(conn, 3, 99, "3h", TIP_B - timedelta(hours=2))
    _insert_median(conn, 4, 99, "1h", TIP_C - timedelta(hours=1))
    # Game 50 becomes visible only after its own tip.
    _insert_median(conn, 50, 99, "12h", VISIBLE)
    at_tip = (2, TIP_A, "1h")
    cutoffs = (*_cutoffs(), at_tip)
    batched = build_roster_features_for_cutoffs(conn, cutoffs, markets=("pts", "reb"))
    assert _packed(batched) == _packed(_per_cutoff_rows(conn, cutoffs))
    lined = {(row.game_id, row.as_of) for row in batched if row.player_id == 99}
    assert lined == {
        (2, TIP_A - timedelta(hours=12)),
        (2, TIP_A - timedelta(hours=1)),
        (3, TIP_B - timedelta(hours=12)),
        (4, TIP_C - timedelta(hours=1)),
    }


def test_medians_of_a_started_game_are_not_read_again(conn: object, monkeypatch) -> None:
    _seed(conn)
    for player_id in (10, 11, 12, 13):
        _insert_median(conn, 2, player_id, "12h", TIP_A - timedelta(hours=12))
    cutoffs = _cutoffs()
    first_after_tip = _median_reads(conn, monkeypatch, cutoffs[:3], game_id=2)
    three_more = _median_reads(conn, monkeypatch, cutoffs, game_id=2)
    assert first_after_tip > 0
    assert three_more == first_after_tip
