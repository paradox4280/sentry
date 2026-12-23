import {
  call,
  dropKey,
  Failed,
  forgetKey,
  KEY,
  keepKey,
  key,
  PATIENCE,
  isRemembered,
  RefusedKey,
  signInDevice,
} from './api.js';
import { Chart } from './chart.js';
import { resetControls, resumeControls, showControls } from './controls.js';
import { $, say, whenRefused } from './page.js';
import { closeSettings, openSettings } from './settings.js';

const POLL = 2000; // ms between two looks at the PC
const DOUBLE_TAP = 700; // ms in which a second tap is not a new decision
const HISTORY = 5 * 60 * 1000; // ms of CPU and memory to keep
const ALMOST_FULL = 90; // percent

const time = new Intl.DateTimeFormat([], { timeStyle: 'short' });
const seconds = new Intl.DateTimeFormat([], { timeStyle: 'medium' });

const UNSAVED = 'Unsaved work will be lost.';
const POWER = {
  shutdown: {
    ask: 'Shut down',
    state: 'Shutting down',
    cancel: 'Cancel shutdown',
    over: 'Shut down',
  },
  reboot: { ask: 'Reboot', state: 'Rebooting', cancel: 'Cancel reboot', over: 'Rebooting' },
  logoff: { ask: 'Log off', state: 'Logging off', isAtOnce: true },
  sleep: {
    ask: 'Sleep',
    title: (name) => `Put ${name} to sleep?`,
    warning: 'Sentry cannot wake it up again.',
    isAtOnce: true,
    state: 'Going to sleep',
    cancel: 'Cancel sleep',
    over: 'Asleep',
  },
};

let points = []; // { time, cpu, memory }
let status = null; // the last answer
let seen = 0; // when it came
let due = null; // when the scheduled shutdown or reboot happens
let asked = 0; // when the question before a shutdown appeared
let sentToSleep = -Infinity; // when the PC was last told to sleep from here
let elsewhere = false; // Windows has a shutdown scheduled that Sentry does not know about
let failures = 0;
let timer = 0;
let request = 0; // counts requests, so that a late answer cannot replace a newer one

const charts = {
  cpu: new Chart($('cpu'), { title: 'CPU', field: 'cpu', window: HISTORY, gap: 4 * POLL }),
  memory: new Chart($('memory'), {
    title: 'Memory',
    field: 'memory',
    window: HISTORY,
    gap: 4 * POLL,
  }),
};

async function refresh() {
  clearTimeout(timer);
  if (!key) return; // signed out in the meantime
  if (status && Date.now() - seen > PATIENCE) showOld();
  const mine = ++request;
  try {
    const answer = await call('/api/status');
    if (mine !== request) return;
    failures = 0;
    show(answer);
  } catch (error) {
    if (mine !== request) return;
    if (error instanceof RefusedKey) return refuse();
    failures += 1;
    if (error.status === 429) showAway(error.message);
    // One quick failure can be a hiccup.
    else if (failures > 1 || Date.now() - seen > PATIENCE) showAway();
  }
  if (!document.hidden) timer = setTimeout(refresh, POLL);
}

// Text

function plural(count, unit) {
  return `${count} ${unit}${count === 1 ? '' : 's'}`;
}

function duration(total) {
  const parts = [
    [Math.floor(total / 86400), 'day'],
    [Math.floor(total / 3600) % 24, 'hour'],
    [Math.floor(total / 60) % 60, 'minute'],
  ].filter(([count]) => count > 0);
  return parts.length
    ? parts.slice(0, 2).map(([count, unit]) => plural(count, unit)).join(' ')
    : 'less than a minute';
}

function gigabytes(bytes) {
  const amount = bytes / 1024 ** 3;
  return amount.toLocaleString([], { maximumFractionDigits: amount < 100 ? 1 : 0 });
}

function notice(text) {
  $('notice').textContent = text;
}

// Showing an answer

function show(answer) {
  // The PC has restarted, so a shutdown from before is over.
  if (status && answer.uptime_seconds < status.uptime_seconds) elsewhere = false;
  status = answer;
  seen = Date.now();
  $('dashboard').hidden = false;
  $('activity').classList.remove('is-stale');

  document.title = `${inSettings() ? 'Settings - ' : ''}${answer.hostname} - Sentry`;
  $('host').textContent = answer.hostname;
  $('system').textContent = `${answer.os}, on for ${duration(answer.uptime_seconds)}`;
  $('version').textContent = `Sentry ${answer.version}`;

  points.push({ time: seen, cpu: answer.cpu_percent, memory: answer.memory.percent });
  points = points.filter((point) => point.time > seen - HISTORY);
  charts.cpu.show(points, '');
  charts.memory.show(
    points,
    `${gigabytes(answer.memory.used)} of ${gigabytes(answer.memory.total)} GB`,
  );
  if ($('history').open) showTable();

  showStorage(answer.disks);
  showBattery(answer.battery);
  showControls(answer);
  showGuard();
}

