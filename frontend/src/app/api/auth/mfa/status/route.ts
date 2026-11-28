import { NextResponse } from "next/server";

import { pendingMfaProof } from "@/lib/session";

export async function GET() {
  const proof = await pendingMfaProof();
  return NextResponse.json(
    proof
      ? {
          pending: true,
          enrollment_required: proof.enrollmentRequired,
          can_skip: proof.canSkip,
        }
      : { pending: false },
    { headers: { "Cache-Control": "no-store" } },
  );
}
