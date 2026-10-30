/* Progressive enhancement only: endpoint content is fully server rendered. */
(() => {
  "use strict";

  const root = document.documentElement;
  const cards = [...document.querySelectorAll("[data-endpoint-card]")];
  const groups = [...document.querySelectorAll("[data-endpoint-group]")];
  const search = document.getElementById("endpoint-search");
  const count = document.getElementById("endpoint-count");
  const empty = document.getElementById("no-results");
  const navToggle = document.getElementById("nav-toggle");
  const themeToggle = document.getElementById("theme-toggle");

  function setTheme(theme) {
    const value = theme === "dark" ? "dark" : "light";
    root.dataset.theme = value;
    themeToggle.setAttribute("aria-label", value === "dark" ? "Switch to light mode" : "Switch to dark mode");
    try { localStorage.setItem("webhook-docs-theme", value); } catch (_) { /* storage disabled */ }
  }

  try {
    const saved = localStorage.getItem("webhook-docs-theme");
    if (saved === "dark" || saved === "light") root.dataset.theme = saved;
  } catch (_) { /* storage disabled */ }
  setTheme(root.dataset.theme);
  themeToggle.addEventListener("click", () => setTheme(root.dataset.theme === "dark" ? "light" : "dark"));

  function applySearch() {
    const term = search.value.trim().toLowerCase();
    let shown = 0;
    for (const card of cards) {
      const matches = card.dataset.search.toLowerCase().includes(term);
      card.hidden = !matches;
      if (matches) shown += 1;
    }
    for (const group of groups) {
      group.hidden = !group.querySelector("[data-endpoint-card]:not([hidden])");
    }
    count.textContent = shown + (shown === 1 ? " endpoint" : " endpoints");
    empty.hidden = shown !== 0;
  }
  search.addEventListener("input", applySearch);

  document.addEventListener("keydown", (event) => {
    const element = document.activeElement;
    const inForm = element && (element.tagName === "INPUT" || element.tagName === "TEXTAREA" || element.isContentEditable);
    if (event.key === "/" && !event.altKey && !event.ctrlKey && !event.metaKey && !inForm) {
      event.preventDefault();
      search.focus();
    }
    if (event.key === "Escape") {
      if (document.activeElement === search) {
        search.value = "";
        applySearch();
        search.blur();
      }
      closeNav();
    }
  });

  function closeNav() {
    document.body.classList.remove("nav-open");
    navToggle.setAttribute("aria-expanded", "false");
  }
  navToggle.addEventListener("click", () => {
    const expanded = document.body.classList.toggle("nav-open");
    navToggle.setAttribute("aria-expanded", String(expanded));
  });

  function revealAnchor() {
    let id = "";
    try { id = decodeURIComponent(window.location.hash.slice(1)); } catch (_) { return; }
    if (!id) return;
    const target = document.getElementById(id);
    if (!target) return;
    if (target.matches("details")) target.open = true;
    if (search.value && target.hidden) {
      search.value = "";
      applySearch();
    }
  }
  window.addEventListener("hashchange", revealAnchor);
  revealAnchor();
  document.querySelectorAll('a[href^="#"]').forEach((link) => {
    link.addEventListener("click", () => {
      const id = link.getAttribute("href").slice(1);
      const target = document.getElementById(id);
      if (target && target.matches("details")) {
        search.value = "";
        applySearch();
        target.open = true;
      }
      closeNav();
    });
  });

  for (const card of cards) {
    card.querySelectorAll("[data-snippet-tab]").forEach((tab) => {
      tab.addEventListener("click", () => {
        const language = tab.dataset.snippetTab;
        card.querySelectorAll("[data-snippet-tab]").forEach((button) => {
          const active = button === tab;
          button.classList.toggle("active", active);
          button.setAttribute("aria-pressed", String(active));
        });
        card.querySelectorAll("[data-snippet]").forEach((snippet) => {
          snippet.hidden = snippet.dataset.snippet !== language;
        });
      });
    });
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const input = document.createElement("textarea");
    input.value = text;
    input.setAttribute("readonly", "");
    input.style.position = "fixed";
    input.style.left = "-9999px";
    document.body.appendChild(input);
    input.select();
    try {
      if (!document.execCommand("copy")) throw new Error("Copy failed");
    } finally {
      input.remove();
    }
  }

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy-target], [data-copy-snippet]");
    if (!button) return;
    let source;
    if (button.hasAttribute("data-copy-target")) {
      source = document.getElementById(button.dataset.copyTarget);
    } else {
      const card = button.closest(".endpoint-card");
      source = card && card.querySelector("[data-snippet]:not([hidden]) code");
    }
    if (!source) return;
    const original = button.textContent;
    try {
      await copyText(source.textContent.trim());
      button.textContent = "Copied!";
    } catch (_) {
      button.textContent = "Copy failed";
    }
    window.setTimeout(() => { button.textContent = original; }, 1600);
  });
})();