function showTable() {
  const rows = points
    .filter((_, index) => (points.length - 1 - index) % 5 === 0)
    .reverse()
    .map((point) => {
      const row = document.createElement('tr');
      for (const text of [
        seconds.format(point.time),
        `${Math.round(point.cpu)}%`,
        `${Math.round(point.memory)}%`,
      ]) {
        row.insertCell().textContent = text;
      }
      return row;
    });
  $('history').querySelector('tbody').replaceChildren(...rows);
}

function meter(name, amount, percent, warning) {
  const item = document.createElement('li');
  const label = document.createElement('strong');
  const detail = document.createElement('span');
  const bar = document.createElement('div');
  const fill = document.createElement('div');

  label.textContent = name;
  detail.className = 'amount';
  detail.textContent = amount;
  if (warning) {
    const alert = document.createElement('span');
    alert.className = 'warning';
    alert.textContent = `⚠ ${warning}, `;
    detail.prepend(alert);
    item.className = 'is-low';
  }
  bar.className = 'meter';
  bar.setAttribute('role', 'meter');
  bar.setAttribute('aria-label', name);
  bar.setAttribute('aria-valuenow', Math.round(percent));
  bar.setAttribute('aria-valuetext', detail.textContent);
  fill.style.width = `${percent}%`;
  bar.append(fill);
  item.append(label, detail, bar);
  return item;
}

function showStorage(disks) {
  $('storage').replaceChildren(
    ...disks.map((disk) =>
      meter(
        disk.mount,
        `${gigabytes(disk.total - disk.used)} GB free of ${gigabytes(disk.total)} GB`,
        disk.percent,
        disk.percent >= ALMOST_FULL && 'Almost full',
      ),
    ),
  );
}

function showBattery(battery) {
  $('battery').hidden = !battery;
  if (!battery) return;
  const low = battery.percent <= 20 && !battery.charging;
  const text = `${Math.round(battery.percent)}%${battery.charging ? ', charging' : ''}`;
  $('battery')
    .querySelector('ul')
    .replaceChildren(meter('Charge', text, battery.percent, low && 'Low'));
}

// The padlock, the countdown and the buttons under them

function setGuard({ title, detail = '', locked, counting = false, away = false, cancel = '' }) {
  say('state', title);
  $('state-detail').textContent = detail;
  $('padlock').classList.toggle('is-counting', counting);
  $('padlock').classList.toggle('is-away', away);
  $('padlock').classList.toggle('is-locked', locked);
  $('countdown').hidden = !counting;
  $('controls').hidden = away;
  $('power').hidden = counting;
  $('cancel').hidden = !cancel;
  $('cancel').textContent = cancel;
}

function showGuard() {
  const { locked, scheduled } = status;
  $('lock').disabled = locked === true;

  if (scheduled) {
    elsewhere = false;
    const left = scheduled.seconds_left; // 0 while Windows is closing everything
    const { state, cancel, warning = UNSAVED } = POWER[scheduled.action];
    // Keep the end steady: every answer rounds the time left a little differently.
    const end = seen + left * 1000;
    if (due === null || (left && Math.abs(due - end) > 1500)) due = end;
    setGuard({
      title: left ? `${state} at ${time.format(due)}` : state,
      detail: left ? warning : '',
      locked: locked !== false,
      counting: true,
      cancel: left ? cancel : '',
    });
    tick();
    return;
  }

  due = null;
  setGuard({
    title: { true: 'Locked', false: 'Unlocked' }[locked] ?? 'On',
    detail: elsewhere ? 'A shutdown or reboot is already scheduled.' : '',
    locked: locked !== false,
    cancel: elsewhere ? 'Cancel it' : '',
  });
}

/** Until an answer comes, do not pass off an old state as the present one. */
function showOld() {
  if ($('padlock').classList.contains('is-away')) return;
  $('activity').classList.add('is-stale');
  $('padlock').classList.add('is-away');
  $('state').textContent = `Last seen at ${time.format(seen)}`;
}

