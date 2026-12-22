from typing import Literal

from pydantic import BaseModel


class Success(BaseModel):
    status: Literal['success'] = 'success'
    message: str


class Error(BaseModel):
    status: Literal['error'] = 'error'
    code: int
    out: str
    err: str
