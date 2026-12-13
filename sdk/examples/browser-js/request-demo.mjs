/** Trigger your application's authorized, fixed-route webhook action. */
export async function requestDemoWebhook({ csrfToken } = {}) {
  if (typeof csrfToken !== "string" || !csrfToken) {
    throw new TypeError("The application's CSRF token is required.");
  }
  const response = await fetch("/api/demo-webhook", {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: "{}",
  });
  if (response.status !== 202) {
    throw new Error("Your application did not accept the webhook action.");
  }
  const { event_id: eventId } = await response.json();
  if (typeof eventId !== "string" || !eventId) {
    throw new Error("Your application did not return an event ID.");
  }
  return { eventId };
}
