// Installing a newer version of Sentry, in the settings.

import { call } from './api.js';
import { $, explain, isAnswer, keepFocus, say } from './page.js';

const LOOK = 1000; // ms between two looks while an update is installed
const START = 180000; // ms that the new version may take before it answers

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let request = 0; // counts requests, so that a late answer is not used
let isEdited = () => false;

/** @param {() => boolean} callback is there anything that a reload would lose? */
export function setUpUpdates(callback) {
  isEdited = callback;
}

export async function openUpdates() {
  const mine = ++request;
  say('update-text', 'Looking for a newer version…');
  try {
    const answer = await call('/api/update');
    if (mine !== request) return;
    show(answer);
    if (answer.state !== 'idle') await follow(answer.version);
  } catch (error) {
    if (mine !== request) return;
    say('update-text', '');
    explain('update-result', error);
  }
}

export function closeUpdates() {
  request += 1;
  for (const id of ['update-text', 'update-help', 'update-result']) say(id, '');
  for (const id of ['install', 'update-progress', 'update-link']) $(id).hidden = true;
}

function show({ version, latest, can_install: canInstall, state, percent, problem }) {
  const isIdle = state === 'idle';
  say(
    'update-text',
    latest
      ? `Sentry ${latest} is available. This is version ${version}.`
      : `This is version ${version}, the newest one.`,
  );
  $('update-link').hidden = !latest;
  $('install').hidden = !(latest && canInstall && isIdle);
  $('install').textContent = `Install Sentry ${latest}`;
  say('update-help', helpFor(latest, canInstall, isIdle));
  $('update-progress').hidden = state !== 'downloading';
  $('update-progress').value = percent;
  if (state === 'downloading') say('update-result', 'Downloading…');
  else if (state === 'starting') sayStarting();
  else say('update-result', problem ?? '');
}

function helpFor(latest, canInstall, isIdle) {
  if (!latest || !isIdle) return '';
  return canInstall
    ? 'Sentry restarts, which takes about a minute. If the new version does not start, this one keeps running.'
    : 'Sentry runs from source here, so it cannot update itself.';
}

function sayStarting() {
  $('update-progress').hidden = true;
  say('update-result', 'The new version is starting. This can take a minute…');
}

async function install() {
  const mine = ++request;
  $('install').disabled = true;
  say('update-result', '');
  try {
    const { version } = await call('/api/update');
    await call('/api/update', { method: 'POST' });
    if (mine === request) await follow(version);
  } catch (error) {
    if (mine === request) explain('update-result', error);
  } finally {
    $('install').disabled = false;
    if (mine === request) keepFocus($('install').hidden ? $('update-title') : $('install'));
  }
}

/** @param {string} before the version that is being replaced */
async function follow(before) {
  const mine = request;
  let lastAnswer = Date.now();
  while (mine === request) {
    try {
      const answer = await call('/api/update');
      if (mine !== request) return;
      if (answer.version !== before) return welcome(answer);
      show(answer);
      if (answer.state === 'idle') return;
      lastAnswer = Date.now();
    } catch (error) {
      if (mine !== request) return;
      if (isAnswer(error)) {
        $('update-progress').hidden = true;
        $('install').hidden = false;
        throw error;
      }
      // Go on in any case. The screen of a phone may just have been off for a while.
      if (Date.now() - lastAnswer < START) sayStarting();
      else say('update-result', 'Sentry does not answer any more. Look at it on the PC.');
    }
    await pause(LOOK);
  }
}

function welcome(answer) {
  // The new version may have another page.
  if (!isEdited()) return location.reload();
  show(answer);
  say('update-result', 'Installed. Reload this page after you have saved your changes.');
}

$('install').addEventListener('click', install);
