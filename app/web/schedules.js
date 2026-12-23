// The schedules in the settings.

import { call } from './api.js';
import { $, ask, explain, isFocusLost, say } from './page.js';

const DO = {
  shutdown: 'Shut down',
  reboot: 'Reboot',
  sleep: 'Sleep',
  lock: 'Lock',
};
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]; // 0 is Monday

// Everything is in the time of the PC. UTC keeps the browser from changing it.
const clock = new Intl.DateTimeFormat([], { timeStyle: 'short', timeZone: 'UTC' });
const weekday = new Intl.DateTimeFormat([], { weekday: 'long', timeZone: 'UTC' });
const shortWeekday = new Intl.DateTimeFormat([], { weekday: 'short', timeZone: 'UTC' });
const fullDate = new Intl.DateTimeFormat([], { dateStyle: 'medium', timeZone: 'UTC' });

const form = $('schedule-question').querySelector('form');
const { action, time, idle, idle_minutes: idleMinutes } = form.elements;
const dayBoxes = [...form.elements.day];

let shown = ''; // the answer in the list
let refresh = async () => {};

/** @param {() => Promise<void>} callback shows the settings again */
export function setUpSchedules(callback) {
  refresh = callback;
}

export function showSchedules(answer) {
  const news = JSON.stringify(answer);
  if (news === shown) return;
  shown = news;
  const list = $('schedules');
  const focused = list.contains(document.activeElement) && document.activeElement.dataset.key;
  const { today, schedules } = answer;
  list.replaceChildren(...schedules.map((schedule) => scheduleItem(schedule, today)));
  list.hidden = !schedules.length;
  if (focused) focusButton(focused);
}

export function closeSchedules() {
  shown = '';
  $('schedule-question').close('');
  say('schedules-result', '');
}

// Text

const dayAt = (index) => new Date(Date.UTC(2024, 0, 1 + index)); // that was a Monday

function describeDays(days) {
  const key = days.toSorted().join('');
  if (key === '0123456') return 'Every day';
  if (key === '01234') return 'Monday to Friday';
  if (key === '56') return 'Saturday and Sunday';
  if (days.length === 1) return `Every ${weekday.format(dayAt(days[0]))}`;
  return days.toSorted().map((day) => shortWeekday.format(dayAt(day))).join(', ');
}

/** @param {string} today the date on the PC, which can be another one than here */
function describeNext(nextDay, today) {
  const distance = (Date.parse(nextDay) - Date.parse(today)) / 86400000;
  if (distance < 1) return 'today';
  if (distance === 1) return 'tomorrow';
  if (distance < 7) return weekday.format(Date.parse(nextDay));
  return fullDate.format(Date.parse(nextDay));
}

function describe(schedule, today) {
  const { days, idle_minutes: minutes, skip_next: isSkipped, next_day: nextDay } = schedule;
  const wait = minutes ? `, once nobody has used the PC for ${minutes} minutes` : '';
  if (schedule.waiting) return `${describeDays(days)}${wait}. It is waiting for that now.`;
  const next = describeNext(nextDay, today);
  const plan = isSkipped ? `The next time is left out, then ${next}` : `Next: ${next}`;
  return `${describeDays(days)}${wait}. ${plan}.`;
}

function titleOf(schedule) {
  return `${DO[schedule.action]} at ${clock.format(Date.parse(`1970-01-01T${schedule.time}Z`))}`;
}

// The list

function scheduleItem(schedule, today) {
  const item = document.createElement('li');
  const title = document.createElement('strong');
  const detail = document.createElement('span');
  const buttons = document.createElement('div');
  title.textContent = titleOf(schedule);
  detail.className = 'amount';
  detail.textContent = describe(schedule, today);
  buttons.className = 'links';
  const isSkipped = schedule.skip_next;
  const next = schedule.waiting ? 'this time' : describeNext(schedule.next_day, today);
  const skip = isSkipped ? 'Do not skip' : `Skip ${next}`;
  buttons.append(
    itemButton(schedule, 'skip', skip, () => save(schedule, { skip_next: !isSkipped })),
    itemButton(schedule, 'edit', 'Change', () => edit(schedule)),
    itemButton(schedule, 'remove', 'Remove', () => remove(schedule)),
  );
  item.append(title, detail, buttons);
  return item;
}

function itemButton(schedule, name, text, act) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'quiet';
  button.dataset.key = `${schedule.id} ${name}`;
  button.textContent = text;
  button.setAttribute('aria-label', `${text}: ${titleOf(schedule)}`);
  button.addEventListener('click', act);
  return button;
}

function focusButton(key) {
  const buttons = [...$('schedules').querySelectorAll('button')];
  const button = buttons.find((one) => one.dataset.key === key);
  (button ?? $('schedules-title')).focus({ preventScroll: true });
}

// Changing schedules

/** @param {object | null} schedule the one to change, or null for a new one */
async function save(schedule, change) {
  const { id, next_day: _, waiting: __, ...old } = schedule ?? {};
  const method = id ? 'PUT' : 'POST';
  return send(id ? `/${id}` : '', { method, body: { ...old, ...change } });
}

async function remove(schedule) {
  if (await send(`/${schedule.id}`, { method: 'DELETE' })) {
    say('schedules-result', `Removed: ${titleOf(schedule)}.`);
  }
  if (isFocusLost()) $('schedules-title').focus({ preventScroll: true });
}

async function send(path, options) {
  say('schedules-result', '');
  let worked = false;
  try {
    await call(`/api/schedules${path}`, options);
    worked = true;
  } catch (error) {
    explain('schedules-result', error);
  }
  await refresh();
  return worked;
}

async function edit(schedule) {
  const start = schedule ?? { action: 'shutdown', time: '', days: ALL_DAYS, idle_minutes: null };
  $('schedule-title').textContent = schedule ? 'Change the schedule' : 'Add a schedule';
  action.value = start.action;
  time.value = start.time;
  for (const box of dayBoxes) box.checked = start.days.includes(Number(box.value));
  idle.checked = start.idle_minutes !== null;
  idleMinutes.value = start.idle_minutes ?? 30;
  showChoices();
  const isSaved = await ask($('schedule-question'));
  if (isSaved) {
    await save(schedule, {
      action: action.value,
      time: time.value,
      days: dayBoxes.filter((box) => box.checked).map((box) => Number(box.value)),
      idle_minutes: idle.checked ? idleMinutes.valueAsNumber : null,
    });
  }
  // The list may have changed behind the question.
  if (!isFocusLost()) return;
  if (schedule) focusButton(`${schedule.id} edit`);
  else $('add-schedule').focus({ preventScroll: true });
}

function showChoices() {
  $('idle-row').hidden = !idle.checked;
  idleMinutes.disabled = !idle.checked;
  $('no-day').hidden = dayBoxes.some((box) => box.checked);
  $('save-schedule').disabled = !$('no-day').hidden;
}

for (const [index, box] of dayBoxes.entries()) {
  const name = box.nextElementSibling;
  name.textContent = shortWeekday.format(dayAt(index));
  box.setAttribute('aria-label', weekday.format(dayAt(index)));
}
form.addEventListener('input', showChoices);
form.addEventListener('keydown', (event) => {
  // Enter in a field would press "Go back", the first button of the form.
  if (event.key !== 'Enter' || !event.target.matches('input')) return;
  event.preventDefault();
  if (!$('save-schedule').disabled) form.requestSubmit($('save-schedule'));
});
$('add-schedule').addEventListener('click', () => edit(null));
