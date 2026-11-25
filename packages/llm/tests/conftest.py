import pytest
from harness import Harness, MockHarness, OpenAIHarness


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(params=["mock", "openai"])
def harness(request: pytest.FixtureRequest) -> Harness:
    return MockHarness() if request.param == "mock" else OpenAIHarness()
