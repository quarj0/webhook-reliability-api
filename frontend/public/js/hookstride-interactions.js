/* Browser-side enhancement from Django's docs.js interaction contract.
 * Runs even if Vinext/RSC client component hydration is delayed or unavailable.
 * The HTML, CSS and API paths remain owned by their React/Django components.
 */
(() => {
  "use strict";

  if (window.__hookstrideEnhancementsInstalled) return;
  window.__hookstrideEnhancementsInstalled = true;
  const KEY = "webhook-docs-theme";
  const THEME_EVENT = "hookstride-theme-change";

  const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");

  function followsSystemTheme() {
    return Boolean(document.querySelector(".public-shell, .docs-redesign, .hs-auth-shell, .mfa-page, .hs-invite-page"));
  }

  function getSavedTheme() {
    try {
      const saved = window.localStorage.getItem(KEY);
      if (saved === "dark" || saved === "light") return saved;
    } catch (_) { /* Browsers may disable storage. */ }
    return preferenceBeforePublic ?? (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  }
  let preferenceBeforePublic = null;
  function applyPageTheme() {
    if (followsSystemTheme()) {
      preferenceBeforePublic ??= getSavedTheme();
      setTheme(systemTheme.matches ? "dark" : "light", false);
    } else {
      setTheme(getSavedTheme(), false);
      preferenceBeforePublic = null;
    }
  }
  function updateThemeControls(theme) {
    for (const button of document.querySelectorAll("[data-hs-theme-toggle]")) {
      const label = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
      button.setAttribute("aria-label", label);
      button.setAttribute("title", label);
      button.setAttribute("aria-pressed", String(theme === "dark"));
    }
  }
  function setTheme(theme, persist) {
    const value = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = value;
    document.documentElement.style.colorScheme = value;
    document.querySelectorAll(".docs-app:not(.docs-redesign)").forEach(app => {
      if (app.dataset.theme !== value) app.dataset.theme = value;
    });
    updateThemeControls(value);
    if (persist) {
      try { window.localStorage.setItem(KEY, value); } catch (_) { /* not essential */ }
      window.dispatchEvent(new Event(THEME_EVENT));
    }
  }
  function closeDocsMenu() {
    const app = document.querySelector(".docs-app:not(.docs-redesign)");
    if (app) app.classList.remove("nav-open");
    const button = document.querySelector(".docs-app:not(.docs-redesign) [data-hs-docs-menu]");
    if (button) button.setAttribute("aria-expanded", "false");
  }
  function closeWorkspaceMenu() {
    const menu = document.getElementById("workspace-navigation");
    if (menu) menu.classList.remove("is-open");
    const button = document.querySelector("[data-hs-workspace-menu]");
    if (button) button.setAttribute("aria-expanded", "false");
  }
  function openDetailsFromHash() {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (_) { return; }
    if (!id) return;
    const target = document.getElementById(id);
    if (target instanceof HTMLDetailsElement) target.open = true;
  }
  function updateEndpointSearch() {
    const search = document.getElementById("endpoint-search");
    if (!(search instanceof HTMLInputElement) || search.closest(".docs-redesign")) return;
    const term = search.value.trim().toLowerCase();
    let count = 0;
    document.querySelectorAll(".docs-app [data-endpoint-card]").forEach(card => {
      card.hidden = !(card.dataset.search || "").toLowerCase().includes(term);
      if (!card.hidden) count += 1;
    });
    document.querySelectorAll(".docs-app [data-endpoint-group]").forEach(group => {
      group.hidden = !group.querySelector("[data-endpoint-card]:not([hidden])");
    });
    const counter = document.getElementById("endpoint-count");
    if (counter) counter.textContent = count + (count === 1 ? " endpoint" : " endpoints");
    const empty = document.getElementById("no-results");
    if (empty) empty.hidden = count !== 0;
  }
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const input = document.createElement("textarea");
    input.value = text;
    input.style.position = "fixed";
    input.style.opacity = "0";
    document.body.appendChild(input);
    input.select();
    const copied = document.execCommand("copy");
    input.remove();
    if (!copied) throw new Error("Copy unsupported");
  }
  // Capture before React's delegated listeners so an already-hydrated page
  // does not toggle twice. Delegation keeps working after SPA navigations.
  document.addEventListener("click", event => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target || target.closest(".docs-redesign")) return;

    const mobileLink = target.closest(".public-mobile-nav nav a");
    if (mobileLink) mobileLink.closest("details")?.removeAttribute("open");

    const themeButton = target.closest("[data-hs-theme-toggle]");
    if (themeButton && !followsSystemTheme()) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      setTheme(next, true);
      return;
    }
    const docsButton = target.closest("[data-hs-docs-menu]");
    if (docsButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const app = docsButton.closest(".docs-app");
      if (!app) return;
      const expanded = app.classList.toggle("nav-open");
      docsButton.setAttribute("aria-expanded", String(expanded));
      if (expanded) closeWorkspaceMenu();
      return;
    }
    const workspaceButton = target.closest("[data-hs-workspace-menu]");
    if (workspaceButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const sidebar = workspaceButton.closest(".console-sidebar");
      const menu = sidebar && sidebar.querySelector(".console-nav");
      if (!menu) return;
      const expanded = menu.classList.toggle("is-open");
      workspaceButton.setAttribute("aria-expanded", String(expanded));
      if (expanded) closeDocsMenu();
      return;
    }
    if (target.closest("[data-hs-docs-close]")) {
      event.preventDefault();
      event.stopImmediatePropagation();
      closeDocsMenu();
      return;
    }

    const dashboardCopy = target.closest("[data-hs-copy]");
    if (dashboardCopy) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const source = document.getElementById(dashboardCopy.dataset.hsCopy || "");
      if (!source) return;
      const label = dashboardCopy.textContent;
      void copyText((source.textContent || "").trim()).then(() => {
        dashboardCopy.textContent = "Copied!";
      }).catch(() => {
        dashboardCopy.textContent = "Copy failed";
      }).finally(() => {
        window.setTimeout(() => { if (dashboardCopy.isConnected) dashboardCopy.textContent = label; }, 1500);
      });
      return;
    }
    const tab = target.closest(".docs-app [data-snippet-tab]");
    if (tab) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const card = tab.closest(".endpoint-card");
      if (!card) return;
      const language = tab.dataset.snippetTab;
      card.querySelectorAll("[data-snippet-tab]").forEach(button => {
        const active = button === tab;
        button.classList.toggle("active", active);
        button.setAttribute("aria-pressed", String(active));
      });
      card.querySelectorAll("[data-snippet]").forEach(snippet => {
        snippet.hidden = snippet.dataset.snippet !== language;
      });
      return;
    }
    const issueToken = target.closest("[data-hs-issue-token]");
    if (issueToken) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (issueToken.disabled) return;
      const display = document.getElementById("management-token-display");
      const output = document.getElementById("management-token-output");
      const error = document.getElementById("management-token-error");
      const form = document.getElementById("management-token-form");
      if (!display || !output || !error || !form) return;
      error.hidden = true;
      issueToken.disabled = true;
      void (async () => {
        try {
          const response = await fetch("/api/control/security/management-token", {
            method: "POST",
            credentials: "same-origin",
            cache: "no-store",
            headers: {"Content-Type": "application/json"},
            body: "{}",
          });
          const payload = await response.json();
          if (!response.ok || typeof payload.token !== "string") {
            throw new Error(typeof payload.detail === "string" ? payload.detail : "Could not issue a management token.");
          }
          output.textContent = payload.token;
          form.hidden = true;
          display.hidden = false;
        } catch (err) {
          error.textContent = err instanceof Error ? err.message : "Could not issue a management token.";
          error.hidden = false;
          issueToken.disabled = false;
        }
      })();
      return;
    }
    const workspaceCopy = target.closest(".console-shell [data-copy], .console-shell [data-hs-copy]");
    if (workspaceCopy) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const sourceId = workspaceCopy.dataset.copy || workspaceCopy.dataset.hsCopy;
      const source = sourceId ? document.getElementById(sourceId) : null;
      if (!source) return;
      const original = workspaceCopy.textContent;
      void copyText((source.textContent || "").trim()).then(() => {
        workspaceCopy.textContent = "Copied!";
      }).catch(() => {
        workspaceCopy.textContent = "Select and copy";
      }).finally(() => {
        window.setTimeout(() => {
          if (workspaceCopy.isConnected) workspaceCopy.textContent = original;
        }, 1500);
      });
      return;
    }
    const copyButton = target.closest(".docs-app [data-copy-target], .docs-app [data-copy-snippet]");
    if (copyButton) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const source = copyButton.dataset.copySnippet
        ? copyButton.closest(".endpoint-card")?.querySelector("[data-snippet]:not([hidden]) code")
        : document.getElementById(copyButton.dataset.copyTarget || "");
      if (!source) return;
      const originalTitle = copyButton.getAttribute("aria-label") || "Copy";
      void copyText((source.textContent || "").trim()).then(() => {
        copyButton.dataset.copyState = "copied";
        copyButton.title = "Copied!";
      }).catch(() => {
        copyButton.dataset.copyState = "failed";
        copyButton.title = "Copy failed";
      }).finally(() => {
        window.setTimeout(() => {
          if (copyButton.isConnected) {
            delete copyButton.dataset.copyState;
            copyButton.title = originalTitle;
          }
        }, 1500);
      });
      return;
    }
    if (target.closest(".docs-app .side-nav a, .docs-app .brand")) {
      closeDocsMenu();
    }
    if (target.closest(".console-sidebar .console-nav a")) {
      closeWorkspaceMenu();
    }
  }, true);
  document.addEventListener("input", event => {
    if (event.target?.id !== "endpoint-search" || event.target.closest?.(".docs-redesign")) return;
    event.stopImmediatePropagation();
    updateEndpointSearch();
  }, true);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      const mobileMenu = document.querySelector(".public-mobile-nav[open]");
      if (mobileMenu && mobileMenu.contains(document.activeElement)) {
        mobileMenu.removeAttribute("open");
        mobileMenu.querySelector("summary")?.focus();
      }
      closeDocsMenu();
      closeWorkspaceMenu();
      const search = document.getElementById("endpoint-search");
      if (search === document.activeElement && !search.closest(".docs-redesign")) {
        search.value = "";
        updateEndpointSearch();
        search.blur();
      }
    }
    const target = event.target;
    if (event.key === "/" && !event.altKey && !event.ctrlKey && !event.metaKey
        && !(target instanceof HTMLInputElement)
        && !(target instanceof HTMLTextAreaElement)
        && !(target instanceof HTMLElement && target.isContentEditable)) {
      const search = document.getElementById("endpoint-search");
      if (search instanceof HTMLInputElement && !search.closest(".docs-redesign")) {
        event.preventDefault();
        search.focus();
      }
    }
  }, true);
  window.addEventListener("hashchange", () => {
    openDetailsFromHash();
    closeDocsMenu();
  });
  window.addEventListener("storage", event => {
    if (event.key === KEY) applyPageTheme();
  });
  systemTheme.addEventListener("change", () => {
    if (followsSystemTheme()) applyPageTheme();
  });
  // Public and auth pages follow the OS; preserve private console preference
  // when crossing between rendered shells on client navigation.
  function initialize() {
    applyPageTheme();
    openDetailsFromHash();
    if (document.body) {
      new MutationObserver(applyPageTheme).observe(document.body, { childList: true, subtree: true });
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initialize, { once: true });
  } else initialize();
})();
