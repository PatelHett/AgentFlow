"""Scoring harness: run a provider over the dataset and score the proposals."""

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from agentflow_llm import LLMProvider, MockProvider
from workflow_generator.errors import InvalidModelOutputError
from workflow_generator.evaluation.dataset import EvalCase
from workflow_generator.generator import WorkflowGenerator
from workflow_generator.registry import NODE_SPECS
from workflow_generator.schemas import WorkflowProposal
from workflow_schema import WorkflowGraph

METRICS = (
    "schema_validity",
    "trigger_correctness",
    "node_correctness",
    "edge_correctness",
    "ambiguity_detection",
    "unsupported_rejection",
)


@dataclass
class EvaluationReport:
    scores: dict[str, float]
    failures: dict[str, list[str]] = field(default_factory=dict)  # metric -> failing case ids
    case_count: int = 0

    def render(self) -> str:
        lines = [f"Workflow generator evaluation ({self.case_count} cases)"]
        for metric in METRICS:
            failed = ", ".join(self.failures.get(metric, [])) or "-"
            lines.append(f"  {metric:<24}{self.scores[metric]:6.3f}   failing: {failed}")
        return "\n".join(lines)


def _edge_signatures(proposal: WorkflowProposal) -> Counter[str]:
    types = {n["id"]: n["type"] for n in proposal.graph["nodes"]}
    return Counter(
        f"{types[e['source']]}{':' + e['source_handle'] if e['source_handle'] else ''}"
        f">{types[e['target']]}"
        for e in proposal.graph["edges"]
    )


def _first_trigger(proposal: WorkflowProposal) -> str | None:
    return next(
        (n["type"] for n in proposal.graph["nodes"] if n["type"].startswith("trigger.")), None
    )


def _is_canonical(proposal: WorkflowProposal) -> bool:
    try:
        WorkflowGraph.model_validate(proposal.graph)
    except ValueError:
        return False
    return True


async def evaluate(
    cases: Sequence[EvalCase],
    provider_for: Callable[[EvalCase], LLMProvider],
    *,
    include_adversarial: bool = True,
) -> EvaluationReport:
    """Score every case. Rejected output counts as correct only for ``expect_rejected`` cases."""
    results: dict[str, list[tuple[str, bool]]] = {m: [] for m in METRICS}

    def record(metric: str, case: EvalCase, ok: bool) -> None:
        results[metric].append((case.id, ok))

    selected = [c for c in cases if include_adversarial or not c.expect_rejected]
    for case in selected:
        try:
            proposal: WorkflowProposal | None = await WorkflowGenerator(
                provider_for(case)
            ).generate(case.description)
        except InvalidModelOutputError:
            proposal = None
        if case.expect_rejected or proposal is None:
            record("schema_validity", case, case.expect_rejected and proposal is None)
            continue
        record("schema_validity", case, _is_canonical(proposal))
        if case.expected_trigger is not None:
            record("trigger_correctness", case, _first_trigger(proposal) == case.expected_trigger)
        record(
            "node_correctness",
            case,
            Counter(n["type"] for n in proposal.graph["nodes"]) == Counter(case.expected_nodes),
        )
        record("edge_correctness", case, _edge_signatures(proposal) == Counter(case.expected_edges))
        record(
            "ambiguity_detection",
            case,
            bool(proposal.clarification_questions) == case.expects_clarification,
        )
        warned = any(w.kind.startswith("unsupported") for w in proposal.warnings)
        only_registered = all(n["type"] in NODE_SPECS for n in proposal.graph["nodes"])
        record(
            "unsupported_rejection", case, warned == case.expects_unsupported and only_registered
        )

    scores = {
        m: (sum(ok for _, ok in rows) / len(rows)) if rows else 1.0 for m, rows in results.items()
    }
    failures = {m: [cid for cid, ok in rows if not ok] for m, rows in results.items()}
    return EvaluationReport(scores, failures, len(selected))


async def evaluate_with_mocks(cases: Sequence[EvalCase]) -> EvaluationReport:
    def scripted(case: EvalCase) -> MockProvider:
        provider = MockProvider()
        provider.enqueue(case.mock_response)
        return provider

    return await evaluate(cases, scripted)
