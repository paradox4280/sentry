// Sound, apps and screenshots.

import { call, Failed, key, RefusedKey } from './api.js';
import { $, ask, explain, isFocusLost, keepFocus, say } from './page.js';

const LOOK = 4000; // ms between two looks at the apps
const SETTLED = 1500; // ms after which an answer surely knows the changed volume
const PATIENCE = 60000; // ms after which an app is asked again before it is ended
const DOUBLE_TAP = 700; // ms in which a second tap is not a new decision

const time = new Intl.DateTimeFormat([], { timeStyle: 'short' });
const slider = $('volume');

let wanted = null; // the change of the volume that is still to be sent
let sending = false;
let changed = 0; // when the volume was last changed here
let timer = 0;
let request = 0; // counts requests, so that a late answer is not used
let asked = 0; // when the question before closing an app appeared
const closing = new Set(); // names of apps
const stubborn = new Map(); // names of apps that did not close, and when they were asked

/** Show what the answer about the state of the PC says about these controls. */
export function showControls({ volume, screenshots }) {
  $('sound').hidden = !volume;
  const isChanging = sending || slider.matches(':active') || Date.now() - changed < SETTLED;
  if (volume && !isChanging) showVolume(volume);
  $('screen').hidden = !screenshots;
  if (!screenshots) forgetPicture();
}

export function resumeControls() {
  lookAtApps();
}

export function resetControls() {
  request += 1;
  clearTimeout(timer);
  $('apps').open = false;
  $('apps').querySelector('tbody').replaceChildren();
  $('app-question').close('');
  stubborn.clear();
  forgetPicture();
  for (const id of ['sound-result', 'apps-result', 'screen-result']) say(id, '');
}

// Sound

function showVolume({ percent, muted }) {
  slider.value = percent;
  const text = muted ? `${percent}%, muted` : `${percent}%`;
  slider.setAttribute('aria-valuetext', text);
  $('volume-text').textContent = muted ? 'Muted' : text;
  $('mute').setAttribute('aria-pressed', muted);
}

/** Moving the slider asks for more changes than Sentry can answer, so skip some. */
async function changeVolume(change) {
  wanted = { ...wanted, ...change };
  if (sending) return;
  sending = true;
  say('sound-result', '');
  try {
    while (wanted) {
      const body = wanted;
      wanted = null;
      const answer = await call('/api/volume', { method: 'PUT', body });
      if (!wanted && !slider.matches(':active')) showVolume(answer);
    }
  } catch (error) {
    wanted = null;
    explain('sound-result', error);
  } finally {
    sending = false;
    changed = Date.now();
  }
}

async function pressMediaKey(button) {
  say('sound-result', '');
  try {
    await call(`/api/media/${button.dataset.media}`, { method: 'POST' });
  } catch (error) {
    explain('sound-result', error);
  }
}

// Apps

async function lookAtApps() {
  clearTimeout(timer);
  const mine = ++request;
  const isOpen = $('apps').open && !$('activity').hidden && !document.hidden;
  if (!key || !isOpen) return;
  try {
    const apps = await call('/api/apps');
    if (mine !== request) return;
    showApps(apps);
  } catch (error) {
    if (mine !== request) return;
    // The dashboard already says when the PC does not answer.
    if (error instanceof RefusedKey || error instanceof Failed) explain('apps-result', error);
  }
  timer = setTimeout(lookAtApps, LOOK);
}

function showApps(apps) {
  const body = $('apps').querySelector('tbody');
  const focused = body.contains(document.activeElement) && document.activeElement.dataset.app;
  body.replaceChildren(...apps.map(appRow));
  // While it is closing, its button is disabled. closeApp() moves the focus afterwards.
  if (focused && !closing.has(focused)) focusApp(focused);
}

