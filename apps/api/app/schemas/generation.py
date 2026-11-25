from typing import Annotated

from pydantic import BaseModel, StringConstraints

from workflow_generator.generator import MAX_DESCRIPTION_CHARS


class GenerateWorkflowRequest(BaseModel):
    description: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DESCRIPTION_CHARS),
    ]