/** @param {string} reason why there is no answer, if Sentry said it */
function showAway(reason = '') {
  $('activity').classList.add('is-stale');
  const action = status?.scheduled?.action;
  let title = `No answer from ${status?.hostname ?? 'this PC'}`;
  let detail = status ? `Last seen at ${time.format(seen)}. ` : '';
  // It only surely happened if the PC still answered just before it.
  if (action && due - seen < PATIENCE && Date.now() > due - POLL) {
    title = POWER[action].over;
  } else if (action) {
    detail += `${POWER[action].ask} was set for ${time.format(due)}. `;
  }
  // It still answers for a moment, but not for long.
  if (seen - sentToSleep < PATIENCE) title = 'Asleep';
  if (reason) [title, detail] = ['Sentry is not letting you in', `${reason} `];
  setGuard({ title, detail: `${detail}This page keeps trying.`, locked: true, away: true });
  $('dashboard').hidden = false;
}

function tick() {
  if (due === null || $('countdown').hidden) return;
  const left = Math.max(0, Math.ceil((due - Date.now()) / 1000));
  const hours = Math.floor(left / 3600);
  const minutes = String(Math.floor(left / 60) % 60).padStart(2, '0');
  const rest = `${minutes}:${String(left % 60).padStart(2, '0')}`;
  $('countdown').textContent = hours ? `${hours}:${rest}` : rest;
  $('countdown').classList.toggle('long', hours > 0);

  const fuse = $('padlock').querySelector('.fuse');
  fuse.style.strokeDashoffset = 100 * (1 - Math.min(left / status.scheduled.delay, 1));
}

// Doing something

async function act(path, button) {
  notice('');
  button.disabled = true;
  try {
    await call(path, { method: 'POST' });
    if (path === '/api/cancel') elsewhere = false;
    if (path === '/api/sleep') sentToSleep = Date.now();
    return true;
  } catch (error) {
    if (error instanceof RefusedKey) refuse();
    else if (error.status === 409) elsewhere = true;
    else if (error instanceof Failed) notice(error.message);
    else notice('Sentry did not answer, so it is not certain that this worked.');
    return false;
  } finally {
    button.disabled = false;
    if (key) await refresh();
    passFocus(button);
  }
}

/** Disabling or hiding a button takes the focus from it, so give it to the next one. */
function passFocus(button) {
  if (document.activeElement !== document.body) return;
  for (const next of [$('cancel'), button, ...$('controls').querySelectorAll('button')]) {
    next.focus({ preventScroll: true });
    if (document.activeElement === next) return;
  }
}

/** The chosen delay in minutes, or null when the number typed in is no good. */
function chosenDelay() {
  const { value } = $('confirm').querySelector('[name=when]:checked');
  if (value !== 'other') return Number(value);
  return $('minutes').validity.valid ? $('minutes').valueAsNumber : null;
}

function describeChoice(action) {
  const { ask } = POWER[action];
  const other = $('confirm').querySelector('[name=when]:checked').value === 'other';
  $('minutes-row').hidden = !other;
  $('minutes').disabled = !other;

  const minutes = chosenDelay();
  // An empty or wrong number must never mean "now".
  $('confirm-yes').disabled = minutes === null;
  if (minutes === null) $('confirm-yes').textContent = ask;
  else if (minutes === 0) $('confirm-yes').textContent = `${ask} now`;
  else $('confirm-yes').textContent = `${ask} in ${duration(minutes * 60)}`;
}

function askPower(action, button) {
  const dialog = $('confirm');
  const { ask, title, warning = UNSAVED, isAtOnce = false } = POWER[action];
  $('confirm-title').textContent = title?.(status.hostname) ?? `${ask} ${status.hostname}?`;
  $('confirm-warning').textContent = warning;
  $('when').hidden = isAtOnce;
  dialog.querySelector('[name=when][value="0"]').checked = true;
  describeChoice(action);

  dialog.returnValue = '';
  dialog.oninput = () => describeChoice(action);
  dialog.onclose = () => {
    const minutes = chosenDelay();
    if (dialog.returnValue !== 'yes' || minutes === null) return;
    act(`/api/${action}${minutes ? `?timeout=${minutes * 60}` : ''}`, button);
  };
  dialog.showModal();
  asked = performance.now();
}

// The dashboard and the settings share the page, and the part after # chooses.

function inSettings() {
  return location.hash === '#settings';
}

function showPage() {
  $('dashboard').classList.toggle('in-settings', inSettings());
  $('activity').hidden = inSettings();
  $('settings-page').hidden = !inSettings();
  $('to-dashboard').hidden = !inSettings();
  $('to-settings').hidden = inSettings();
  if (inSettings()) openSettings();
  else closeSettings();
  resumeControls();
}

