/* Hookstride MFA QR + one-time recovery download; no external QR endpoint. */
import qrcode from '../vendor/qrcode.mjs';

const csrf = document.querySelector('#mfa-csrf [name=csrfmiddlewaretoken]')?.value;
const setup = document.querySelector('#generate');
const panel = document.querySelector('#enrollment');
const recovery = document.querySelector('#mfa-recovery');
const secretNode = document.querySelector('#mfa-secret');
const qrNode = document.querySelector('#mfa-qr');
const errorNode = document.querySelector('#mfa-error');
const statusNode = document.querySelector('#mfa-status');
const form = document.querySelector('#confirm');
const saveCheck = document.querySelector('#codes-saved');
const continueLink = document.querySelector('#mfa-continue');
let recoveryCodes = null;

async function submit(url, data = new FormData()) {
  const response = await fetch(url, {
    method: 'POST', cache: 'no-store', credentials: 'same-origin',
    headers: { 'X-CSRFToken': csrf }, body: data,
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Verification failed.');
  return result;
}

setup?.addEventListener('click', async () => {
  setup.disabled = true;
  errorNode.textContent = '';
  statusNode.textContent = '';
  try {
    const data = await submit('/app/mfa/setup/start/');
    // The QR is generated locally from the exact same URI returned with
    // the manual setup key. No secret is sent to an external service.
    const qr = qrcode(0, 'M');
    qr.addData(data.uri);
    qr.make();
    qrNode.innerHTML = qr.createSvgTag({
      cellSize: 5, margin: 20, alt: 'Scan this code to set up Hookstride MFA',
    });
    secretNode.textContent = data.secret;
    panel.hidden = false;
    setup.hidden = true;
    form.querySelector('input[name=code]').focus();
  } catch {
    errorNode.textContent = 'Could not begin authenticator setup. Please retry.';
    setup.disabled = false;
  }
});

document.querySelector('#copy-secret')?.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(secretNode.textContent);
    statusNode.textContent = 'Setup key copied. Do not share it.';
  } catch {
    statusNode.textContent = 'Select the key above and copy it manually.';
  }
});

form?.addEventListener('submit', async (event) => {
  event.preventDefault();
  errorNode.textContent = '';
  const button = form.querySelector('button[type=submit]');
  button.disabled = true;
  try {
    const result = await submit('/app/mfa/setup/confirm/', new FormData(form));
    recoveryCodes = Object.freeze([...result.recovery_codes]);
    // Remove the TOTP seed and SVG once enrollment is complete.
    secretNode.textContent = '';
    qrNode.replaceChildren();
    form.reset();
    panel.hidden = true;
    document.querySelector('#mfa-recovery-codes').textContent =
      recoveryCodes.join('\n');
    recovery.hidden = false;
    document.querySelector('.mfa-alternatives').hidden = true;
  } catch (err) {
    delete form.dataset.verificationSubmitting;
    errorNode.textContent = err.message || 'Invalid code. Please retry.';
    button.disabled = false;
  }
});

document.querySelector('#download-recovery')?.addEventListener('click', () => {
  if (!recoveryCodes?.length) return;
  const lines = [
    'HOOKSTRIDE — MFA RECOVERY CODES',
    'Each code is single-use. Store these securely and offline.',
    'Never share your codes with support or anyone else.',
    '',
    ...recoveryCodes,
    '',
  ];
  const blob = new Blob([lines.join('\n')], {type: 'text/plain;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'hookstride-recovery-codes.txt';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  statusNode.textContent = 'Recovery codes saved. Move the file to a secure location.';
});

saveCheck?.addEventListener('change', () => {
  const saved = saveCheck.checked;
  continueLink.classList.toggle('is-disabled', !saved);
  continueLink.setAttribute('aria-disabled', String(!saved));
});
continueLink?.addEventListener('click', (event) => {
  if (continueLink.getAttribute('aria-disabled') === 'true') {
    event.preventDefault();
  }
});
