// The settings page: connecting a phone, the network, the Telegram bot and the API key.

import { call, changeKey, forgetKey, isRemembered, key, RefusedKey } from './api.js';
import { $, ask, explain, keepFocus, say } from './page.js';
import { closeSchedules, setUpSchedules, showSchedules } from './schedules.js';
import { closeUpdates, openUpdates, setUpUpdates } from './updates.js';

const LOOK = 3000; // ms between two looks at the settings
const RESTART = 20000; // ms that a restart may take
const MOVE = 4000; // ms until Sentry surely has left its old port
const QUIET_ZONE = 4; // modules of white that a QR code needs around it

const ONLY_THIS_PC = '127.0.0.1';
const NETWORK = '0.0.0.0';

const time = new Intl.DateTimeFormat([], { timeStyle: 'short' });
const day = new Intl.DateTimeFormat([], { dateStyle: 'medium' });
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const form = $('settings-form');
const { host, port, screenshots, bot, token, users, notify } = form.elements;
const alerts = [...form.elements.alert];
const fields = [
  [host, 'value'],
  [port, 'value'],
  [screenshots, 'checked'],
  [bot, 'checked'],
  [users, 'value'],
  [notify, 'checked'],
  ...alerts.map((box) => [box, 'checked']),
];

let view = null; // the last answer, which the fields follow until they are edited
let timer = 0;
let request = 0; // counts requests, so that a late answer is not used
let expiry = 0;

export function openSettings() {
  view = null;
  look();
  openUpdates();
}

export function closeSettings() {
  clearTimeout(timer);
  request += 1;
  view = null;
  hideCode();
  $('new-key-question').close('');
  closeSchedules();
  closeUpdates();
  for (const id of ['settings-problem', 'connect-result', 'devices-result', 'key-result']) {
    say(id, '');
  }
  say('settings-result', '');
  $('devices').hidden = true;
  $('settings-body').hidden = true;
}

async function look() {
  clearTimeout(timer);
  const mine = ++request;
  try {
    const answer = await call('/api/settings');
    if (mine !== request) return;
    if (view) show(answer);
    else showAll(answer);
  } catch (error) {
    if (mine !== request) return;
    if (error instanceof RefusedKey) return explain('settings-problem', error);
    const reason = error.status === 429 ? error.message : 'Sentry did not answer.';
    if (!view) say('settings-problem', `${reason} This page keeps trying.`);
  }
  if (!document.hidden) timer = setTimeout(look, LOOK);
}

/** After a change that does not belong to the form. */
async function lookAgain() {
  // The end of a save shows everything anyway.
  if (view && !$('settings-fields').disabled) await look();
}

// Showing the settings

/** Show an answer, but leave the fields alone that were edited. */
function show(answer) {
  const old = view && fieldValues(view);
  const known = view?.devices.map((device) => device.id);
  view = answer;
  const isOther = ![ONLY_THIS_PC, NETWORK].includes(answer.host);
  $('other-host').hidden = !isOther;
  if (isOther) {
    $('other-host').querySelector('input').value = answer.host;
    $('other-host').querySelector('span').textContent = `Only at the address ${answer.host}`;
  }
  for (const [index, value] of fieldValues(answer).entries()) {
    const [field, property] = fields[index];
    // Settings can also change on another device. Saving must not undo that.
    if (!old || field[property] === old[index]) field[property] = value;
  }
  token.required = !answer.bot.has_token;
  say(
    'token-help',
    answer.bot.has_token
      ? 'A token is saved. Only fill this in to replace it.'
      : 'Send /newbot to @BotFather in Telegram to get one.',
  );
  $('not-encrypted').hidden = answer.https;
  $('pictures-not-encrypted').hidden = answer.https;
  screenshots.disabled = !answer.screenshots && !answer.is_on_this_pc;
  $('screenshots-elsewhere').hidden = !screenshots.disabled;
  say('settings-problem', answer.problem ?? '');
  showAddresses(answer);
  showSchedules(answer.schedules);
  showDevices(answer.devices, known);
  showChoices();
  $('settings-body').hidden = false;
}

/** What the fields show for these settings, in the same order. */
function fieldValues({ host, port, screenshots, bot }) {
  return [
    host,
    String(port),
    screenshots,
    bot.enabled,
    bot.allowed_users.join(' '),
    bot.notify_on_start,
    ...alerts.map((box) => bot.alerts.includes(box.value)),
  ];
}

function isEdited() {
  if (!view) return false;
  const values = fieldValues(view);
  const isChanged = fields.some(([field, property], index) => field[property] !== values[index]);
  return isChanged || token.value !== '' || document.querySelector('dialog[open]') !== null;
}

/** Show an answer in all fields, also in those that were edited. */
function showAll(answer) {
  view = null;
  token.value = '';
  show(answer);
}

function describeBot({ enabled, state, name, allowed_users }) {
  if (!enabled) return '';
  switch (state) {
    case 'connecting':
      return 'Connecting to Telegram…';
    case 'online':
      return allowed_users.length
        ? `The bot is online as @${name}.`
        : `The bot is online as @${name}, but nobody may use it yet.`;
    case 'refused':
      return 'Telegram does not accept the token. Copy it from @BotFather again.';
    default:
      return 'The bot stopped because of an error. The log on the PC says more.';
  }
}

