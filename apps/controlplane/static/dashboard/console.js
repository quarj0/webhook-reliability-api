(() => {
  "use strict";
  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const source = document.getElementById(button.dataset.copy);
      if (!source) return;
      const original = button.textContent;
      try {
        await navigator.clipboard.writeText(source.textContent.trim());
        button.textContent = "Copied";
      } catch (_) {
        button.textContent = "Select and copy";
      }
      window.setTimeout(() => { button.textContent = original; }, 1500);
    });
  });
})();


// Auto-dismiss transient feedback; keep security errors and one-time secrets visible.
document.querySelectorAll('[data-auto-toast]').forEach((toast) => {
  const dismiss = () => {
    toast.hidden = true;
    toast.remove();
  };
  const timer = window.setTimeout(dismiss, 5000);
  toast.querySelector('.toast-dismiss')?.addEventListener('click', () => {
    window.clearTimeout(timer);
    dismiss();
  });
});

// Confirm destructive changes without relying on inline event handlers.
document.addEventListener('click', (event) => {
  const button = event.target.closest('button[data-confirm]');
  if (button && !window.confirm(button.dataset.confirm)) event.preventDefault();
});
