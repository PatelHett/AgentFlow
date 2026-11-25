class GeneratorError(Exception):
    """Base class. Messages never contain user text or raw model output."""


class InvalidDescriptionError(GeneratorError):
    """The description is empty or too long."""


class InvalidModelOutputError(GeneratorError):
    """The model's output was malformed or violated the strict proposal rules; nothing is used."""
