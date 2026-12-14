import { NextResponse } from "next/server";
import { parseDisplayRates } from "@/lib/display-currency";

// Reference exchange rates for display only. Nothing here depends on who is
// asking, and the visitor's location is never read.
export async function GET() {
  let rates = null;
  try {
    const response = await fetch("https://open.er-api.com/v6/latest/GHS", {
      redirect: "manual",
      signal: AbortSignal.timeout(3000),
      next: { revalidate: 3600 },
      headers: { Accept: "application/json" },
    });
    if (response.ok && response.body) {
      const reader = response.body.getReader();
      const chunks: Uint8Array[] = [];
      let size = 0;
      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          size += value.byteLength;
          if (size > 24_576) throw new Error("Response too large");
          chunks.push(value);
        }
      } finally {
        await reader.cancel();
      }
      const bytes = new Uint8Array(size);
      let offset = 0;
      for (const chunk of chunks) {
        bytes.set(chunk, offset);
        offset += chunk.byteLength;
      }
      rates = parseDisplayRates(JSON.parse(new TextDecoder().decode(bytes)));
    }
  } catch {
    /* Keep exact settlement prices usable when conversion is unavailable. */
  }
  return NextResponse.json(
    { rates },
    { headers: { "Cache-Control": "private, no-store" } },
  );
}
