import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { nextUtcMonth, formatAllowanceCountdown } from "../../src/lib/billing-countdown";

// Uses the shipped workspace styles with synthetic upgrade controls, no login
// or Paystack network requests.
test("billing upgrade rows remain unboxed and readable on phones", async ({
  page,
}) => {
  await page.goto("/login");
  // Finish app hydration before replacing the body with the isolated CSS fixture.
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => {
    document.body.innerHTML = `
      <div class="console-shell">
        <main class="workspace-main">
          <p class="billing-currency-note">USD and EUR amounts are estimates. All payments are charged in GHS.</p>
          <div class="workspace-plan-grid billing-plan-options">
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <h3>Team</h3>
              </div>
              <div class="billing-plan-controls">
                <span class="billing-offer-price">
                  <span class="display-price"><span>≈ USD 8.32</span></span><span> / 30 days</span>
                </span>
                <button class="workspace-button">Upgrade to Team →</button>
              </div>
            </article>
            <article class="workspace-plan billing-plan-row">
              <div class="billing-plan-copy">
                <h3>Flex</h3>
              </div>
              <div class="billing-plan-controls">
                <span class="billing-offer-price">
                  <span class="display-price"><span>≈ EUR 2.32</span></span><span> / 10,000 event credits</span>
                </span>
                <button class="workspace-button">Buy credits →</button>
              </div>
            </article>
          </div>
          <section class="workspace-card">
            <div class="workspace-scroll billing-history-scroll">
              <table class="workspace-table billing-history-table">
                <thead><tr><th>Date</th><th>Reference</th><th>Status</th></tr></thead>
                <tbody><tr><td data-label="Date">13 Nov 2026</td><td data-label="Reference"><code>whr_1234567890123456789012345678901234567890</code></td><td data-label="Status"><span class="billing-status billing-status-succeeded">Succeeded</span></td></tr></tbody>
              </table>
            </div>
          </section>
        </main>
      </div>`;
  });
  for (const theme of ["light", "dark"]) {
    await page.evaluate((theme) => { document.documentElement.dataset.theme = theme; }, theme);
    for (const width of [320, 360, 390, 430, 700, 768, 1024, 1366, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(page.getByRole("button", { name: "Buy credits" })).toBeVisible();
      await expect(page.getByText("USD and EUR amounts are estimates. All payments are charged in GHS.")).toBeVisible();
      await expect(page.locator(".billing-offer-price .display-price small")).toHaveCount(0);
      const computed = await page.evaluate(() => {
        const row = document.querySelector<HTMLElement>(".billing-plan-row")!;
        const button = document.querySelector<HTMLElement>(".billing-plan-controls .workspace-button")!;
        const history = document.querySelector<HTMLElement>(".billing-history-table tbody tr")!;
        const reference = history.querySelector<HTMLElement>("code")!;
        const priceGaps = Array.from(document.querySelectorAll(".billing-offer-price"), (offer) => {
          const [amount, unit] = Array.from(offer.children, (part) => part.getBoundingClientRect());
          return {
            label: offer.textContent?.trim(),
            horizontal: unit.left - amount.right,
            vertical: Math.abs(unit.top - amount.top),
          };
        });
        return {
          priceGaps,
          viewportWidth: document.documentElement.scrollWidth,
          shadow: getComputedStyle(row).boxShadow,
          radius: getComputedStyle(row).borderRadius,
          background: getComputedStyle(row).backgroundColor,
          columns: getComputedStyle(row).gridTemplateColumns.split(" ").length,
          buttonClipped: button.scrollWidth > button.clientWidth + 2,
          buttonWidth: button.getBoundingClientRect().width,
          controlsWidth: button.parentElement!.getBoundingClientRect().width,
          historyBackground: getComputedStyle(history).backgroundColor,
          referenceFits: reference.getBoundingClientRect().right <= history.getBoundingClientRect().right + 2,
        };
      });
      expect(computed.viewportWidth, theme + " overflow at " + width).toBeLessThanOrEqual(width + 3);
      expect(computed.shadow).toBe("none");
      expect(computed.radius).toBe("0px");
      expect(computed.background).toBe("rgba(0, 0, 0, 0)");
      expect(computed.buttonClipped).toBe(false);
      for (const gap of computed.priceGaps) {
        const at = theme + " " + width + "px " + gap.label;
        expect(gap.horizontal, "space between price and unit: " + at).toBeGreaterThanOrEqual(0);
        expect(gap.horizontal, "space between price and unit: " + at).toBeLessThanOrEqual(6);
        expect(gap.vertical, "price and unit align on one line: " + at).toBeLessThanOrEqual(5);
      }
      expect(computed.columns, theme + " columns at " + width).toBe(width <= 700 ? 1 : 2);
      if (width <= 700) {
        expect(computed.buttonWidth).toBeCloseTo(computed.controlsWidth, 0);
        expect(computed.historyBackground).toBe("rgba(0, 0, 0, 0)");
        expect(computed.referenceFits).toBe(true);
      }
    }
  }
});

