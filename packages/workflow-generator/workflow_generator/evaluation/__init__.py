"""Evaluation dataset and scoring harness (ADR-009). Never calls a real model by itself."""

from workflow_generator.evaluation.dataset import DATASET, EvalCase
from workflow_generator.evaluation.harness import (
    METRICS,
    EvaluationReport,
    evaluate,
    evaluate_with_mocks,
)

__all__ = [
    "DATASET",
    "METRICS",
    "EvalCase",
    "EvaluationReport",
    "evaluate",
    "evaluate_with_mocks",
]
