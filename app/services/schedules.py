"""What Sentry does again and again, like a shutdown every night."""

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel

from app.core import files
from app.schemas.schedules import Action, ScheduleChange, ScheduleView
from app.services import alerts, presence
from app.services.system import NOTHING_TO_CANCEL, SystemControl

FILE = 'schedules.json'
WARNING = timedelta(minutes=5)  # between the warning and what happens then
LATE = timedelta(minutes=1)  # a time that passed longer ago was missed
WAITING = timedelta(hours=6)  # how long to wait for the PC to be idle

HAPPENS = {'shutdown': 'shuts down', 'reboot': 'reboots', 'sleep': 'goes to sleep'}

logger = logging.getLogger(__name__)


class Schedule(BaseModel):
    id: str
    action: Action
    time: str
    days: set[int]
    idle_minutes: int | None
    skip: date | None = None  # the day that is left out
    # What has to survive a restart of Sentry:
    last: datetime | None = None  # the time it was last due
    is_open: bool = False  # whether what was due then is still to be done


@dataclass
class Run:
    """A schedule whose time has come."""

    due: datetime
    began: datetime | None = None  # when the countdown started, None while it waits
    ends: datetime | None = None
    countdown: object = None  # tells this countdown from later ones


_schedules: list[Schedule] | None = None
_runs: dict[str, Run] = {}
# Whoever stops a schedule has to know what it has started.
_turn = asyncio.Lock()


def all_schedules() -> list[Schedule]:
    global _schedules
    if _schedules is None:
        _schedules = files.load(FILE, Schedule)
        if any(schedule.is_open for schedule in _schedules):
            _go_on(_schedules)
    return _schedules


def _go_on(found: list[Schedule]) -> None:
    """Go on with what was waiting when Sentry stopped."""
    start = presence.session_start()
    for schedule in found:
        # A PC that was switched off in between must not be shut down once more.
        if schedule.is_open and schedule.last and schedule.last.timestamp() >= start:
            _runs[schedule.id] = Run(schedule.last)
        else:
            schedule.is_open = False


def _now() -> datetime:
    # With its distance from UTC, or the change to summer time would confuse this.
    return datetime.now().astimezone()


def _next(schedule: Schedule, after: datetime) -> datetime:
    for days in range(15):  # two weeks, as one day can be left out
        day = after.date() + timedelta(days)
        due = datetime.combine(day, time.fromisoformat(schedule.time)).astimezone()
        if day.weekday() in schedule.days and day != schedule.skip and due > after:
            return due
    raise ValueError('A schedule needs a day')


def _upcoming(schedule: Schedule) -> datetime:
    now = _now()
    last = schedule.last or now
    # A time that was cancelled can still lie ahead, but nothing happens then. One that
    # is further ahead comes from a wrong clock.
    return _next(schedule, max(now, last) if last <= now + WARNING else now)


def view(schedule: Schedule) -> ScheduleView:
    run = _runs.get(schedule.id)
    return ScheduleView(
        **schedule.model_dump(exclude={'skip'}),
        skip_next=schedule.skip is not None and _next_is_left_out(schedule),
        next_day=(run.ends or run.due if run else _upcoming(schedule)).date(),
        waiting=run is not None and run.began is None,
    )


def _next_is_left_out(schedule: Schedule) -> bool:
    without = schedule.model_copy(update={'skip': None})
    return _upcoming(without).date() == schedule.skip


async def _stop(schedule_id: str) -> bool:
    """Stop a schedule that runs now. Returns whether there was one."""
    all_schedules()  # This also reads what was running before a restart.
    run = _runs.pop(schedule_id, None)
    if run and _is_counting(run):
        await SystemControl.cancel()
    return run is not None


def _is_counting(run: Run) -> bool:
    return run.countdown is not None and run.countdown is SystemControl.countdown()


def waiting() -> Action | None:
    """What happens once nobody uses the PC."""
    for schedule in all_schedules():
        if (run := _runs.get(schedule.id)) and run.began is None:
            return schedule.action
    return None


async def cancel() -> str | dict[str, Any]:
    """Cancel what is planned, also what waits until nobody uses the PC."""
    async with _turn:
        action = waiting()
        result = await SystemControl.cancel()
        stopped = [id for id, run in _runs.items() if not _is_counting(run)]
        for schedule in all_schedules():
            if schedule.id in stopped:
                del _runs[schedule.id]
                schedule.is_open = False
        if stopped:
            files.save(FILE, all_schedules())
        if action and result == NOTHING_TO_CANCEL:
            return f'Scheduled {action} cancelled ✅'
        return result


async def add(change: ScheduleChange) -> Schedule:
    schedule = _make(secrets.token_hex(8), change)
    all_schedules().append(schedule)
    files.save(FILE, all_schedules())
    return schedule


