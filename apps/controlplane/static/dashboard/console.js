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


// Both the overview and workspace subpages use the same accessible mobile menu.
(() => {
  const toggle = document.querySelector(".console-mobile-menu");
  const sidebar = document.querySelector(".console-sidebar");
  const nav = document.getElementById("workspace-navigation");
  if (!toggle || !sidebar || !nav) return;

  const close = () => {
    sidebar.classList.remove("nav-open");
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-label", "Open workspace menu");
  };

  toggle.addEventListener("click", () => {
    const open = !sidebar.classList.contains("nav-open");
    sidebar.classList.toggle("nav-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Close workspace menu" : "Open workspace menu");
  });
  nav.addEventListener("click", (event) => {
    if (event.target.closest("a")) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebar.classList.contains("nav-open")) {
      close();
      toggle.focus();
    }
  });
  window.matchMedia("(min-width: 901px)").addEventListener("change", (event) => {
    if (event.matches) close();
  });
})();