function showAddresses({ addresses, host }) {
  const canConnect = addresses.length > 0;
  const isOffline = !canConnect && [NETWORK, '::'].includes(host);
  $('connect').hidden = !canConnect;
  $('offline').hidden = !isOffline;
  $('cannot-connect').hidden = canConnect || isOffline;
  if (!canConnect) hideCode();

  const shown = [...$('address').options].map((option) => option.value);
  if (shown.join() !== addresses.join()) {
    const chosen = $('address').value;
    $('address').replaceChildren(...addresses.map((address) => new Option(address)));
    if (addresses.includes(chosen)) $('address').value = chosen;
  }
  $('address-row').hidden = addresses.length < 2;
}

/** @param {string[] | undefined} known the IDs of the devices that were shown before */
function showDevices(devices, known) {
  const added = known && devices.find((device) => !known.includes(device.id));
  if (added && !$('code').hidden) {
    hideCode();
    say('connect-result', `Signed in: ${added.name}.`);
  }

  // The answer to signing out the last one stays in view.
  $('devices-section').hidden = !devices.length && !$('devices-result').textContent;
  const ids = devices.map((device) => device.id);
  if (known && !$('devices').hidden && ids.join() === known.join()) {
    for (const device of devices) say(`device-${device.id}`, describeUse(device));
    return;
  }
  $('devices').hidden = false;
  $('devices').replaceChildren(...devices.map(deviceItem));
}

function deviceItem(device) {
  const item = document.createElement('li');
  const name = document.createElement('strong');
  const use = document.createElement('span');
  name.textContent = device.name;
  use.id = `device-${device.id}`;
  use.className = 'amount';
  use.textContent = describeUse(device);
  item.append(name, use);
  if (!device.is_this) {
    const button = document.createElement('button');
    button.textContent = 'Sign out';
    button.setAttribute('aria-label', `Sign out ${device.name}, ${use.textContent}`);
    button.addEventListener('click', () => removeDevice(device, button));
    item.append(button);
  }
  return item;
}

function describeUse(device) {
  if (device.is_this) return 'This device';
  const days = Math.floor((Date.now() / 1000 - device.last_seen) / 86400);
  if (days < 1) return 'Used in the last 24 hours';
  return `Last used on ${day.format(device.last_seen * 1000)}`;
}

async function removeDevice(device, button) {
  say('devices-result', '');
  button.disabled = true;
  try {
    await call(`/api/devices/${device.id}`, { method: 'DELETE' });
    if (view) say('devices-result', `Signed out: ${device.name}.`);
  } catch (error) {
    if (view) explain('devices-result', error);
  }
  await lookAgain();
  button.disabled = false;
  keepFocus(button.isConnected ? button : $('devices-title'));
}

/** Show what belongs to the choices in the form. */
function showChoices() {
  $('bot-fields').hidden = !bot.checked;
  $('bot-fields').disabled = !bot.checked;
  say('bot-state', bot.checked ? describeBot(view.bot) : '');
  $('loses-connection').hidden = !losesConnection(host.value);
  $('changes-port').hidden = !view.addresses.length || Number(port.value) === view.port;

  const isList = /^[\s,;]*([1-9]\d{0,14}([\s,;]+|$))*$/.test(users.value);
  users.setCustomValidity(isList ? '' : 'Use only numbers, with spaces between them.');
}

/** Does the change to this host cut off the device that shows the page? */
function losesConnection(newHost) {
  return newHost === ONLY_THIS_PC && view.host !== ONLY_THIS_PC && !isOnThisPC();
}

function isOnThisPC() {
  return ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
}

// Connecting a phone

async function showCode() {
  say('connect-result', '');
  $('show-code').disabled = true;
  try {
    const address = encodeURIComponent($('address').value);
    const code = await call(`/api/connect?address=${address}`, { method: 'POST' });
    if (!view) return; // the page was closed
    drawCode(code.qr);
    $('code-address').textContent = code.address;
    const end = time.format(Date.now() + code.seconds * 1000);
    $('code-end').textContent = `The code signs in one device, until ${end}.`;
    $('code').hidden = false;
    $('show-code').textContent = 'Show another code';
    clearTimeout(expiry);
    expiry = setTimeout(() => {
      hideCode();
      say('connect-result', 'The code has expired.');
    }, code.seconds * 1000);
  } catch (error) {
    hideCode();
    explain('connect-result', error);
  } finally {
    $('show-code').disabled = false;
    keepFocus($('show-code'));
  }
}

function hideCode() {
  clearTimeout(expiry);
  $('code').hidden = true;
  $('qr').replaceChildren();
  $('show-code').textContent = 'Show QR code';
}