async def change(schedule_id: str, change: ScheduleChange) -> Schedule | None:
    async with _turn:
        return await _change(schedule_id, change)


async def _change(schedule_id: str, change: ScheduleChange) -> Schedule | None:
    was_running = await _stop(schedule_id)
    ids = [schedule.id for schedule in all_schedules()]
    if schedule_id not in ids:
        return None
    if was_running:
        # Leaving out what was about to happen does not leave out the time after it.
        change = change.model_copy(update={'skip_next': False})
    old = all_schedules()[ids.index(schedule_id)]
    last = old.last if old.time == change.time else None
    new = _make(schedule_id, change, last)
    all_schedules()[ids.index(schedule_id)] = new
    files.save(FILE, all_schedules())
    return new


def _make(
    schedule_id: str, change: ScheduleChange, last: datetime | None = None
) -> Schedule:
    values = change.model_dump(exclude={'skip_next'})
    schedule = Schedule(id=schedule_id, last=last, **values)
    if change.skip_next:
        schedule.skip = _upcoming(schedule).date()
    return schedule


async def remove(schedule_id: str) -> bool:
    global _schedules
    async with _turn:
        await _stop(schedule_id)
    kept = [schedule for schedule in all_schedules() if schedule.id != schedule_id]
    if len(kept) == len(all_schedules()):
        return False
    _schedules = kept
    files.save(FILE, kept)
    return True


async def tick(notify: Callable[[str], None]) -> None:
    """Do what is due now. This has to be called every few seconds."""
    async with _turn:
        await _tick(notify)


async def _tick(notify: Callable[[str], None]) -> None:
    now = _now()
    is_changed = False
    for schedule in all_schedules():
        run = _runs.get(schedule.id)
        if run is None and (due := _due(schedule, now)):
            run = _runs[schedule.id] = Run(due)
            schedule.last = due
            is_changed = True
        if run is None:
            continue
        is_over = await _advance(schedule, run, now, notify)
        if is_over:
            del _runs[schedule.id]
        # Windows goes on with a shutdown by itself, but does not know about a sleep.
        is_open = not is_over and (run.began is None or schedule.action == 'sleep')
        is_changed = is_changed or schedule.is_open != is_open
        schedule.is_open = is_open
    if is_changed:
        files.save(FILE, all_schedules())


def _due(schedule: Schedule, now: datetime) -> datetime | None:
    if schedule.action != 'lock' and schedule.idle_minutes is None:
        # Begin early enough for the warning. A PC that starts right before that time
        # does not get one, so it goes on.
        due = _next(schedule, now)
        is_due = due - WARNING <= now <= due - LATE
    else:
        due = _next(schedule, now - LATE)
        is_due = due <= now
    return due if is_due and schedule.last != due else None


async def _advance(
    schedule: Schedule, run: Run, now: datetime, notify: Callable[[str], None]
) -> bool:
    """Returns whether this run is over."""
    if run.began is None:
        return await _begin(schedule, run, now, notify)

    if not _is_counting(run):
        return True  # somebody cancelled it
    if schedule.idle_minutes:
        if presence.idle_seconds() < (now - run.began).total_seconds():
            logger.info('Somebody uses the PC again, so the schedule waits')
            await SystemControl.cancel()
            run.began = run.ends = run.countdown = None
            return False
    if now < run.ends:
        return False
    if schedule.action == 'sleep':
        SystemControl.forget_countdown()
        _log_failure(await SystemControl.sleep())
    return True


async def _begin(
    schedule: Schedule, run: Run, now: datetime, notify: Callable[[str], None]
) -> bool:
    ends = run.due
    if schedule.idle_minutes:
        if not run.due <= now <= run.due + WAITING:
            return True
        if presence.idle_seconds() < schedule.idle_minutes * 60:
            return False
        ends = now + WARNING
    elif schedule.action != 'lock' and now > run.due - LATE:
        return True  # Sentry was restarted and it is too late now

    if schedule.action == 'lock':
        _log_failure(await SystemControl.lock())
        return True
    if SystemControl.scheduled():
        logger.info('Something else is scheduled already, so this one is left out')
        return True

    seconds = round((ends - now).total_seconds())
    if schedule.action == 'sleep':
        SystemControl.sleep_after(seconds)
    else:
        start = getattr(SystemControl, schedule.action)
        if _log_failure(await start(timeout=seconds)):
            return True
    run.began, run.ends, run.countdown = now, ends, SystemControl.countdown()

    end = ends.astimezone()
    text = f'This PC {HAPPENS[schedule.action]} at {end:%H:%M}, as scheduled.'
    alerts.report('schedule', f'{text} Send /cancel to stop it.')
    notify(f'{text} To stop it, right-click this icon.')
    return False


def _log_failure(result: str | dict) -> bool:
    if isinstance(result, str):
        logger.info('A schedule ran: %s', result)
        return False
    logger.error('A schedule failed: %s', result)
    return True
