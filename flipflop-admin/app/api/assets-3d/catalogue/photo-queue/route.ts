import { NextRequest, NextResponse } from "next/server";
const API_URL = process.env.BACKEND_URL || process.env.FLIPFLOP_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:4311";
export async function GET(request: NextRequest) {
  let failure: unknown;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      const response = await fetch(`${API_URL}/api/assets-3d/catalogue/photo-queue`, {
        cache: "no-store", headers: { cookie: request.headers.get("cookie") || "", authorization: request.headers.get("authorization") || "" },
      });
      const payload = await response.json().catch(() => ({ detail: `Photo inventory returned HTTP ${response.status}` }));
      return NextResponse.json(payload, { status: response.status });
    } catch (error) {
      failure = error;
      if (attempt < 2) await new Promise(resolve => setTimeout(resolve, 350 * (attempt + 1)));
    }
  }
  console.error("Could not load catalogue photo inventory after transient retries", failure);
  return NextResponse.json({ detail: "Catalogue photos are temporarily unavailable. Try refreshing." }, { status: 502 });
}
