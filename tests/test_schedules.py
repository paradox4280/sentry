import asyncio
import json
import math
import os
import subprocess
import sys

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.schemas.schedules import ScheduleChange
from app.services import alerts, presence, schedules
from app.services.system import SystemControl

AUTH = {'X-API-Key': 'test-api-key'}
EVERY_DAY = {0, 1, 2, 3, 4, 5, 6}
MIDNIGHT = {'action': 'shutdown', 'time': '00:00', 'days': [0, 1, 2, 3, 4, 5, 6]}


class PC:
    """A PC whose clock only moves when a test says so."""

    def __init__(self):
        self.now = datetime(2026, 12, 21, 12)  # a Monday
        self.last_touch = self.now
        self.session_start = self.now
        self.done = []
        self.notices = []
        self.reports = []

    def at(self, text: str, day: int = 21) -> PC:
        """Let the time pass until then."""
        end = datetime(2026, 12, day, *map(int, text.split(':')))
        assert end >= self.now

        async def live():
            while self.now < end:
                self.now = min(self.now + timedelta(seconds=5), end)
                await schedules.tick(self.notices.append)

        asyncio.run(live())
        return self

    def jump(self, text: str, day: int = 21) -> PC:
        """Switch the PC off until then, or let it sleep."""
        self.now = datetime(2026, 12, day, *map(int, text.split(':')))
        asyncio.run(schedules.tick(self.notices.append))
        return self

    def touch(self) -> None:
        self.last_touch = self.now

    def monotonic(self) -> float:
        return self.now.timestamp()


@pytest.fixture
def pc(monkeypatch) -> PC:
    pc = PC()

    class Clock(datetime):
        @classmethod
        def now(cls):
            return pc.now

    async def run(cmd, timeout=10, shell=False):
        scheduled = SystemControl.scheduled()
        if '/a' in cmd and (scheduled is None or scheduled.action == 'sleep'):
            return {'code': 1116, 'out': '', 'err': 'nothing to cancel'}
        pc.done.append((pc.now.strftime('%H:%M'), ' '.join(cmd)))
        return {'code': 0, 'out': '', 'err': ''}

    async def sleep():
        pc.done.append((pc.now.strftime('%H:%M'), 'sleep'))
        return 'Going to sleep'

    async def is_locked():
        return False

    monkeypatch.setattr('sys.platform', 'win32')
    monkeypatch.setattr(schedules, 'datetime', Clock)
    monkeypatch.setattr('app.services.system.time.monotonic', pc.monotonic)
    monkeypatch.setattr(SystemControl, 'run', run)
    monkeypatch.setattr(SystemControl, 'sleep', sleep)
    monkeypatch.setattr(SystemControl, 'is_locked', is_locked)
    monkeypatch.setattr(
        presence, 'idle_seconds', lambda: (pc.now - pc.last_touch).total_seconds()
    )
    monkeypatch.setattr(presence, 'session_start', lambda: pc.session_start.timestamp())
    monkeypatch.setattr(alerts, 'report', lambda kind, text: pc.reports.append(text))
    return pc


def add(action='shutdown', time='14:00', days=EVERY_DAY, **more) -> schedules.Schedule:
    change = ScheduleChange(action=action, time=time, days=days, **more)
    return asyncio.run(schedules.add(change))


def cancel():
    return asyncio.run(schedules.cancel())


SHUTDOWN = 'shutdown /s /t 300'


def test_shutdown_comes_with_a_warning_of_five_minutes(pc):
    add()

    pc.at('13:54')
    assert pc.done == []

    pc.at('15:00')
    assert pc.done == [('13:55', SHUTDOWN)]
    [notice], [report] = pc.notices, pc.reports
    assert notice.startswith('This PC shuts down at 14:00, as scheduled.')
    assert report.endswith('Send /cancel to stop it.')


def test_it_runs_again_on_the_next_day_only(pc):
    add(days={0, 1})  # Monday and Tuesday

    pc.at('15:00', day=24)

    assert len(pc.done) == 2


def test_a_warning_can_come_on_the_day_before(pc):
    add(action='reboot', time='00:02', days={1})

    pc.at('23:58')

    assert pc.done == [('23:57', 'shutdown /r /t 300')]