// Guard actual dashboard source as well as the responsive fixture. Public pricing
// retains its plan feature lists; the authenticated view only offers checkout.
test("dashboard billing shows purchase controls without promotional plan offers", () => {
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  const pricing = readFileSync(new URL("../../src/components/pricing-plans.tsx", import.meta.url), "utf8");
  expect(billing).toContain('id="plan-heading">{activeTeam ? "Your plan" : "Upgrade"}</h2>');
  expect(billing).not.toContain("<PlanFeatures");
  expect(billing).not.toContain("UsageMeteringNote");
  expect(billing).not.toContain("Checkout is charged in the plan’s settlement currency");
  expect(billing).not.toContain("Payments are prepaid and processed by Paystack.");
  expect(billing).toContain("By continuing, you agree to the");
  expect(billing).toContain('<CurrencySettlementNote className="billing-currency-note" />');
  expect(billing).toContain("Automatically renew every 30 days");
  expect(billing).toContain("Continue to Paystack? The charge is ");
  expect(billing).not.toContain("Payment records are project-specific; allowances are workspace-wide.");
  expect(billing).toContain('href="/billing-policy"');
  expect(billing).toContain('href="/terms"');
  expect(billing).not.toContain("plan.description");
  expect(billing).toContain('code !== "free"');
  expect(billing).toContain("Buy credits");
  expect(billing).toContain('!(activeTeam && code === "flex")');
  expect(billing).toContain('if (activeTeam && (plan === "team" || plan === "flex")) return;');
  expect(billing).not.toContain("Flex event credits are a separate plan, not a Team top-up.");
  expect(billing).toContain("Renew Team");
  expect(billing).toContain('? "Current plan"');
  expect(billing).toContain('(code === "team" && activeTeam)');
  expect(billing).toContain('fetch(base + "/workspace-team-renewal", { method: "DELETE" })');
  expect(billing).toContain("Flex credits stay intact.");
  expect(billing).toContain("onClick={() => void checkout(code)}");
  expect(pricing).toContain("<PlanFeatures");
  expect(pricing).toContain("<UsageMeteringNote");
});

test("billing allowance stays concise and preserves authoritative balances", () => {
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  expect(billing).not.toContain("WorkspaceAccountingNote");
  expect(billing).toContain("events remaining");
  expect(billing).toContain("Resets {formatAllowanceCountdown(clock.monthEnd, clock.now)}");
  expect(billing).toContain('calendarAllowance && clock');
  expect(billing).toContain('"Period ends " + formatAllowanceCountdown');
  expect(billing).not.toContain("Resets monthly (UTC).");
  expect(billing).toContain('(allowance.workspace_go_events_reserved ?? 0) > 0');
  expect(billing).toContain("already excluded from the remaining balance");
  expect(billing).toContain("period.remaining");
  expect(billing).toContain("period.end");
  expect(billing).toContain("allowance.flex_credits_remaining");
  expect(billing).toContain('aria-label="Events remaining"');
});

test("billing countdown respects UTC month boundaries and viewer time zones", () => {
  const deadline = Date.parse("2026-12-01T00:00:00Z");
  for (const iso of ["2026-11-30T23:55:00Z", "2026-12-01T05:25:00+05:30", "2026-11-30T15:55:00-08:00"]) {
    const now = Date.parse(iso);
    expect(nextUtcMonth(now)).toBe(deadline);
    expect(formatAllowanceCountdown(deadline, now)).toBe("in 5 mins");
  }
  expect(nextUtcMonth(Date.parse("2026-12-31T23:59:00Z"))).toBe(Date.parse("2027-01-01T00:00:00Z"));
  const now = Date.parse("2026-11-01T00:00:00Z");
  for (const [minutes, label] of [[14400, "in 10 days"], [1800, "in 1 day 6 hrs"], [375, "in 6 hrs 15 mins"], [1, "in 1 min"], [0.5, "in less than a minute"], [0, "due now"], [-1, "due now"]] as const) {
    expect(formatAllowanceCountdown(now + minutes * 60_000, now)).toBe(label);
  }
});

