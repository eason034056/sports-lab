"""Game matching for historical odds: tip window, Clippers alias, and tip clock.

Synthetic candidates and envelopes only. No archive files and no database dump.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from builders import bookmaker, envelope, market, ou, write_snapshot
from odds_history.importer import (
    GameCandidate,
    PlayerCandidate,
    import_snapshots,
    match_game_id,
    match_player_id,
    parse_snapshot,
)

COMMENCE = datetime(2024, 11, 13, 0, 10, tzinfo=UTC)
TIP_TEN_EARLY = COMMENCE - timedelta(minutes=10)
SEASON = "2024-25"


def _game(
    game_id: int,
    tip: datetime,
    *,
    home: str = "Boston Celtics",
    home_abbr: str = "BOS",
    away: str = "New York Knicks",
    away_abbr: str = "NYK",
) -> GameCandidate:
    return GameCandidate(game_id, tip, SEASON, home, home_abbr, away, away_abbr)


def _match(games: list[GameCandidate], *, home: str, away: str, commence: datetime = COMMENCE):
    return match_game_id(
        games,
        commence_time=commence,
        home_team=home,
        away_team=away,
        season=SEASON,
    )


class _GameListResolver:
    """Resolve through ``match_game_id`` and expose the stored tip for the PIT check."""

    def __init__(self, games: list[GameCandidate], players: dict[str, int]) -> None:
        self.games = games
        self.players = players

    def resolve_game(
        self,
        *,
        event_id: str,
        commence_time: datetime | None,
        home_team: str,
        away_team: str,
        season: str,
    ) -> int | None:
        del event_id
        return match_game_id(
            self.games,
            commence_time=commence_time,
            home_team=home_team,
            away_team=away_team,
            season=season,
        )

    def resolve_player(self, *, name: str, game_id: int | None) -> int | None:
        if game_id is None:
            return None
        return self.players.get(name)

    def game_tip_utc(self, game_id: int) -> datetime | None:
        for game in self.games:
            if game.game_id == game_id:
                return game.tip_utc
        return None


def test_tip_ten_minutes_before_commence_matches() -> None:
    """The usual archive offset is tip = commence_time minus 10 minutes."""
    game = _game(11, TIP_TEN_EARLY)
    assert _match([game], home="Boston Celtics", away="New York Knicks") == 11


def test_exact_tip_still_matches() -> None:
    """A stored tip equal to commence_time is still one game."""
    game = _game(12, COMMENCE)
    assert _match([game], home="Boston Celtics", away="NYK") == 12


def test_game_outside_the_tolerance_does_not_match() -> None:
    """A tip 16 minutes from commence_time is outside the bounded window."""
    too_early = _game(13, COMMENCE - timedelta(minutes=16))
    too_late = _game(14, COMMENCE + timedelta(minutes=20))
    assert _match([too_early], home="BOS", away="NYK") is None
    assert _match([too_late], home="BOS", away="NYK") is None


def test_tip_exactly_fifteen_minutes_from_commence_matches() -> None:
    """The 15-minute bound is inclusive in both directions."""
    early = _game(15, COMMENCE - timedelta(minutes=15))
    late = _game(16, COMMENCE + timedelta(minutes=15))
    assert _match([early], home="Boston Celtics", away="New York Knicks") == 15
    assert _match([late], home="Boston Celtics", away="New York Knicks") == 16


def test_tip_fifteen_minutes_and_one_second_away_does_not_match() -> None:
    """One second past the bound is outside the window."""
    early = _game(17, COMMENCE - timedelta(minutes=15, seconds=1))
    late = _game(18, COMMENCE + timedelta(minutes=15, seconds=1))
    assert _match([early], home="BOS", away="NYK") is None
    assert _match([late], home="BOS", away="NYK") is None


def test_two_candidates_inside_the_window_stay_unmatched() -> None:
    """Two same-pair games inside the window are ambiguous, so neither is chosen."""
    early = _game(21, TIP_TEN_EARLY)
    exact = _game(22, COMMENCE)
    assert _match([early, exact], home="Boston Celtics", away="New York Knicks") is None


def test_los_angeles_clippers_matches_la_clippers_at_home_and_away() -> None:
    """Odds files say Los Angeles Clippers. The teams table stores LA Clippers."""
    home_clippers = _game(
        31,
        COMMENCE,
        home="LA Clippers",
        home_abbr="LAC",
        away="Boston Celtics",
        away_abbr="BOS",
    )
    away_clippers = _game(
        32,
        TIP_TEN_EARLY,
        home="Boston Celtics",
        home_abbr="BOS",
        away="LA Clippers",
        away_abbr="LAC",
    )
    assert _match([home_clippers], home="Los Angeles Clippers", away="Boston Celtics") == 31
    assert _match([away_clippers], home="Boston Celtics", away="Los Angeles Clippers") == 32
    assert _match([home_clippers], home="LA Clippers", away="BOS") == 31


def test_other_team_names_are_unchanged() -> None:
    """Only the Clippers alias is added. Lakers and Celtics still need their stored names."""
    lakers = _game(
        41,
        COMMENCE,
        home="Los Angeles Lakers",
        home_abbr="LAL",
        away="Boston Celtics",
        away_abbr="BOS",
    )
    assert _match([lakers], home="Los Angeles Lakers", away="Boston Celtics") == 41
    assert _match([lakers], home="LAL", away="BOS") == 41
    assert _match([lakers], home="LA Lakers", away="Boston Celtics") is None
    assert (
        match_player_id(
            [PlayerCandidate(11, "PJ Washington", "PJ", "Washington")],
            "P.J. Washington",
        )
        == 11
    )


def test_swapped_home_and_away_does_not_match() -> None:
    """Home and away stay directional, including when the tip is 10 minutes early."""
    game = _game(51, TIP_TEN_EARLY)
    assert _match([game], home="New York Knicks", away="Boston Celtics") is None
    clippers = _game(
        52,
        COMMENCE,
        home="LA Clippers",
        home_abbr="LAC",
        away="Boston Celtics",
        away_abbr="BOS",
    )
    assert _match([clippers], home="Boston Celtics", away="Los Angeles Clippers") is None


def test_post_tip_snapshot_is_not_treated_as_pregame(tmp_path) -> None:
    """A clock after the stored tip is not a pre-game row, even if commence_time is later.

    ``available_at`` and ``observed_at`` stay the snapshot timestamp. The snapshot
    point stays the file label. Matching a tip 10 minutes before commence_time
    must not import a snapshot taken after that tip.
    """
    tip = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
    commence = datetime(2024, 11, 13, 0, 10, tzinfo=UTC)
    pre_tip = "2024-11-12T23:50:00Z"
    post_tip = "2024-11-13T00:05:00Z"
    game = _game(61, tip)
    resolver = _GameListResolver([game], {"Jayson Tatum": 10})

    pre_payload = envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
            )
        ],
        event_id="evt-pre",
        timestamp=pre_tip,
        commence_time="2024-11-13T00:10:00Z",
    )
    post_payload = envelope(
        [
            bookmaker(
                "draftkings",
                "DraftKings",
                [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
            )
        ],
        event_id="evt-post",
        timestamp=post_tip,
        commence_time="2024-11-13T00:10:00Z",
        point="1h",
    )
    parsed_post = parse_snapshot(post_payload, source="evt-post/T-1h.json")
    assert parsed_post.available_at == datetime(2024, 11, 13, 0, 5, tzinfo=UTC)
    assert parsed_post.observations[0].available_at == parsed_post.available_at
    assert parsed_post.observations[0].observed_at == parsed_post.available_at
    assert parsed_post.snapshot_point == "1h"
    assert parsed_post.available_at > tip
    assert parsed_post.available_at <= commence

    write_snapshot(tmp_path, pre_payload, season=SEASON, event_id="evt-pre", filename="T-12h.json")
    write_snapshot(tmp_path, post_payload, season=SEASON, event_id="evt-post", filename="T-1h.json")
    batch = import_snapshots(tmp_path, resolver)

    pre_rows = [row for row in batch.observations if row.event_id == "evt-pre"]
    post_rows = [row for row in batch.observations if row.event_id == "evt-post"]
    assert pre_rows
    assert all(row.game_id == 61 for row in pre_rows)
    assert all(row.available_at < tip for row in pre_rows)
    mapped_post = [row for row in post_rows if row.game_id is not None]
    assert mapped_post == []
    assert all(
        snapshot.game_id is None for snapshot in batch.snapshots if snapshot.event_id == "evt-post"
    )
