from __future__ import annotations


class LLMError(Exception):
    """Base class for every error raised by the LLM layer. Never carries credentials."""

    def __init__(self, message: str, *, correlation_id: str | None = None) -> None:
        super().__init__(message)
        self.correlation_id = correlation_id


class LLMTransientError(LLMError):
    """Worth retrying: timeouts, rate limits, 5xx and connection failures."""


class LLMTimeoutError(LLMTransientError):
    pass


class LLMRateLimitError(LLMTransientError):
    pass


class LLMServerError(LLMTransientError):
    pass


class LLMClientError(LLMError):
    """The provider rejected the request (4xx other than 429). Retrying cannot help."""

    def __init__(
        self, message: str, *, status_code: int | None = None, correlation_id: str | None = None
    ) -> None:
        super().__init__(message, correlation_id=correlation_id)
        self.status_code = status_code


class LLMInvalidResponseError(LLMError):
    """The provider answered but the response was malformed or empty."""


class LLMStructuredOutputError(LLMError):
    """The model's output did not validate against the caller's schema."""

    def __init__(self, message: str, *, raw_output: str, correlation_id: str | None = None) -> None:
        super().__init__(message, correlation_id=correlation_id)
        self.raw_output = raw_output


class LLMConfigurationError(LLMError):
    """The provider is not configured (for example a missing API key)."""


class LLMModelNotFoundError(LLMError):
    """The model is not available on the server (Ollama: not pulled). Never retried; the message
    names the model and the documented manual pull command. Nothing is ever downloaded."""

    def __init__(self, message: str, *, model: str, correlation_id: str | None = None) -> None:
        super().__init__(message, correlation_id=correlation_id)
        self.model = model


class LLMResourceError(LLMError):
    """The server cannot run the model with the resources it has (out of memory). Not retried."""


class LLMCapabilityError(LLMError):
    """The chosen model lacks a capability the caller needs (tool calling, JSON/schema output)."""

    def __init__(self, message: str, *, model: str, missing: tuple[str, ...]) -> None:
        super().__init__(message)
        self.model = model
        self.missing = missing