def test_the_countdown_is_shown_and_can_be_cancelled(pc):
    add()
    pc.at('13:56')
    assert SystemControl.scheduled().action == 'shutdown'
    assert SystemControl.scheduled().seconds_left == 240

    cancel()
    pc.at('15:00')

    assert [command for _, command in pc.done] == [SHUTDOWN, 'shutdown /a']


def test_a_time_that_was_missed_is_not_made_up(pc):
    add()
    add(action='lock', time='14:10')

    pc.jump('13:59:30').at('14:09').jump('14:12').at('16:00')

    assert pc.done == []


def test_a_pc_that_starts_during_the_warning_gets_a_shorter_one(pc):
    add()
    pc.jump('13:58')
    assert pc.done == [('13:58', 'shutdown /s /t 120')]


def test_sleep_can_be_cancelled_too(pc):
    add(action='sleep')
    pc.at('13:57')
    assert SystemControl.scheduled().action == 'sleep'
    assert cancel() == 'Scheduled sleep cancelled ✅'
    pc.at('15:00')
    assert pc.done == []

    pc.at('15:00', day=22)
    assert pc.done == [('14:00', 'sleep')]
    assert SystemControl.scheduled() is None
    assert 'goes to sleep at 14:00' in pc.notices[-1]


def test_lock_needs_no_warning(pc):
    add(action='lock')
    pc.at('15:00')
    assert pc.done == [('14:00', 'rundll32.exe user32.dll,LockWorkStation')]
    assert pc.notices == []


def test_it_waits_until_nobody_uses_the_pc(pc):
    add(idle_minutes=30)
    for time in ('13:50', '14:10', '14:20'):
        pc.at(time).touch()

    pc.at('16:00')

    assert pc.done == [('14:50', SHUTDOWN)]
    assert 'at 14:55' in pc.notices[0]


def test_somebody_who_comes_back_stops_the_countdown(pc):
    add(idle_minutes=30)
    pc.at('14:02').touch()
    assert pc.done == [('14:00', SHUTDOWN)]

    pc.at('14:03')
    assert pc.done[1:] == [('14:02', 'shutdown /a')]
    assert SystemControl.scheduled() is None

    pc.at('16:00')
    assert pc.done[2:] == [('14:32', SHUTDOWN)]


def test_cancelling_after_coming_back_lasts_until_the_next_day(pc):
    add(idle_minutes=30)
    pc.at('14:02').touch()
    pc.at('14:03')
    assert SystemControl.scheduled() is None  # it waits again
    assert schedules.waiting() == 'shutdown'

    assert cancel() == 'Scheduled shutdown cancelled ✅'

    assert schedules.waiting() is None
    pc.at('13:00', day=22)
    assert [command for _, command in pc.done] == [SHUTDOWN, 'shutdown /a']
    pc.at('15:00', day=22)
    assert pc.done[2:] == [('14:00', SHUTDOWN)]
    assert cancel() == 'No scheduled shutdown to cancel'


@pytest.fixture
def restart(monkeypatch):
    """Start Sentry again, which then only knows what is in its files."""

    def restart():
        monkeypatch.setattr(schedules, '_schedules', None)
        monkeypatch.setattr(schedules, '_runs', {})
        monkeypatch.setattr(SystemControl, '_scheduled', None)

    return restart


@pytest.mark.parametrize('how', ['cancel', 'skip', 'cancel sleep'])
def test_what_was_cancelled_does_not_come_back_after_a_restart(pc, restart, how):
    schedule = add(action='sleep' if how == 'cancel sleep' else 'shutdown')
    pc.at('13:56')
    if how == 'skip':
        change = ScheduleChange(**schedule.model_dump(), skip_next=True)
        asyncio.run(schedules.change(schedule.id, change))
    else:
        cancel()
    done = len(pc.done)

    restart()

    pc.at('13:50', day=22)
    assert len(pc.done) == done
    pc.at('14:30', day=22)
    assert len(pc.done) == done + 1


@pytest.mark.parametrize('was_counting', [False, True])
def test_waiting_goes_on_after_a_restart(pc, restart, was_counting):
    add(idle_minutes=30)
    if not was_counting:
        pc.at('13:50').touch()
    pc.at('14:02').touch()  # stops the countdown, if there is one
    pc.at('14:03')
    done = len(pc.done)

    restart()

    pc.at('15:00')
    assert pc.done[done:] == [('14:32', SHUTDOWN)]


