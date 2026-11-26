import pytest
from harness import CompatHarness, Harness, MockHarness, OpenAIHarness


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(params=["mock", "openai", "compat"])
def harness(request: pytest.FixtureRequest) -> Harness:
    if request.param == "mock":
        return MockHarness()
    return CompatHarness() if request.param == "compat" else OpenAIHarness()
