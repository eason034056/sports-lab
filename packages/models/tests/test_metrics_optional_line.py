"""MAE can score a row whose betting line is missing."""

from __future__ import annotations

from models import score_predictions
from rows import labeled_row, zero_features


def test_missing_line_counts_in_mae_and_not_in_hit_rate() -> None:
    rows = (
        labeled_row(game_id=1, actual=12.0, line=10.0, features=zero_features(11.0)),
        labeled_row(game_id=2, actual=14.0, line=None, features=zero_features(10.0)),
    )
    metrics = score_predictions(rows, (11.0, 12.0))
    assert metrics["n"] == 2
    assert metrics["mae"] == 1.5
    assert metrics["n_decided"] == 1
    assert metrics["hit_rate"] == 1.0