def test_skipping_right_after_a_restart(pc, restart):
    schedule = add(idle_minutes=30)
    pc.at('13:50').touch()
    pc.at('14:05')
    restart()

    change = ScheduleChange(**schedule.model_dump(), skip_next=True)
    changed = asyncio.run(schedules.change(schedule.id, change))

    assert changed.skip is None  # only stops the one that waits
    pc.at('20:00')
    assert pc.done == []


def test_a_pc_that_was_shut_down_does_not_shut_down_again(pc, restart):
    add(idle_minutes=30)
    pc.at('14:05')
    assert pc.done == [('14:00', SHUTDOWN)]

    pc.now += timedelta(minutes=20)  # somebody starts it again
    restart()

    pc.at('20:30')
    assert len(pc.done) == 1


def test_a_pc_that_somebody_restarted_does_not_go_on_waiting(pc, restart):
    add(action='reboot', idle_minutes=30)
    pc.at('13:50').touch()
    pc.at('14:05')
    assert schedules.waiting() == 'reboot'

    pc.now += timedelta(minutes=2)
    pc.session_start = pc.last_touch = pc.now
    restart()

    pc.at('20:30')
    assert pc.done == []
    pc.at('14:01', day=22)
    assert len(pc.done) == 1


def test_a_clock_that_was_wrong(pc, restart):
    schedule = add(idle_minutes=30)
    pc.now += timedelta(days=5)
    pc.at('13:59', day=26).touch()
    pc.at('14:10', day=26)
    assert schedules.waiting() == 'shutdown'

    # The clock is set right.
    pc.now = pc.last_touch = datetime(2026, 12, 22, 9)
    restart()

    pc.at('12:00', day=22)
    assert pc.done == []
    schedule = schedules.all_schedules()[0]
    assert schedules.view(schedule).next_day == date(2026, 12, 22)
    pc.at('14:01', day=22)
    assert pc.done == [('14:00', SHUTDOWN)]


@pytest.mark.skipif(sys.platform != 'win32', reason='asks Windows')
def test_the_session_started_in_the_past():
    # A CI machine may have no session.
    start = presence.session_start()
    assert start == math.inf or 0 < start < datetime.now().timestamp()


def test_sleep_after_a_restart_during_the_countdown(pc, restart):
    add(action='sleep')
    pc.at('13:57')
    restart()
    pc.at('13:58')
    assert SystemControl.scheduled().seconds_left == 120
    pc.at('14:01')
    assert pc.done == [('14:00', 'sleep')]

    # Too late, so this time is left out.
    pc.at('13:57', day=22)
    pc.now += timedelta(minutes=10)
    restart()
    pc.at('20:00', day=22)
    assert len(pc.done) == 1


@pytest.mark.parametrize('stop', ['remove', 'cancel'])
def test_stopping_a_schedule_just_when_it_starts(pc, monkeypatch, stop):
    schedule = add()
    pc.at('13:54')
    run = SystemControl.run

    async def slow_run(cmd, **kwargs):
        for _ in range(20):
            await asyncio.sleep(0)
        return await run(cmd, **kwargs)

    async def at_the_same_time():
        pc.now += timedelta(minutes=1)
        tick = asyncio.create_task(schedules.tick(pc.notices.append))
        for _ in range(5):
            await asyncio.sleep(0)  # until the command runs
        await (
            schedules.remove(schedule.id) if stop == 'remove' else schedules.cancel()
        )
        await tick

    monkeypatch.setattr(SystemControl, 'run', slow_run)
    asyncio.run(at_the_same_time())
    pc.at('15:00')

    assert [command for _, command in pc.done] == [SHUTDOWN, 'shutdown /a']
    assert SystemControl.scheduled() is None


