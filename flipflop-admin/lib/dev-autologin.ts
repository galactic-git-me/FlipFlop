import { SignJWT } from "jose";
import type { NextRequest } from "next/server";

// Same audience the backend issues and verifies (flipflop-api admin_auth_service).
const ADMIN_TOKEN_AUDIENCE = "flipflop-admin";
const SESSION_SECONDS = 60 * 60 * 12;
const LOCAL_HOSTNAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);

// `next dev` itself adds x-forwarded-for/-host/-port/-proto to every request,
// even a browser connecting straight to localhost (x-forwarded-for is the
// socket address, e.g. "::1"). Those four are therefore allowed, but only with
// loopback/matching values. Headers that Next never adds and that proxies and
// tunnels do add are refused outright.
const PROXY_ONLY_HEADERS = [
  "forwarded",
  "x-real-ip",
  "cf-connecting-ip",
  "cf-ray",
  "true-client-ip",
  "via",
];

function isLoopbackAddress(value: string): boolean {
  const address = value.trim().toLowerCase().replace(/^\[|\](?::\d+)?$/g, "").replace(/^::ffff:/, "");
  return address === "::1" || address === "localhost" || /^127(?:\.\d{1,3}){3}(?::\d+)?$/.test(address);
}

function forwardingLooksLocal(headers: Headers, host: string): boolean {
  if (PROXY_ONLY_HEADERS.some(name => headers.has(name))) return false;
  const forwardedFor = headers.get("x-forwarded-for");
  // Every hop must be loopback; a tunnel appends the real client address.
  if (forwardedFor && !forwardedFor.split(",").every(isLoopbackAddress)) return false;
  const forwardedHost = headers.get("x-forwarded-host");
  if (forwardedHost && forwardedHost.trim().toLowerCase() !== (headers.get("host") ?? host).trim().toLowerCase()) return false;
  const forwardedProto = headers.get("x-forwarded-proto");
  if (forwardedProto && forwardedProto.trim().toLowerCase() !== "http") return false;
  return true;
}

export function devAutologinAdminId(): number | null {
  if (process.env.ADMIN_DEV_AUTOLOGIN !== "1") return null;
  if (process.env.NODE_ENV !== "development") return null;
  const id = Number(process.env.ADMIN_DEV_AUTOLOGIN_ID);
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** True only for a development server reached directly as localhost, with the
 * explicit opt-in flag and an explicit admin id. Never true in production,
 * behind a proxy/tunnel, or when opened via a LAN IP or public hostname.
 * Headers added by `next dev` itself (loopback x-forwarded-*) do not count. */
export function isDevAutologinRequest(request: NextRequest): boolean {
  if (devAutologinAdminId() === null) return false;
  if (!LOCAL_HOSTNAMES.has(request.nextUrl.hostname)) return false;
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "").toLowerCase();
  if (!LOCAL_HOSTNAMES.has(host)) return false;
  return forwardingLooksLocal(request.headers, host);
}

const TAILSCALE_LOGIN_HEADER = "tailscale-user-login";

/** Tailnet logins (comma-separated, ADMIN_DEV_TAILSCALE_LOGINS) allowed to sign
 * straight into the dev admin. Empty unless explicitly set. */
export function devTailscaleLogins(): Set<string> {
  const raw = process.env.ADMIN_DEV_TAILSCALE_LOGINS ?? "";
  return new Set(raw.split(",").map(login => login.trim().toLowerCase()).filter(Boolean));
}

/** True only for a dev server that `tailscale serve` forwards to, for a tailnet
 * login on the allowlist. `tailscale serve` sets Tailscale-User-Login from the
 * verified tailnet identity. The dev server binds 127.0.0.1 only, so only serve
 * (or a process already on this machine) can reach it. Never true in production. */
export function isDevTailscaleAutologinRequest(request: NextRequest): boolean {
  if (devAutologinAdminId() === null) return false;
  const login = request.headers.get(TAILSCALE_LOGIN_HEADER)?.trim().toLowerCase();
  if (!login) return false;
  return devTailscaleLogins().has(login);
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
