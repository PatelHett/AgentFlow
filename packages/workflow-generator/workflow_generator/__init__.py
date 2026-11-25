"""Natural-language workflow proposal generator (ADR-009).

Produces a proposal only: nothing is saved or executed here.
"""

from workflow_generator.errors import (
    GeneratorError,
    InvalidDescriptionError,
    InvalidModelOutputError,
)
from workflow_generator.generator import WorkflowGenerator
from workflow_generator.schemas import (
    GenerationWarning,
    NodeExplanation,
    WorkflowProposal,
)

__all__ = [
    "GenerationWarning",
    "GeneratorError",
    "InvalidDescriptionError",
    "InvalidModelOutputError",
    "NodeExplanation",
    "WorkflowGenerator",
    "WorkflowProposal",
]
