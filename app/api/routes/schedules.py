from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from app.api.routes.system import _AUTH_RESPONSES
from app.core.security import authenticate
from app.schemas.schedules import ScheduleChange, Schedules, ScheduleView
from app.services import schedules

router = APIRouter(
    prefix='/api/schedules',
    tags=['Schedules'],
    dependencies=[Depends(authenticate)],
    responses=_AUTH_RESPONSES,
)

NOT_FOUND = HTTPException(404, 'This schedule does not exist any more.')
_NOT_FOUND_RESPONSES = {404: {'description': 'No such schedule'}}


def current() -> Schedules:
    found = sorted(schedules.all_schedules(), key=lambda schedule: schedule.time)
    return Schedules(
        today=date.today(), schedules=[schedules.view(schedule) for schedule in found]
    )


@router.get('', summary='Schedules')
async def show() -> Schedules:
    return current()


@router.post('', status_code=201, summary='Add a schedule')
async def add(change: ScheduleChange) -> ScheduleView:
    return schedules.view(await schedules.add(change))


@router.put(
    '/{schedule_id}',
    responses=_NOT_FOUND_RESPONSES,
    summary='Change a schedule. If it is counting down, that stops',
)
async def change(schedule_id: str, change: ScheduleChange) -> ScheduleView:
    schedule = await schedules.change(schedule_id, change)
    if schedule is None:
        raise NOT_FOUND
    return schedules.view(schedule)


@router.delete(
    '/{schedule_id}',
    status_code=204,
    responses=_NOT_FOUND_RESPONSES,
    summary='Remove a schedule. If it is counting down, that stops',
)
async def remove(schedule_id: str) -> None:
    if not await schedules.remove(schedule_id):
        raise NOT_FOUND
