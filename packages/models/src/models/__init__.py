"""Player-prop models, the registry, and the experiment ledger.

Predictions are one finite float per row. The prop line is not a feature.
"""

from models.artifacts import (
    ArtifactIntegrityError,
    FeatureVersionError,
    LocalArtifactStore,
    S3ArtifactStore,
)
from models.contract import (
    ALL_VARIANTS,
    BREAK_EVEN_HIT_RATE,
    MODEL_FAMILIES,
    CandidateSpec,
    EvalPoint,
    HoldoutAlreadyEvaluatedError,
    LabeledRow,
    VariantSpec,
)
from models.dataset import build_labeled_rows
from models.history import generate_historical_predictions
from models.ledger import (
    count_holdout_runs,
    get_experiment_run,
    list_experiment_runs,
    record_experiment_run,
)
from models.matrix import feature_columns
from models.metrics import score_predictions
from models.model import fit_model, load_model, save_model
from models.registry import (
    ApprovalRequiredError,
    add_metrics,
    get_model_version,
    list_model_versions,
    load_registered_model,
    promote_model_version,
    register_model,
    retire_model_version,
)
from models.retrain import (
    ComparisonReport,
    SwitchResult,
    WeeklyRetrainResult,
    comparison_email_text,
    locked_variant,
    rollback_live_model,
    run_weekly_retrain,
    switch_live_model,
)
from models.walkforward import (
    FoldScore,
    HoldoutResult,
    SelectionResult,
    choose_winner_index,
    run_holdout_evaluation,
    run_walk_forward_selection,
)

__all__ = [
    "ALL_VARIANTS",
    "BREAK_EVEN_HIT_RATE",
    "MODEL_FAMILIES",
    "ApprovalRequiredError",
    "ArtifactIntegrityError",
    "CandidateSpec",
    "ComparisonReport",
    "EvalPoint",
    "FeatureVersionError",
    "FoldScore",
    "HoldoutAlreadyEvaluatedError",
    "HoldoutResult",
    "LabeledRow",
    "LocalArtifactStore",
    "S3ArtifactStore",
    "SelectionResult",
    "SwitchResult",
    "VariantSpec",
    "WeeklyRetrainResult",
    "add_metrics",
    "build_labeled_rows",
    "comparison_email_text",
    "generate_historical_predictions",
    "choose_winner_index",
    "count_holdout_runs",
    "feature_columns",
    "fit_model",
    "get_experiment_run",
    "get_model_version",
    "list_experiment_runs",
    "list_model_versions",
    "load_model",
    "load_registered_model",
    "locked_variant",
    "promote_model_version",
    "record_experiment_run",
    "register_model",
    "retire_model_version",
    "rollback_live_model",
    "run_holdout_evaluation",
    "run_walk_forward_selection",
    "run_weekly_retrain",
    "save_model",
    "score_predictions",
    "switch_live_model",
]

__version__ = "0.1.0"
