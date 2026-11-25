"""Pure data tools: ``text.transform`` and ``json.extract``. No I/O, no code evaluation."""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentflow_tools.spec import ToolContext, ToolSpec, narrow

_PATH = re.compile(r"^(?:[A-Za-z0-9_-]+|\[\d+\])(?:\.[A-Za-z0-9_-]+|\[\d+\])*$")
_SEGMENT = re.compile(r"[A-Za-z0-9_-]+|\[(\d+)\]")


class TextTransformInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=200_000)
    operation: Literal["uppercase", "lowercase", "trim", "truncate", "word_count"]
    max_length: int | None = Field(default=None, ge=1, le=200_000)  # for "truncate"


class TextTransformOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


async def _transform(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
    data = narrow(data, TextTransformInput)
    text = data.text
    match data.operation:
        case "uppercase":
            result = text.upper()
        case "lowercase":
            result = text.lower()
        case "trim":
            result = text.strip()
        case "truncate":
            result = text[: data.max_length or 1000]
        case "word_count":
            result = str(len(text.split()))
    return TextTransformOutput(text=result)


def text_transform_tool() -> ToolSpec:
    return ToolSpec(
        name="text.transform",
        description="Transform text: uppercase, lowercase, trim, truncate or count words.",
        input_model=TextTransformInput,
        output_model=TextTransformOutput,
        handler=_transform,
        timeout_seconds=5,
    )


class JsonExtractInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: dict[str, Any] | list[Any]
    path: str = Field(default="", max_length=500)  # e.g. "items[0].name"; empty = the whole value

    @field_validator("path")
    @classmethod
    def _safe_path(cls, path: str) -> str:
        if path and not _PATH.match(path):
            raise ValueError("path must look like a.b[0].c")
        if any(segment.startswith("_") for segment in re.split(r"[.\[]", path) if segment):
            raise ValueError("path segments may not start with an underscore")
        return path


class JsonExtractOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    found: bool
    value: Any = None


async def _extract(context: ToolContext, data: Any) -> BaseModel:  # noqa: ANN401
    data = narrow(data, JsonExtractInput)
    current: Any = data.data
    for match in _SEGMENT.finditer(data.path):
        index = match.group(1)
        if index is not None:
            if not isinstance(current, list) or int(index) >= len(current):
                return JsonExtractOutput(found=False)
            current = current[int(index)]
        else:
            if not isinstance(current, dict) or match.group(0) not in current:
                return JsonExtractOutput(found=False)
            current = current[match.group(0)]
    return JsonExtractOutput(found=True, value=current)


def json_extract_tool() -> ToolSpec:
    return ToolSpec(
        name="json.extract",
        description="Extract a value from JSON data by a path such as items[0].name.",
        input_model=JsonExtractInput,
        output_model=JsonExtractOutput,
        handler=_extract,
        timeout_seconds=5,
    )
