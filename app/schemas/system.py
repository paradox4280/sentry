from typing import Literal

from pydantic import BaseModel, Field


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


class Volume(BaseModel):
    percent: int
    muted: bool


class VolumeChange(BaseModel):
    percent: int | None = Field(default=None, ge=0, le=100)
    muted: bool | None = None


class App(BaseModel):
    name: str
    processes: int
    cpu_percent: float = Field(description='Of all processor cores together')
    memory: int


class CloseApp(BaseModel):
    name: str = Field(description='As in the list of apps, for example notepad.exe')
    force: bool = Field(default=False, description='End it without asking it to save')


class Scheduled(BaseModel):
    action: Literal['reboot', 'shutdown', 'sleep']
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
    volume: Volume | None = None
    screenshots: bool = Field(default=False, description='Whether they are allowed')
