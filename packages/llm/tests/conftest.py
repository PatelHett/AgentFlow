import pytest
from harness import CompatHarness, Harness, MockHarness, OllamaHarness, OpenAIHarness


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(params=["mock", "openai", "compat", "ollama"])
def harness(request: pytest.FixtureRequest) -> Harness:
    if request.param == "mock":
        return MockHarness()
    if request.param == "ollama":
        return OllamaHarness()
    return CompatHarness() if request.param == "compat" else OpenAIHarness()
