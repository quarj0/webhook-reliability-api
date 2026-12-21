/** Use the browser's native WebAuthn JSON codec. Never persist proof material. */
export function backupPasskeySupported() {
  return typeof window !== "undefined" && window.isSecureContext &&
    typeof window.PublicKeyCredential !== "undefined" &&
    typeof PublicKeyCredential.parseCreationOptionsFromJSON === "function" &&
    typeof PublicKeyCredential.parseRequestOptionsFromJSON === "function" &&
    typeof PublicKeyCredential.prototype.toJSON === "function";
}

export async function backupPasskeyRequest(action: "create" | "get", options: Record<string, unknown>) {
  if (!backupPasskeySupported()) throw new Error("Passkeys are not available in this browser.");
  const result = action === "create"
    ? await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(
        options as unknown as PublicKeyCredentialCreationOptionsJSON)})
    : await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(
        options as unknown as PublicKeyCredentialRequestOptionsJSON)});
  if (!(result instanceof PublicKeyCredential)) throw new Error("Passkey verification was cancelled.");
  return result.toJSON();
}

export async function backupPasskeyApi(path: string, body?: object, signal?: AbortSignal) {
  const response = await fetch(path, {cache:"no-store",credentials:"same-origin",signal,
    ...(body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {})});
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error("Backup passkey operation could not be completed.");
  return data as Record<string, unknown>;
}
