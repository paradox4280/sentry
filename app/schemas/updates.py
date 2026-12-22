from typing import Literal

from pydantic import BaseModel, Field

UpdateState = Literal['idle', 'downloading', 'starting']


class UpdateView(BaseModel):
    version: str = Field(description='The version that runs now')
    latest: str | None = Field(description='A newer version, if there is one')
    can_install: bool = Field(description='False if Sentry runs from source')
    state: UpdateState
    percent: int = Field(description='How much is downloaded')
    problem: str | None = Field(description='Why the last update did not work')
