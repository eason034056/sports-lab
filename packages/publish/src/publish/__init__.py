"""Publish active snapshot predictions as static public JSON."""

from publish.publish import DataCheckError, publish_predictions

__all__ = [
    "DataCheckError",
    "publish_predictions",
]

__version__ = "0.1.0"
