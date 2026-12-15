import { SignJWT } from "jose";
import type { NextRequest } from "next/server";

// Same audience the backend issues and verifies (flipflop-api admin_auth_service).
const ADMIN_TOKEN_AUDIENCE = "flipflop-admin";
const SESSION_SECONDS = 60 * 60 * 12;
const LOCAL_HOSTNAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);

// A reverse proxy or tunnel forwards public traffic to this process from the
// local machine, so "the socket is loopback" proves nothing. These headers are
// added by proxies and tunnels; a genuine browser on this machine never sends them.
const FORWARDING_HEADERS = [
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "x-real-ip",
  "forwarded",
  "cf-connecting-ip",
  "cf-ray",
  "true-client-ip",
];

export function devAutologinAdminId(): number | null {
  if (process.env.ADMIN_DEV_AUTOLOGIN !== "1") return null;
  if (process.env.NODE_ENV !== "development") return null;
  const id = Number(process.env.ADMIN_DEV_AUTOLOGIN_ID);
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** True only for a development server reached directly as localhost, with the
 * explicit opt-in flag and an explicit admin id. Never true in production,
 * behind a proxy/tunnel, or when opened via a LAN IP or public hostname. */
export function isDevAutologinRequest(request: NextRequest): boolean {
  if (devAutologinAdminId() === null) return false;
  if (!LOCAL_HOSTNAMES.has(request.nextUrl.hostname)) return false;
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "").toLowerCase();
  if (!LOCAL_HOSTNAMES.has(host)) return false;
  return !FORWARDING_HEADERS.some(name => request.headers.has(name));
}

export const DEV_AUTOLOGIN_COOKIE_OPTIONS = {
  httpOnly: true,
  secure: false,
  sameSite: "lax" as const,
  path: "/",
  maxAge: SESSION_SECONDS,
};

/** Mints the same kind of admin token the backend login would issue. */
export async function mintDevAdminToken(): Promise<string | null> {
  const adminId = devAutologinAdminId();
  const secret = process.env.ADMIN_JWT_SECRET;
  if (adminId === null || !secret) return null;
  return new SignJWT({})
    .setProtectedHeader({ alg: "HS256" })
    .setSubject(String(adminId))
    .setAudience(ADMIN_TOKEN_AUDIENCE)
    .setIssuedAt()
    .setExpirationTime(`${SESSION_SECONDS}s`)
    .sign(new TextEncoder().encode(secret));
}

/** Only same-origin absolute paths; anything else falls back to the dashboard. */
export function safeNextPath(value: string | null): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return "/";
  return value.startsWith("/login") ? "/" : value;
}
