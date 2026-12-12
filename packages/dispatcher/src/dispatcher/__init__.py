"""Snapshot schedule dispatcher.

The Lambda handler lives in ``dispatcher.handler`` and does not import a
database driver. ``dispatcher.rds_sync`` is the Fargate-side copy into
``snapshot_runs``.
"""

__version__ = "0.1.0"