function appRow({ name, cpu_percent, memory }) {
  const row = document.createElement('tr');
  const title = document.createElement('th');
  title.scope = 'row';
  title.textContent = titleOf(name);
  row.append(title);
  row.insertCell().textContent = `${Math.round(cpu_percent)}%`;
  row.insertCell().textContent = megabytes(memory);

  const button = document.createElement('button');
  button.textContent = isStubborn(name) ? 'End now' : 'Close';
  button.setAttribute('aria-label', `${button.textContent}: ${titleOf(name)}`);
  button.dataset.app = name;
  button.disabled = closing.has(name);
  button.addEventListener('click', () => closeApp(name));
  row.insertCell().append(button);
  return row;
}

/** The user may have closed it on the PC and opened it again since then. */
function isStubborn(name) {
  return Date.now() - (stubborn.get(name) ?? -Infinity) < PATIENCE;
}

function titleOf(name) {
  return name.replace(/\.exe$/i, '');
}

function megabytes(bytes) {
  const amount = bytes / 1024 ** 2;
  if (amount < 1000) return `${Math.round(amount)} MB`;
  return `${(amount / 1024).toLocaleString([], { maximumFractionDigits: 1 })} GB`;
}

function focusApp(name) {
  const buttons = [...$('apps').querySelectorAll('button')];
  const button = buttons.find((one) => one.dataset.app === name && !one.disabled);
  (button ?? $('apps').querySelector('summary')).focus({ preventScroll: true });
}

async function closeApp(name) {
  const title = titleOf(name);
  const force = isStubborn(name);
  $('app-question-title').textContent = force ? `End ${title} now?` : `Close ${title}?`;
  $('app-question-text').textContent = force
    ? 'Unsaved work in it will be lost.'
    : 'It may ask on the PC whether to save something.';
  $('app-question-yes').textContent = force ? 'End now' : 'Close';
  asked = performance.now();
  if (!(await ask($('app-question')))) {
    // The list may have changed behind the question.
    if (isFocusLost()) focusApp(name);
    return;
  }

  closing.add(name);
  say('apps-result', `Closing ${title}…`);
  lookAtApps();
  try {
    const { message } = await call('/api/apps/close', { method: 'POST', body: { name, force } });
    stubborn.delete(name);
    if (key) say('apps-result', message);
  } catch (error) {
    if (error.status === 409) stubborn.set(name, Date.now());
    if (key) explain('apps-result', error);
  }
  closing.delete(name);
  await lookAtApps();
  if ($('apps').open && isFocusLost()) focusApp(name);
}

// The screen

async function takePicture() {
  say('screen-result', '');
  $('take-picture').disabled = true;
  try {
    const picture = await call('/api/screenshot', { blob: true });
    if (!key || $('screen').hidden) return;
    forgetPicture();
    $('picture').src = URL.createObjectURL(picture);
    const now = time.format(Date.now());
    $('picture').alt = `The screen at ${now}`;
    $('picture-time').textContent = `Taken at ${now}`;
    $('picture-box').hidden = false;
    $('take-picture').textContent = 'Take a new picture';
  } catch (error) {
    explain('screen-result', error);
  } finally {
    $('take-picture').disabled = false;
    keepFocus($('take-picture'));
  }
}

function forgetPicture() {
  if ($('picture-box').hidden) return;
  URL.revokeObjectURL($('picture').src);
  $('picture').removeAttribute('src');
  $('picture-box').hidden = true;
  $('take-picture').textContent = 'Show the screen';
}

slider.addEventListener('input', () => {
  const change = { percent: slider.valueAsNumber, muted: false };
  showVolume(change);
  changeVolume(change);
});
$('mute').addEventListener('click', () => {
  changeVolume({ muted: $('mute').getAttribute('aria-pressed') !== 'true' });
});
for (const button of document.querySelectorAll('[data-media]')) {
  button.addEventListener('click', () => pressMediaKey(button));
}
$('apps').addEventListener('toggle', lookAtApps);
$('app-question-yes').addEventListener('click', (event) => {
  // This button can appear right under a double tap on the one before it.
  if (performance.now() - asked < DOUBLE_TAP) event.preventDefault();
});
$('take-picture').addEventListener('click', takePicture);
$('full-size').addEventListener('click', () => {
  const isFull = $('picture-frame').classList.toggle('is-full');
  $('full-size').setAttribute('aria-pressed', isFull);
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) lookAtApps();
});
