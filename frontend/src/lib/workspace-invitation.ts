// The backend returns DRF ValidationError as a string array for domain failures.
// Only show known, public-facing explanations; never echo arbitrary response bodies.
export function invitationFailure(status: number, payload: unknown) {
  if (status === 401) {
    return {
      message:
        "Your session has ended. Sign in with the email that received the invitation.",
      switchAccount: true,
    };
  }
  if (status === 400) {
    const detail = Array.isArray(payload)
      ? payload[0]
      : payload && typeof payload === "object" && "detail" in payload
        ? payload.detail
        : undefined;
    switch (detail) {
      case "This invitation was sent to a different email.":
        return {
          message:
            "You’re signed in with a different email. Sign in with the email that received the invitation.",
          switchAccount: true,
        };
      case "This invitation has expired.":
        return {
          message:
            "This invitation has expired. Ask the workspace owner to send a new one.",
          switchAccount: false,
        };
      case "This invitation is invalid or already used.":
        return {
          message:
            "This invitation is no longer valid. If you haven’t joined, ask the workspace owner for a new link.",
          switchAccount: false,
        };
      case "Workspace invitations require Team or Flex.":
        return {
          message:
            "This workspace can’t accept invitations on its current plan. Contact the workspace owner.",
          switchAccount: false,
        };
    }
  }
  if (status === 429) {
    return {
      message: "Too many attempts. Wait a moment and try again.",
      switchAccount: false,
    };
  }
  if (status >= 500) {
    return {
      message:
        "The workspace service is temporarily unavailable. Try again shortly.",
      switchAccount: false,
    };
  }
  return {
    message:
      "We couldn’t accept this invitation. Try again or check with the workspace owner.",
    switchAccount: false,
  };
}
