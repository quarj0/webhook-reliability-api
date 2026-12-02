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
    default:
      return "We are checking your payment with Paystack automatically.";
  }
}
