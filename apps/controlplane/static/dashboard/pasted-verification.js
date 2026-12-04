/* Complete pasted verification codes submit once; no clipboard contents are stored. */
function normalized(value, kind) {
  const code = value.trim().replace(/\s/g, '');
  const valid = kind === 'email' ? /^(?:[0-9]{8}|[A-HJ-NP-Z2-9]{8})$/i.test(code)
    : /^\d{6}$/.test(code) || kind === 'mfa' && /^[a-f0-9]{16}$/i.test(code);
  return valid ? (kind === 'email' ? code.toUpperCase() : code.toLowerCase()) : null;
}

const bound = new WeakSet();
for (const input of document.querySelectorAll('[data-paste-verification]')) {
  const form = input.form;
  if (!form) continue;
  if (!bound.has(form)) {
    bound.add(form);
    form.addEventListener('submit', event => {
      if (form.dataset.verificationSubmitting === '1') {
        event.preventDefault(); event.stopImmediatePropagation(); return;
      }
      form.dataset.verificationSubmitting = '1';
      const button = form.querySelector('button[type=submit]');
      if (button) button.disabled = true;
    }, { capture: true });
  }
  input.addEventListener('paste', event => {
    const code = normalized(event.clipboardData?.getData('text') || '', input.dataset.pasteVerification);
    if (!code || form.dataset.verificationSubmitting === '1') return;
    event.preventDefault();
    input.value = code;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    queueMicrotask(() => {
      if (form.dataset.verificationSubmitting !== '1' && form.reportValidity()) form.requestSubmit();
    });
  });
}
