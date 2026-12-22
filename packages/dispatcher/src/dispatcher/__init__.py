"""Snapshot schedule dispatcher.

The Lambda handler lives in ``dispatcher.handler`` and does not import a
database driver. ``dispatcher.rds_sync`` copies claim status into
``snapshot_runs``. ``dispatcher.snapshot_task`` is the Fargate command that
reads ``SNAPSHOT_BATCH`` and records live prop lines.
"""

__version__ = "0.1.0"
