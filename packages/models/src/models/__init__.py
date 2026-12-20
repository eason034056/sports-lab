"""Player-prop models, the registry, and the experiment ledger.

Predictions are one finite float per row. The prop line is not a feature.
"""

from models.artifacts import ArtifactIntegrityError, LocalArtifactStore, S3ArtifactStore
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
    get_model_version,
    list_model_versions,
    load_registered_model,
    promote_model_version,
    register_model,
    retire_model_version,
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
    "ArtifactIntegrityError",
    "CandidateSpec",
    "EvalPoint",
    "FoldScore",
    "HoldoutAlreadyEvaluatedError",
    "HoldoutResult",
    "LabeledRow",
    "LocalArtifactStore",
    "S3ArtifactStore",
    "SelectionResult",
    "VariantSpec",
    "build_labeled_rows",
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
    "promote_model_version",
    "record_experiment_run",
    "register_model",
    "retire_model_version",
    "run_holdout_evaluation",
    "run_walk_forward_selection",
    "save_model",
    "score_predictions",
]

__version__ = "0.1.0"
