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


class Usage(BaseModel):
    used: int
    total: int
    percent: float


class Disk(Usage):
    mount: str


class Battery(BaseModel):
    percent: float
    charging: bool


class Scheduled(BaseModel):
    action: Literal['reboot', 'shutdown']
    delay: int
    seconds_left: int


class SystemStatus(BaseModel):
    version: str
    hostname: str
    os: str
    uptime_seconds: int
    cpu_percent: float
    memory: Usage
    disks: list[Disk]
    battery: Battery | None
    locked: bool | None
    scheduled: Scheduled | None = None
