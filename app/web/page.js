// What all parts of the page need.

import { Failed, RefusedKey } from './api.js';

export const $ = (id) => document.getElementById(id);

let onRefused = () => {};

/** @param {() => void} callback what to do when Sentry refuses the key */
export function whenRefused(callback) {
  onRefused = callback;
}

/** Only write changes, or a screen reader would repeat them. */
export function say(id, text) {
  if ($(id).textContent !== text) $(id).textContent = text;
}

export function explain(id, error) {
  if (error instanceof RefusedKey) onRefused();
  else if (error instanceof Failed) say(id, error.message);
  else say(id, 'Sentry did not answer. Check that it is still running.');
}

/** Did Sentry itself answer, but with an error? */
export function isAnswer(error) {
  return error instanceof RefusedKey || error instanceof Failed;
}

/** Disabling or removing an element takes the focus from it. */
export function isFocusLost() {
  const { activeElement: element, body } = document;
  // Right after a dialog has closed, its button still seems to have the focus.
  return element === body || !element.getClientRects().length;
}

export function keepFocus(button) {
  if (isFocusLost()) button.focus({ preventScroll: true });
}

/** Open a dialog and return whether the answer was yes. */
export function ask(dialog) {
  dialog.returnValue = '';
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.onclose = () => resolve(dialog.returnValue === 'yes');
  });
}
