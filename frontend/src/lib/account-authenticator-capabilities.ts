type AuthenticatorStatus = {
  enabled: boolean;
  can_enable?: unknown;
  can_disable?: unknown;
  can_rotate?: unknown;
};

const base = "/control/v2/security/authenticator/";

// A successful OPTIONS proves the operation exists, not that the current
// session can perform it. Require both deployment and per-session evidence.
export async function accountAuthenticatorCapabilities(
  status: AuthenticatorStatus,
  supportsPost: (path: string) => Promise<boolean>,
) {
  const canEnable = !status.enabled && status.can_enable === true && await supportsPost(base + "start/");
  const canDisable = status.enabled && status.can_disable === true && await supportsPost(base + "disable/");
  const canRotate = status.enabled && status.can_rotate === true &&
    await supportsPost(base + "recovery-codes/rotate/");
  return { enabled: status.enabled, can_enable: canEnable, can_disable: canDisable, can_rotate: canRotate };
}
