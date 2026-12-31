import { NextRequest, NextResponse } from "next/server";
import { ADMIN_SESSION_COOKIE } from "@/lib/admin-session";
import { forwardingLooksLocal } from "@/lib/dev-autologin";

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:4311";

const localOrigins = new Set([
  process.env.FLIPFLOP_LOCAL_ADMIN_ORIGIN,
  process.env.FLIPFLOP_LOCAL_ADMIN_ORIGIN?.replace("127.0.0.1", "localhost"),
]);

/** Proxies to the real backend login (flipflop-api /api/admin/auth/login) and, on
 * success, stores the returned JWT as an httpOnly cookie on this app's own origin —
 * a browser can't set httpOnly cookies itself, so this route does it server-side. */
export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => null);
  const localKey = process.env.FLIPFLOP_LOCAL_ADMIN_KEY;
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  // The launcher binds this instance to loopback. Origin and Host also keep
  // unrelated browser origins from using the local listener.
  const passwordless =
    process.env.NODE_ENV === "development" &&
    Boolean(localKey) &&
    backendUrl === "http://127.0.0.1:4311" &&
    Boolean(origin && localOrigins.has(origin) && origin === `http://${host}`) &&
    forwardingLooksLocal(request.headers, host ?? "") &&
    request.headers.get("sec-fetch-site") === "same-origin" &&
    Boolean(body?.email) &&
    body?.password === undefined;
  if (!passwordless && (!body?.email || !body?.password)) {
    return NextResponse.json({ error: "Email and password are required" }, { status: 400 });
  }

  let backendResponse: Response;
  try {
    backendResponse = await fetch(
      `${backendUrl}/api/admin/auth/${passwordless ? "dev-login" : "login"}`,
      {
        method: "POST",
        headers: passwordless && localKey
          ? { "Content-Type": "application/json", "X-FlipFlop-Local-Admin": localKey }
          : { "Content-Type": "application/json" },
        body: JSON.stringify(
          passwordless ? { email: body.email } : { email: body.email, password: body.password },
        ),
        cache: "no-store",
        redirect: passwordless ? "error" : "follow",
      },
    );
  } catch (error) {
    console.error("Admin login backend request failed", error);
    return NextResponse.json(
      { error: "Could not reach the login server. Please try again or check that the backend is running." },
      { status: 503 },
    );
  }

  if (!backendResponse.ok) {
    return NextResponse.json({ error: "Invalid email or password" }, { status: 401 });
  }

  const { access_token } = await backendResponse.json();

  const response = NextResponse.json({ ok: true });
  const maxAge = 60 * 60 * 12; // matches the 12h expiry set in admin_auth_service.py
  // The admin is often opened from a phone over the local network using
  // http://<computer-ip>:4312, even when Next is running in production mode.
  // A Secure cookie is silently rejected in that case, which looks like a
  // successful submit followed by an immediate reload of /login. Follow the
  // actual request protocol instead of NODE_ENV.
  const secure = request.nextUrl.protocol === "https:";

  // Keep the admin JWT exclusively in an httpOnly cookie. API calls go through
  // the same-origin proxy, which attaches the bearer token server-side.
  response.cookies.set(ADMIN_SESSION_COOKIE, access_token, {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge,
  });
  response.cookies.delete("admin_token");
  return response;
}