CLOCK_CHANGES = """
from datetime import UTC, datetime, timedelta
from app.services import schedules

def starts(time, now, action='shutdown'):
    schedule = schedules.Schedule(
        id='1', action=action, time=time, days=set(range(7)), idle_minutes=None
    )
    found = []
    for _ in range(12 * 60 * 6):
        now += timedelta(seconds=10)
        due = schedules._due(schedule, now.astimezone())
        if due:
            schedule.last = due
            left = round((due - now).total_seconds())
            found.append(f'{now.astimezone():%H:%M} {left}')
    return found

spring = datetime(2026, 3, 8, 4, tzinfo=UTC)  # the evening before
autumn = datetime(2026, 11, 1, 4, tzinfo=UTC)
print(starts('03:00', spring), starts('02:30', spring), starts('02:30', spring, 'lock'))
print(starts('02:00', autumn), starts('01:30', autumn), starts('01:30', autumn, 'lock'))
"""


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows knows the rules for TZ')
def test_the_change_to_summer_time_and_back():
    env = os.environ | {'TZ': 'EST5EDT', 'PYTHONPATH': os.getcwd()}
    process = subprocess.run(
        [sys.executable, '-c', CLOCK_CHANGES], env=env, capture_output=True, text=True
    )
    assert process.stderr == ''
    assert process.stdout.splitlines() == [
        "['01:55 300'] ['03:25 300'] ['03:30 0']",
        "['01:55 300'] ['01:25 300'] ['01:30 0']",
    ]


def test_it_does_not_wait_for_ever(pc):
    add(idle_minutes=30)
    while pc.now < datetime(2026, 12, 21, 20, 30):
        pc.now += timedelta(minutes=10)
        pc.touch()
        asyncio.run(schedules.tick(pc.notices.append))

    pc.at('23:00')

    assert pc.done == []


def test_another_shutdown_comes_first(pc):
    add(action='sleep')
    pc.at('13:00')
    asyncio.run(SystemControl.shutdown(timeout=7200))

    pc.at('14:30')

    assert pc.done == [('13:00', 'shutdown /s /t 7200')]
    assert SystemControl.scheduled().action == 'shutdown'


def test_cancelling_someone_elses_countdown_is_not_done(pc):
    add(idle_minutes=30)
    pc.at('14:01')
    cancel()
    asyncio.run(SystemControl.shutdown(timeout=3600))
    pc.touch()

    pc.at('14:10')

    assert SystemControl.scheduled().action == 'shutdown'


def test_a_failure_is_logged_and_not_repeated(pc, monkeypatch, caplog):
    async def run(cmd, timeout=10, shell=False):
        pc.done.append(cmd)
        return {'code': 5, 'out': '', 'err': 'Access is denied'}

    monkeypatch.setattr(SystemControl, 'run', run)
    add()

    pc.at('15:00')

    assert len(pc.done) == 1
    assert 'Access is denied' in caplog.text
    assert pc.notices == []


@pytest.fixture
def client(pc) -> TestClient:
    return TestClient(create_app(), headers=AUTH)


def test_schedules_are_kept(client, monkeypatch):
    created = client.post('/api/schedules', json=MIDNIGHT | {'idle_minutes': 30})
    assert created.status_code == 201

    monkeypatch.setattr(schedules, '_schedules', None)  # like in a new process
    [schedule] = client.get('/api/schedules').json()['schedules']

    assert schedule == created.json()
    assert schedule['idle_minutes'] == 30
    assert schedule['next_day'] == '2026-12-22'
    file = Path.home() / '.sentry' / 'schedules.json'
    assert json.loads(file.read_text())[0]['time'] == '00:00'


@pytest.mark.parametrize(
    'wrong',
    [
        {'action': 'format'},
        {'time': '24:00'},
        {'time': '1:00'},
        {'time': '01:00\n'},
        {'days': []},
        {'days': [7]},
        {'idle_minutes': 4},
    ],
)
def test_wrong_schedules_are_refused(client, wrong):
    response = client.post('/api/schedules', json=MIDNIGHT | wrong)
    assert response.status_code == 422
    assert schedules.all_schedules() == []


def test_skipping_the_next_time(client, pc):
    change = MIDNIGHT | {'time': '14:00', 'days': [0, 2]}  # Monday and Wednesday
    created = client.post('/api/schedules', json=change).json()
    path = f'/api/schedules/{created["id"]}'
    assert created['next_day'] == '2026-12-21'

    skipped = client.put(path, json=change | {'skip_next': True}).json()
    assert (skipped['skip_next'], skipped['next_day']) == (True, '2026-12-23')

    pc.at('13:00', day=22)
    [schedule] = client.get('/api/schedules').json()['schedules']
    assert pc.done == []
    assert schedule['skip_next'] is False  # that time is over

    pc.at('15:00', day=23)
    assert len(pc.done) == 1


