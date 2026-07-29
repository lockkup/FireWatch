"""Deterministic offline binary-classification training/evaluation
mechanics (Phase 5.2A -- Offline Binary AI Training and Evaluation
Pipeline Foundation).

Grouped train/test split (by hotspot_id), preprocessing, model
configuration, and metric computation only -- no database access, no
file I/O, no CSV parsing (see app/ai/training_contract.py for dataset
validation), and no artifact writing (see app/ai/model_artifact.py).
Every column used as a model input comes only from
training_contract.FEATURE_COLUMNS; this module never reads a risk
score, risk level, alert-lifecycle field, verification note, or user
identity.
"""

from dataclasses import dataclass

import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from app.ai.training_contract import (
    BOOLEAN_INDICES,
    CATEGORICAL_INDICES,
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    NUMERIC_INDICES,
    ValidatedDataset,
)

SPLIT_STRATEGY = "grouped_shuffle_split_by_hotspot_id"
RANDOM_STATE = 42


class UnsafeSplitError(Exception):
    """Raised when a deterministic grouped split cannot preserve both
    classes in both the training and test sets. Never falls back to a
    row-level random split -- the caller must abort instead of writing
    an artifact (Phase 5.2A section K)."""


@dataclass(frozen=True)
class GroupedSplit:
    """Row indices only -- never a copy of the underlying rows."""

    train_indices: np.ndarray
    test_indices: np.ndarray


def _has_both_labels(labels: np.ndarray) -> bool:
    unique = set(labels.tolist())
    return LABEL_POSITIVE in unique and LABEL_NEGATIVE in unique


def grouped_train_test_split(
    dataset: ValidatedDataset, *, test_size: float = 0.20, random_state: int = RANDOM_STATE
) -> GroupedSplit:
    """One deterministic GroupShuffleSplit attempt keyed on
    dataset.hotspot_ids -- the same hotspot_id can never appear in both
    the returned train_indices and test_indices, by construction of
    GroupShuffleSplit itself. Raises UnsafeSplitError if that single
    attempt does not leave both classes present in both resulting sets
    -- never retried, never silently downgraded to a row-level random
    split (Phase 5.2A section K)."""
    if not 0.0 < test_size < 1.0:
        raise ValueError("test_size must be between 0 and 1 (exclusive)")

    splitter = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=random_state)
    train_indices, test_indices = next(
        splitter.split(dataset.feature_matrix, dataset.labels, groups=dataset.hotspot_ids)
    )

    train_labels = dataset.labels[train_indices]
    test_labels = dataset.labels[test_indices]
    if not (_has_both_labels(train_labels) and _has_both_labels(test_labels)):
        raise UnsafeSplitError(
            "the deterministic grouped split did not preserve both classes "
            "in both the training and test sets"
        )

    return GroupedSplit(train_indices=train_indices, test_indices=test_indices)


def build_preprocessing_pipeline() -> ColumnTransformer:
    """Built entirely from scikit-learn built-in estimators -- no custom
    transformer class exists anywhere in this module, so none is ever
    serialized into the joblib artifact (Phase 5.2A section H). Fitted
    only on whatever data the caller passes to .fit() -- callers must
    always fit this against the training split only, never the full
    dataset (see train_model below)."""
    return ColumnTransformer(
        transformers=[
            (
                "categorical",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="constant", fill_value="__missing__")),
                        ("encoder", OneHotEncoder(handle_unknown="ignore")),
                    ]
                ),
                list(CATEGORICAL_INDICES),
            ),
            (
                "numeric",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="median")),
                        ("scaler", StandardScaler()),
                    ]
                ),
                list(NUMERIC_INDICES),
            ),
            ("boolean", "passthrough", list(BOOLEAN_INDICES)),
        ]
    )


def build_model_pipeline() -> Pipeline:
    """One sklearn Pipeline containing the complete preprocessing
    ColumnTransformer plus a deterministic binary LogisticRegression
    classifier (Phase 5.2A section I) -- this exact Pipeline object is
    what gets serialized by app/ai/model_artifact.py."""
    return Pipeline(
        steps=[
            ("preprocessing", build_preprocessing_pipeline()),
            (
                "classifier",
                LogisticRegression(
                    class_weight="balanced",
                    random_state=RANDOM_STATE,
                    max_iter=1000,
                    solver="lbfgs",
                ),
            ),
        ]
    )


