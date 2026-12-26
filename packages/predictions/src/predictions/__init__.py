"""Point-in-time predictions for the four snapshot lead times.

Each stored value is one finite float. ``line`` and ``edge`` are NULL
together when no median was visible at the scheduled instant. Gate
decisions stay in ``market_gate``. There is no probability of over.
"""

from predictions.writer import NoLiveModelError, write_snapshot_predictions

__all__ = [
    "NoLiveModelError",
    "write_snapshot_predictions",
]

__version__ = "0.1.0"
