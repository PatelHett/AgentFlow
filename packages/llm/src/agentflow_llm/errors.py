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
