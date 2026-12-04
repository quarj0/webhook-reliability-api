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
  const kind = input.dataset.pasteVerification;
  const boxes = kind === 'email' ? form.querySelector('[data-email-code-boxes]') : null;
  const cells = boxes ? [...boxes.querySelectorAll('input')] : [];
  const emailOnly = kind === 'email';
  let lastAutoCode = null;
  function autoVerify(code) {
    if (!code || (emailOnly && code === lastAutoCode) || form.dataset.verificationSubmitting === '1') return;
    queueMicrotask(() => {
      if (form.dataset.verificationSubmitting === '1' || (emailOnly && code === lastAutoCode) ||
          normalized(input.value, kind) !== code || !form.reportValidity()) return;
      if (emailOnly) lastAutoCode = code;
      form.requestSubmit();
    });
  }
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
  if (cells.length === 8) {
    const label = form.querySelector('label[for="code"]');
    if (label) label.htmlFor = cells[0].id;
    const initial = normalized(input.value, kind);
    input.type = 'hidden';
    input.removeAttribute('autofocus');
    cells.forEach(cell => { cell.disabled = false; });
    boxes.hidden = false;
    const focusCell = index => {
      const cell = cells[index];
      if (cell) { cell.focus(); cell.select(); }
    };
    const sync = () => {
      input.value = cells.map(cell => cell.value).join('');
      autoVerify(normalized(input.value, kind));
    };
    const fill = code => { cells.forEach((cell, i) => { cell.value = code[i]; }); };
    if (initial) fill(initial);
    const mode = form.querySelector('[data-email-code-keyboard]');
    if (mode) {
      mode.hidden = false;
      mode.addEventListener('click', () => {
        const text = mode.getAttribute('aria-pressed') !== 'true';
        mode.setAttribute('aria-pressed', String(text));
        cells.forEach(cell => { cell.inputMode = text ? 'text' : 'numeric'; });
        const next = cells.findIndex(cell => !cell.value);
        focusCell(next === -1 ? 0 : next);
      });
    }
    cells.forEach((cell, index) => {
      cell.addEventListener('focus', () => cell.select());
      cell.addEventListener('input', event => {
        if (event.isComposing) return;
        if (cell.value.length > 1) {
          const whole = normalized(cell.value, kind);
          if (whole) { fill(whole); focusCell(7); sync(); return; }
        }
        cell.value = cell.value.toUpperCase().replace(/[^A-HJ-NP-Z0-9]/g, '').slice(-1);
        if (cell.value && index < 7) focusCell(index + 1);
        sync();
      });
      cell.addEventListener('keydown', event => {
        if (event.key === 'Backspace' && !cell.value && index > 0) {
          event.preventDefault();
          cells[index - 1].value = '';
          focusCell(index - 1);
          sync();
        } else if ((event.key === 'ArrowLeft' && index > 0) ||
                   (event.key === 'ArrowRight' && index < 7)) {
          event.preventDefault();
          focusCell(index + (event.key === 'ArrowLeft' ? -1 : 1));
        }
      });
      cell.addEventListener('paste', event => {
        const code = normalized(event.clipboardData?.getData('text') || '', kind);
        if (!code || form.dataset.verificationSubmitting === '1') return;
        event.preventDefault();
        fill(code);
        focusCell(7);
        sync();
      });
    });
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      delete form.dataset.verificationSubmitting;
      const button = form.querySelector('button[type=submit]');
      if (button) button.disabled = false;
    });
    if (document.activeElement === document.body) focusCell(0);
    continue;
  }
  if (kind === 'email' && form.id === 'verify-form') {
    input.addEventListener('input', event => {
      if (!event.isComposing) autoVerify(normalized(input.value, kind));
    });
  }
  input.addEventListener('paste', event => {
    const code = normalized(event.clipboardData?.getData('text') || '', kind);
    if (!code || form.dataset.verificationSubmitting === '1') return;
    event.preventDefault();
    input.value = code;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    autoVerify(code);
  });
}
