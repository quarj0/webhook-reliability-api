# Customer-facing accessibility and writing standard

Applies to the public site, documentation, account and authentication flows, workspace dashboard, billing, support and operator-facing UI. Preserve existing product behavior and approved commercial/legal terms.

## Accessibility release criteria
- Target WCAG 2.2 AA: normal text and placeholders at least 4.5:1; qualifying large text at least 3:1; relevant controls, icons and focus indicators at least 3:1 against adjacent colors.
- Use semantic foreground/background pairs for light and dark modes; include nested Markdown, tables, code, links, status labels, errors, toasts, hover, selected, and focus states.
- Do not communicate state through color alone. Provide readable text and accessible names, visible keyboard focus, logical focus order, and usable controls.
- Verify actual rendered colors in both themes, at desktop (including 1366×768) and mobile widths. Automated checks supplement manual keyboard, zoom, screen-reader and visual review.
- Review every public and authenticated route with representative populated, empty, loading, validation and failure states before release. Record any exceptions; do not claim WCAG conformance solely from automated checks.

## Voice and terminology
- Use clear, concise, professional sentence case. Prefer specific actions: "Create ticket", "Retry delivery", "Contact our support team".
- Errors explain what happened and what to do next; never expose internals, raw exception traces, or secrets. Do not promise an outcome that has not happened.
- Keep product terms consistent: workspace, project, destination, event, delivery, API key, notification credit, support ticket. Do not change the meaning of payment or delivery states.
- Support answers should lead with the answer, provide only necessary steps and relevant documentation, and offer human support when unresolved. Do not imply human involvement, account actions, or payment outcomes unless confirmed.
- Preserve legally approved meaning; avoid filler, jargon, invented claims and duplicate explanations.

References: https://www.w3.org/TR/WCAG22/ ; https://shopify.dev/docs/apps/design/content ; https://stripe.com/resources/more/credit-card-checkout-ui-design