async function changePage() {
  await useCode();
  if (!key) return;
  start();
  scrollTo(0, 0);
  // The link that was clicked is gone.
  if (inSettings()) $('settings-title').focus({ preventScroll: true });
  else $('to-settings').focus({ preventScroll: true });
}

// Signing in and out

/** Show Sentry, now that there is a key. */
function start(answer) {
  $('sign-in').hidden = true;
  failures = 0;
  showPage();
  if (!answer) return refresh();
  show(answer);
  timer = setTimeout(refresh, POLL);
}

/** Sign in with the code from a link, if there is one. */
async function useCode() {
  const link = new URLSearchParams(location.hash.slice(1));
  const code = link.get('code');
  if (!code) return;
  // It works once, so it is of no use in the history.
  const page = link.get('page') === 'settings' ? '#settings' : location.pathname;
  history.replaceState(null, '', page);
  try {
    // With its key, a device that is signed in already does not count as another one.
    const answer = await call('/api/sign-in', { method: 'POST', body: { code } });
    keepKey(answer.key, !link.has('session'));
  } catch (error) {
    if (key) return; // signed in already
    showSignIn(
      error instanceof RefusedKey
        ? 'This code has expired or was already used. Show a new one on the PC.'
        : 'Sentry did not answer. Try the code again.',
    );
  }
}

function showSignIn(error = '') {
  $('dashboard').hidden = true;
  $('sign-in').hidden = false;
  $('key-error').textContent = error;
  $('key').focus();
}

/** @param {string} reason why, if it was not the user who signed out */
function signOut(reason = '') {
  clearTimeout(timer);
  request += 1;
  if (reason) dropKey();
  else forgetKey();
  status = null;
  due = null;
  elsewhere = false;
  points = [];
  closeSettings();
  resetControls();
  $('confirm').close('');
  notice('');
  document.title = 'Sentry';
  showSignIn(reason);
}

function refuse() {
  signOut('This device was signed out.');
}

async function signIn(event) {
  event.preventDefault();
  const button = event.target.querySelector('button');
  button.disabled = true;
  $('key-error').textContent = '';
  const typed = $('key').value.trim();
  try {
    const answer = await call('/api/status', { using: typed });
    if ($('remember').checked) await signInDevice(typed);
    else keepKey(typed, false);
    $('key').value = '';
    start(answer);
  } catch (error) {
    $('key-error').textContent =
      error instanceof RefusedKey
        ? 'That is not the right key.'
        : error instanceof Failed
          ? error.message
          : 'Sentry did not answer. Check that it is still running.';
  } finally {
    button.disabled = false;
  }
}

$('sign-in').querySelector('form').addEventListener('submit', signIn);
$('sign-out').addEventListener('click', () => {
  // Without an answer, the device stays in the list in the settings.
  call('/api/sign-out', { method: 'POST' }).catch(() => {});
  signOut();
});
$('history').addEventListener('toggle', showTable);
$('cancel').addEventListener('click', (event) => act('/api/cancel', event.target));
$('lock').addEventListener('click', async (event) => {
  // Windows takes a moment to show the lock screen.
  if (await act('/api/lock', event.target)) setTimeout(refresh, 1200);
});
$('confirm').addEventListener('keydown', (event) => {
  // Enter in a field would press "Go back", the first button of the form. Holding Enter
  // must not get from the question to the answer.
  if (event.key !== 'Enter' || !(event.repeat || event.target.matches('input'))) return;
  event.preventDefault();
  $('confirm-yes').focus();
});
$('confirm-yes').addEventListener('click', (event) => {
  // On some screens this button appears right under a double tap on a power button.
  if (performance.now() - asked < DOUBLE_TAP) event.preventDefault();
});
for (const button of document.querySelectorAll('[data-action]')) {
  button.addEventListener('click', () => askPower(button.dataset.action, button));
}
document.addEventListener('visibilitychange', () => {
  if (key && !document.hidden) refresh();
});
window.addEventListener('storage', (event) => {
  if (event.key !== KEY) return;
  if (event.newValue) {
    // Another tab has signed in or made a new key.
    const wasSignedIn = key !== null;
    keepKey(event.newValue, true);
    if (!wasSignedIn) start();
  } else if (key) {
    signOut();
  }
});
window.addEventListener('hashchange', changePage);
setInterval(tick, 1000);

whenRefused(refuse);
await useCode();
// Older versions of Sentry kept the API key here.
if (key && isRemembered()) signInDevice(key).catch(() => {});
if (key) start();
else if ($('sign-in').hidden) showSignIn();