/** @param {string[]} rows the modules of the code, 1 is dark */
function drawCode(rows) {
  const size = rows.length + 2 * QUIET_ZONE;
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  const runs = rows.flatMap((row, y) =>
    [...row.matchAll(/1+/g)].map(
      ({ 0: run, index: x }) =>
        `M${x + QUIET_ZONE} ${y + QUIET_ZONE}h${run.length}v1h-${run.length}z`,
    ),
  );
  path.setAttribute('d', runs.join(''));
  $('qr').setAttribute('viewBox', `0 0 ${size} ${size}`);
  $('qr').replaceChildren(path);
}

// Saving

function changes() {
  const change = {
    host: host.value,
    port: Number(port.value),
    screenshots: screenshots.checked,
    bot_enabled: bot.checked,
    allowed_users: view.bot.allowed_users,
    notify_on_start: view.bot.notify_on_start,
    alerts: view.bot.alerts,
  };
  if (bot.checked) {
    change.allowed_users = (users.value.match(/\d+/g) ?? []).map(Number);
    change.notify_on_start = notify.checked;
    change.alerts = alerts.filter((box) => box.checked).map((box) => box.value);
    if (token.value.trim()) change.bot_token = token.value.trim();
  }
  return change;
}

async function save(event) {
  event.preventDefault();
  // Stop looking, or the answers would get mixed up with the restart.
  clearTimeout(timer);
  const mine = ++request;
  const isOpen = () => mine === request;
  $('settings-fields').disabled = true;
  say('settings-result', 'Saving…');
  try {
    const latest = await call('/api/settings');
    if (!isOpen()) return;
    show(latest);
    const change = changes();
    const isLeaving = losesConnection(change.host);
    const isMoving = change.port !== latest.port && portOfPage() === latest.port;
    const saved = await call('/api/settings', { method: 'PUT', body: change });
    if (saved.restarting) {
      if (isOpen()) say('settings-result', 'Sentry is restarting…');
      const move = isMoving && !isLeaving && (() => moveTo(change.port, saved.code, isOpen()));
      await waitForRestart(move, isLeaving, isOpen);
    } else if (isOpen()) {
      showAll(latest);
      say('settings-result', 'Nothing has changed.');
    }
  } catch (error) {
    if (isOpen()) explain('settings-result', error);
  } finally {
    $('settings-fields').disabled = false;
    if (isOpen()) {
      keepFocus(form.querySelector('button.primary'));
      timer = setTimeout(look, LOOK);
    }
  }
}

/** Browsers leave out the usual port. */
function portOfPage() {
  return Number(location.port || { 'http:': 80, 'https:': 443 }[location.protocol]);
}

/**
 * @param {false | () => void} move goes to the new port, if there is one
 * @param {boolean} isLeaving will Sentry stop answering this device?
 * @param {() => boolean} isOpen are the settings still on the screen?
 */
async function waitForRestart(move, isLeaving, isOpen) {
  const start = Date.now();
  while (Date.now() - start < RESTART) {
    await pause(500);
    try {
      const answer = await call('/api/settings');
      if (answer.restarting) continue;
      if (!isOpen()) return;
      const canNowConnect = !view.addresses.length && answer.addresses.length;
      showAll(answer);
      if (answer.problem) say('settings-result', '');
      else if (canNowConnect) say('settings-result', 'Saved. You can connect a phone now.');
      else say('settings-result', 'Saved.');
      return;
    } catch (error) {
      if (error instanceof RefusedKey) throw error;
      if (Date.now() - start < MOVE) continue;
      if (isLeaving) break;
      if (move && key) return move();
    }
  }
  if (!isOpen()) return;
  say(
    'settings-result',
    isLeaving
      ? 'Saved. Only the PC itself can open Sentry now.'
      : 'Saved, but Sentry does not answer here any more. Look at it on the PC.',
  );
}

/** Another port is another site to the browser, which has to sign in there again. */
function moveTo(newPort, code, toSettings) {
  const link = new URLSearchParams({ code });
  if (toSettings) link.set('page', 'settings');
  if (!isRemembered()) link.set('session', '');
  // Another program may use the old port next, and could read a key that stays there.
  forgetKey();
  location.replace(`${location.protocol}//${location.hostname}:${newPort}/#${link}`);
}

// A new API key

async function makeKey() {
  say('key-result', '');
  $('new-key').disabled = true;
  try {
    await changeKey();
    hideCode(); // it does not work any more
    say('key-result', 'Done. All other devices are signed out.');
  } catch (error) {
    explain('key-result', error);
  } finally {
    $('new-key').disabled = false;
    keepFocus($('new-key'));
  }
}

setUpSchedules(lookAgain);
setUpUpdates(isEdited);
form.addEventListener('submit', save);
form.addEventListener('input', () => {
  showChoices();
  say('settings-result', '');
});
$('show-code').addEventListener('click', showCode);
$('address').addEventListener('change', () => {
  if (!$('code').hidden) showCode();
});
$('new-key').addEventListener('click', async () => {
  if (await ask($('new-key-question'))) makeKey();
});
document.addEventListener('visibilitychange', () => {
  const isOpen = key && !$('settings-page').hidden && !$('settings-fields').disabled;
  if (isOpen && !document.hidden) look();
});