def test_skipping_can_be_undone(client, pc):
    path = f'/api/schedules/{add().id}'
    change = MIDNIGHT | {'time': '14:00'}

    client.put(path, json=change | {'skip_next': True})
    assert client.put(path, json=change).json()['next_day'] == '2026-12-21'

    pc.at('15:00')
    assert len(pc.done) == 1


def test_a_schedule_for_one_day_can_be_skipped(client):
    change = MIDNIGHT | {'time': '14:00', 'days': [0], 'skip_next': True}
    created = client.post('/api/schedules', json=change).json()
    assert created['next_day'] == '2026-12-28'


def test_skipping_during_the_countdown_only_stops_that(client, pc):
    schedule = add()
    pc.at('13:57')
    [view] = client.get('/api/schedules').json()['schedules']
    assert view['next_day'] == '2026-12-21'

    change = MIDNIGHT | {'time': '14:00', 'skip_next': True}
    answer = client.put(f'/api/schedules/{schedule.id}', json=change).json()

    assert (answer['skip_next'], answer['next_day']) == (False, '2026-12-22')
    assert pc.done[-1][1] == 'shutdown /a'
    pc.at('15:00', day=22)
    assert len(pc.done) == 3


def test_skipping_while_it_waits_only_stops_that(client, pc):
    change = MIDNIGHT | {'time': '23:00', 'idle_minutes': 30}
    created = client.post('/api/schedules', json=change).json()
    assert created['waiting'] is False
    for day, time in (21, '22:50'), (21, '23:15'), (21, '23:40'), (22, '00:05'):
        pc.at(time, day=day).touch()
    [view] = client.get('/api/schedules').json()['schedules']
    assert view['waiting'] is True

    path = f'/api/schedules/{created["id"]}'
    answer = client.put(path, json=change | {'skip_next': True}).json()

    expected = {'waiting': False, 'skip_next': False, 'next_day': '2026-12-22'}
    assert answer == answer | expected
    pc.at('22:00', day=22)
    assert pc.done == []
    pc.at('23:30', day=22)
    assert pc.done == [('23:00', SHUTDOWN)]


def test_after_cancelling_the_next_time_is_the_next_day(client, pc):
    path = f'/api/schedules/{add().id}'
    pc.at('13:57')
    cancel()
    pc.at('13:58')
    [view] = client.get('/api/schedules').json()['schedules']
    assert view['next_day'] == '2026-12-22'

    change = MIDNIGHT | {'time': '14:00', 'skip_next': True}
    assert client.put(path, json=change).json()['next_day'] == '2026-12-23'

    change = MIDNIGHT | {'time': '14:30'}
    assert client.put(path, json=change).json()['next_day'] == '2026-12-21'
    pc.at('14:26')
    assert pc.done[-1] == ('14:25', SHUTDOWN)


def test_a_skipped_time_that_has_passed_is_not_shown_as_skipped(client, pc):
    path = f'/api/schedules/{add().id}'
    client.put(path, json=MIDNIGHT | {'time': '14:00', 'skip_next': True})

    pc.at('14:01')

    [view] = client.get('/api/schedules').json()['schedules']
    assert (view['skip_next'], view['next_day']) == (False, '2026-12-22')


def test_removing_a_schedule_stops_its_countdown(client, pc):
    schedule = add()
    pc.at('13:57')

    assert client.delete(f'/api/schedules/{schedule.id}').status_code == 204
    pc.at('15:00', day=22)

    assert [command for _, command in pc.done] == [SHUTDOWN, 'shutdown /a']
    assert client.delete(f'/api/schedules/{schedule.id}').status_code == 404
    path = f'/api/schedules/{schedule.id}'
    assert client.put(path, json=MIDNIGHT).status_code == 404


def test_schedules_need_a_key(pc):
    client = TestClient(create_app())
    for method, path in (('GET', ''), ('POST', ''), ('PUT', '/1'), ('DELETE', '/1')):
        assert client.request(method, f'/api/schedules{path}').status_code == 401