test("public pricing cards show plan benefits and align their action dividers", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto("/#pricing");
  const cards = page.locator("#pricing .pricing-grid article");
  await expect(cards).toHaveCount(3);
  for (const [index, [name, allowance, term]] of [
    ["Free", "50,000 events", "7 days of terminal delivery history"],
    ["Flex", "25,000 prepaid events", "30 days of terminal delivery history"],
    ["Team", "250,000 events", "90 days of terminal delivery history"],
  ].entries()) {
    const card = cards.nth(index);
    await expect(card.getByRole("heading", { name, exact: true })).toBeVisible();
    await expect(card.getByText(allowance, { exact: false })).toBeVisible();
    await expect(card.getByText(term, { exact: true })).toBeVisible();
  }
  const dividerPositions = await cards.locator(".pricing-plan-action").evaluateAll(
    (links) => links.map((link) => ({
      top: link.getBoundingClientRect().top,
      border: getComputedStyle(link).borderBlockStartWidth,
    })),
  );
  expect(dividerPositions).toHaveLength(3);
  expect(dividerPositions.map(({ border }) => border)).toEqual(["1px", "1px", "1px"]);
  expect(Math.max(...dividerPositions.map(({ top }) => top)) -
    Math.min(...dividerPositions.map(({ top }) => top))).toBeLessThanOrEqual(1);

  await page.setViewportSize({ width: 390, height: 844 });
  const boxes = await cards.evaluateAll((items) =>
    items.map((item) => item.getBoundingClientRect().toJSON()),
  );
  expect(boxes[1].top).toBeGreaterThan(boxes[0].bottom);
  expect(boxes[2].top).toBeGreaterThan(boxes[1].bottom);
  expect(boxes.every(({ left, right }) => left >= 0 && right <= 390)).toBe(true);
});

test("legacy dashboard billing shows purchase controls without promotional plan offers", () => {
  const billing = readFileSync(new URL("../../src/components/legacy-billing-manager.tsx", import.meta.url), "utf8");
  const pricing = readFileSync(new URL("../../src/components/pricing-plans.tsx", import.meta.url), "utf8");
  expect(billing).toContain('id="plan-heading">Upgrade</h2>');
  expect(billing).not.toContain("<PlanFeatures");
  expect(billing).not.toContain("UsageMeteringNote");
  expect(billing).not.toContain("Checkout is charged in the plan’s settlement currency");
  expect(billing).not.toContain("Payments are prepaid and processed by Paystack.");
  expect(billing).toContain("By continuing, you agree to the");
  expect(billing).toContain("Automatically renew every 30 days");
  expect(billing).toContain("Continue to Paystack? The charge is ");
  expect(billing).not.toContain("Payment records are project-specific; allowances are workspace-wide.");
  expect(billing).toContain('href="/billing-policy"');
  expect(billing).toContain('href="/terms"');
  expect(billing).not.toContain("plan.description");
  expect(billing).toContain('code !== "free"');
  expect(billing).toContain("Buy credits");
  expect(billing).toContain("Renew Team");
  expect(billing).toContain("onClick={() => void checkout(code)}");
  expect(pricing).toContain("<PlanFeatures");
  expect(pricing).toContain("<UsageMeteringNote");
});

test("legacy billing allowance stays concise and preserves authoritative balances", () => {
  const billing = readFileSync(new URL("../../src/components/legacy-billing-manager.tsx", import.meta.url), "utf8");
  expect(billing).not.toContain("WorkspaceAccountingNote");
  expect(billing).toContain("events remaining");
  expect(billing).toContain("Resets {formatAllowanceCountdown(clock.monthEnd, clock.now)}");
  expect(billing).toContain('calendarAllowance && clock');
  expect(billing).toContain('"Period ends " + formatAllowanceCountdown');
  expect(billing).not.toContain("Resets monthly (UTC).");
  expect(billing).toContain('(allowance.workspace_go_events_reserved ?? 0) > 0');
  expect(billing).toContain("already excluded from the remaining balance");
  expect(billing).toContain("period.remaining");
  expect(billing).toContain("period.end");
  expect(billing).toContain("allowance.flex_credits_remaining");
  expect(billing).toContain('aria-label="Events remaining"');
});


test("legacy checkout remains available only when the capability is absent", () => {
  const billing = readFileSync(new URL("../../src/components/billing-manager.tsx", import.meta.url), "utf8");
  expect(billing).toContain("props.initial.plan_quote_verification === undefined");
});
