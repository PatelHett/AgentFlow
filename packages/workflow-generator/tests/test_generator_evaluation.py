"""Seam 3: the fixed evaluation dataset scored against deterministic mocked model responses."""

import pytest

from workflow_generator.evaluation import DATASET, evaluate_with_mocks

THRESHOLDS = {
    "schema_validity": 0.95,
    "trigger_correctness": 0.90,
    "node_correctness": 0.90,
    "edge_correctness": 0.90,
    "ambiguity_detection": 0.90,
    "unsupported_rejection": 0.90,
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_the_dataset_has_at_least_thirty_distinct_requests_of_every_kind() -> None:
    assert len(DATASET) >= 30
    assert len({c.description for c in DATASET}) == len(DATASET)
    assert len({c.id for c in DATASET}) == len(DATASET)
    assert any(c.expects_clarification for c in DATASET)
    assert any(c.expects_unsupported for c in DATASET)
    assert any(c.expect_rejected for c in DATASET)


@pytest.mark.anyio
async def test_scores_meet_the_ci_thresholds() -> None:
    report = await evaluate_with_mocks(DATASET)

    print("\n" + report.render())  # shown with `pytest -s`
    assert set(report.scores) == set(THRESHOLDS)
    for name, minimum in THRESHOLDS.items():
        assert report.scores[name] >= minimum, f"{name}: {report.scores[name]:.3f} < {minimum}"


@pytest.mark.anyio
async def test_the_evaluation_is_deterministic() -> None:
    first = await evaluate_with_mocks(DATASET)
    second = await evaluate_with_mocks(DATASET)

    assert first.scores == second.scores
