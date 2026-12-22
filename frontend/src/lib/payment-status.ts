// Only provider-confirmed backend states can be labeled Pending.
export function isUnresolvedPayment(status: string): boolean {
  return ["pending", "unverified", "review_required"].includes(status);
}

export function paymentStatusLabel(status: string): string {
  switch (status) {
    case "succeeded": return "Succeeded";
    case "failed": return "Failed";
    case "abandoned": return "Abandoned";
    case "refunded": return "Refunded";
    case "pending": return "Pending";
    case "review_required": return "Under review";
    default: return "Verifying";
  }
}

export function paymentReturnMessage(status?: string): string {
  switch (status) {
    case "succeeded":
    case "already":
      return "Payment confirmed. Your billing has been updated.";
    case "failed":
    case "abandoned":
      return "Payment did not complete. No plan or credits were added.";
    case "refunded":
      return "This payment has been refunded.";
    case "review_required":
      return "Payment confirmed by Paystack. Billing is under review.";
    case "verification_delayed":
      return "Payment confirmation is delayed. Check your billing history later.";
    default:
      return "We are checking your payment with Paystack automatically.";
  }
}

export function isFinalVerification(status?: string): boolean {
  return ["succeeded", "already", "failed", "abandoned", "refunded", "review_required"].includes(status ?? "");
}

type VerificationResult = { status: string; retry: boolean };

function waitForRetry(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise(resolve => {
    if (signal.aborted) { resolve(); return; }
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
  });
}

// Bounded, sequential, verification-only retries. Never initiate a checkout.
export async function verifyReturnedPayment(
  attempt: (signal: AbortSignal) => Promise<VerificationResult>,
  signal: AbortSignal,
  onResult: (status: string) => void,
  wait = waitForRetry,
): Promise<void> {
  for (const delay of [0, 16000, 32000, 60000]) {
    if (delay) await wait(delay, signal);
    if (signal.aborted) return;
    let result: VerificationResult;
    try {
      result = await attempt(signal);
    } catch {
      result = { status: "unverified", retry: true };
    }
    if (signal.aborted) return;
    if (isFinalVerification(result.status)) {
      onResult(result.status);
      return;
    }
    if (!result.retry) break;
    onResult(result.status);
  }
  if (!signal.aborted) onResult("verification_delayed");
}
