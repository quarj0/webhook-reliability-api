import "server-only";
import { headers } from "next/headers";

// In production set HOOKSTRIDE_PUBLIC_API_ORIGIN to the public Django API origin.
// Never hard-code production into local development and staging examples.
export async function docsApiBaseUrl(): Promise<string> {
  const configured =
    process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN?.trim() ||
    (process.env.NODE_ENV !== "production"
      ? process.env.HOOKSTRIDE_BACKEND_ORIGIN?.trim()
      : undefined);
  if (configured) {
    const url = new URL(configured);
    if (
      url.protocol !== "https:" &&
      !(process.env.NODE_ENV !== "production" && url.protocol === "http:")
    ) {
      throw new Error(
        "HOOKSTRIDE_PUBLIC_API_ORIGIN must be an HTTPS URL in production",
      );
    }
    return url.origin;
  }
  const request = await headers();
  const host = request.get("host") || "localhost:3001";
  const protocol =
    request.get("x-forwarded-proto")?.split(",")[0]?.trim() === "https"
      ? "https"
      : "http";
  return protocol + "://" + host;
}