def positive_class_probability(pipeline: Pipeline, feature_matrix: np.ndarray) -> np.ndarray:
    """Never assumes column 1 is the positive class -- always looks up
    the positive class's actual position in pipeline.classes_ first
    (Phase 5.2A section I)."""
    classes = list(pipeline.classes_)
    positive_index = classes.index(LABEL_POSITIVE)
    return pipeline.predict_proba(feature_matrix)[:, positive_index]


def compute_metrics(
    true_labels: np.ndarray, predicted_labels: np.ndarray, positive_probability: np.ndarray
) -> dict:
    """Computes accuracy/precision/recall/F1/ROC AUC and the confusion
    matrix (Phase 5.2A section L), using LABEL_POSITIVE as the positive
    class and zero_division=0. roc_auc is null when true_labels contains
    only one class (ROC AUC is undefined there) rather than raising --
    this only happens when compute_metrics is called on an evaluation
    dataset outside this module's own grouped-split guarantee, which
    always keeps both classes in the held-out test split. Never stores a
    raw prediction array or a row identifier -- only these aggregate
    scalar values."""
    true_binary = (np.asarray(true_labels) == LABEL_POSITIVE).astype(int)
    tn, fp, fn, tp = confusion_matrix(
        true_labels, predicted_labels, labels=[LABEL_NEGATIVE, LABEL_POSITIVE]
    ).ravel()

    roc_auc = (
        float(roc_auc_score(true_binary, positive_probability))
        if len(set(true_binary.tolist())) == 2
        else None
    )

    return {
        "accuracy": float(accuracy_score(true_labels, predicted_labels)),
        "precision": float(
            precision_score(true_labels, predicted_labels, pos_label=LABEL_POSITIVE, zero_division=0)
        ),
        "recall": float(
            recall_score(true_labels, predicted_labels, pos_label=LABEL_POSITIVE, zero_division=0)
        ),
        "f1_score": float(
            f1_score(true_labels, predicted_labels, pos_label=LABEL_POSITIVE, zero_division=0)
        ),
        "roc_auc": roc_auc,
        "confusion_matrix": {
            "true_negative": int(tn),
            "false_positive": int(fp),
            "false_negative": int(fn),
            "true_positive": int(tp),
        },
    }


@dataclass(frozen=True)
class TrainingResult:
    """Everything a caller (scripts/train_fire_model.py) needs to build
    a manifest and metrics report -- never holds a raw dataset row."""

    pipeline: Pipeline
    split: GroupedSplit
    classifier_class_order: list[str]
    training_class_counts: dict[str, int]
    test_class_counts: dict[str, int]
    training_group_count: int
    test_group_count: int
    held_out_test_metrics: dict


def _class_counts(labels: np.ndarray) -> dict[str, int]:
    return {
        LABEL_POSITIVE: int((labels == LABEL_POSITIVE).sum()),
        LABEL_NEGATIVE: int((labels == LABEL_NEGATIVE).sum()),
    }


def train_model(
    dataset: ValidatedDataset, *, test_size: float = 0.20, random_state: int = RANDOM_STATE
) -> TrainingResult:
    """Runs the full deterministic training/evaluation pipeline: grouped
    split, fit on the training split only, evaluate on the held-out test
    split only. Never fits any preprocessing step against the full
    dataset before splitting (Phase 5.2A section H)."""
    split = grouped_train_test_split(dataset, test_size=test_size, random_state=random_state)

    train_X = dataset.feature_matrix[split.train_indices]
    train_y = dataset.labels[split.train_indices]
    test_X = dataset.feature_matrix[split.test_indices]
    test_y = dataset.labels[split.test_indices]

    pipeline = build_model_pipeline()
    pipeline.fit(train_X, train_y)

    predicted_labels = pipeline.predict(test_X)
    positive_probability = positive_class_probability(pipeline, test_X)
    held_out_test_metrics = compute_metrics(test_y, predicted_labels, positive_probability)

    training_group_count = len(set(dataset.hotspot_ids[split.train_indices].tolist()))
    test_group_count = len(set(dataset.hotspot_ids[split.test_indices].tolist()))

    return TrainingResult(
        pipeline=pipeline,
        split=split,
        classifier_class_order=[str(c) for c in pipeline.classes_],
        training_class_counts=_class_counts(train_y),
        test_class_counts=_class_counts(test_y),
        training_group_count=training_group_count,
        test_group_count=test_group_count,
        held_out_test_metrics=held_out_test_metrics,
    )
