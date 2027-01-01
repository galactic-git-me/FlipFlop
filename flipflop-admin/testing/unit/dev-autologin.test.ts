// @vitest-environment node
import { NextRequest } from "next/server";
import { jwtVerify } from "jose";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  isDevAutologinRequest,
  isDevTailscaleAutologinRequest,
  mintDevAdminToken,
  safeNextPath,
} from "../../lib/dev-autologin.ts";
import { proxy } from "../../proxy.ts";

const SECRET = "x".repeat(40);

function enable() {
  vi.stubEnv("NODE_ENV", "development");
  vi.stubEnv("ADMIN_DEV_AUTOLOGIN", "1");
  vi.stubEnv("ADMIN_DEV_AUTOLOGIN_ID", "1");
  vi.stubEnv("ADMIN_JWT_SECRET", SECRET);
}

// A real server always receives a Host header; NextRequest does not invent one.
const at = (url: string, headers: Record<string, string> = {}) =>
  new NextRequest(url, { headers: { host: new URL(url).host, ...headers } });
const local = (path = "/", headers: Record<string, string> = {}) =>
  at(`http://localhost:4312${path}`, headers);

const TAILNET_HOST = "http://prometheus-ts.tail0862d0.ts.net";
const ALLOWED_LOGIN = "Owner@Example.test";
// What `tailscale serve` forwards: the tailnet host name and the verified login.
const tailnet = (path = "/", headers: Record<string, string> = {}) =>
  at(`${TAILNET_HOST}${path}`, { "tailscale-user-login": ALLOWED_LOGIN, ...headers });

describe("tailnet admin auto-login", () => {
  beforeEach(() => { vi.unstubAllEnvs(); delete process.env.PLAYWRIGHT_TEST; });
  afterEach(() => { vi.unstubAllEnvs(); });

  const allowlist = () => vi.stubEnv("ADMIN_DEV_TAILSCALE_LOGINS", "owner@example.test, other@example.test");

  it("applies to an allowlisted tailnet login, case-insensitively", () => {
    enable();
    allowlist();
    expect(isDevTailscaleAutologinRequest(tailnet())).toBe(true);
  });

  it("does not apply to a tailnet login that is not on the allowlist", () => {
    enable();
    allowlist();
    expect(isDevTailscaleAutologinRequest(tailnet("/", { "tailscale-user-login": "stranger@example.test" }))).toBe(false);
  });

  it("does not apply without a tailscale identity header", () => {
    enable();
    allowlist();
    expect(isDevTailscaleAutologinRequest(at(`${TAILNET_HOST}/`))).toBe(false);
  });

  it("does not apply when the allowlist is empty or unset", () => {
    enable();
    expect(isDevTailscaleAutologinRequest(tailnet())).toBe(false);
    vi.stubEnv("ADMIN_DEV_TAILSCALE_LOGINS", " , ");
    expect(isDevTailscaleAutologinRequest(tailnet())).toBe(false);
  });

  it.each([
    ["autologin flag off", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN", "")],
    ["production build", () => vi.stubEnv("NODE_ENV", "production")],
    ["no admin id", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN_ID", "")],
  ])("never applies on the tailnet when %s", (_name, breakIt) => {
    enable();
    allowlist();
    breakIt();
    expect(isDevTailscaleAutologinRequest(tailnet())).toBe(false);
  });

  it("signs an allowlisted tailnet device straight in, with no login redirect", async () => {
    enable();
    allowlist();
    const response = await proxy(tailnet("/playbooks"));
    expect(response.headers.get("location")).toBeNull();
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain("admin_session=");
    expect(cookie.toLowerCase()).toContain("httponly");
  });

  it("still sends a non-allowlisted tailnet device to the login page", async () => {
    enable();
    allowlist();
    const response = await proxy(tailnet("/playbooks", { "tailscale-user-login": "stranger@example.test" }));
    expect(response.headers.get("location")).toContain("/login?reason=session_missing");
  });
});

describe("localhost admin auto-login", () => {
  beforeEach(() => { vi.unstubAllEnvs(); delete process.env.PLAYWRIGHT_TEST; });
  afterEach(() => { vi.unstubAllEnvs(); });

  it("applies to a direct localhost request when explicitly enabled", () => {
    enable();
    expect(isDevAutologinRequest(local())).toBe(true);
    expect(isDevAutologinRequest(at("http://127.0.0.1:4312/"))).toBe(true);
  });

  it.each([
    ["flag not set", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN", "")],
    ["flag is not exactly 1", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN", "true")],
    ["production build", () => vi.stubEnv("NODE_ENV", "production")],
    ["no admin id", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN_ID", "")],
    ["non-numeric admin id", () => vi.stubEnv("ADMIN_DEV_AUTOLOGIN_ID", "admin")],
  ])("never applies when %s", (_name, breakIt) => {
    enable();
    breakIt();
    expect(isDevAutologinRequest(local())).toBe(false);
  });

  it.each([
    ["LAN address", "http://192.168.1.20:4312/"],
    ["public hostname", "https://admin.example.test/"],
    ["localhost lookalike", "http://localhost.evil.test/"],
  ])("never applies to a %s", (_name, url) => {
    enable();
    expect(isDevAutologinRequest(at(url))).toBe(false);
  });

  // What `next dev` itself adds to a browser connecting straight to localhost.
  const NEXT_DEV_HEADERS = {
    "x-forwarded-for": "::1",
    "x-forwarded-host": "localhost:4312",
    "x-forwarded-port": "4312",
    "x-forwarded-proto": "http",
  };

  it("still applies when only the headers next dev adds itself are present", () => {
    enable();
    expect(isDevAutologinRequest(local("/", NEXT_DEV_HEADERS))).toBe(true);
    expect(isDevAutologinRequest(local("/", { ...NEXT_DEV_HEADERS, "x-forwarded-for": "127.0.0.1" }))).toBe(true);
    expect(isDevAutologinRequest(local("/", { ...NEXT_DEV_HEADERS, "x-forwarded-for": "::ffff:127.0.0.1" }))).toBe(true);
  });

  it.each([
    ["public client address", { "x-forwarded-for": "203.0.113.9" }],
    ["loopback value followed by the real client", { "x-forwarded-for": "127.0.0.1, 203.0.113.9" }],
    ["forwarded host that differs from Host", { "x-forwarded-host": "admin.example.test" }],
    ["https forwarded proto", { "x-forwarded-proto": "https" }],
    ["forwarded", { forwarded: "for=203.0.113.9" }],
    ["x-real-ip", { "x-real-ip": "127.0.0.1" }],
    ["cf-connecting-ip", { "cf-connecting-ip": "127.0.0.1" }],
    ["cf-ray", { "cf-ray": "abc" }],
    ["true-client-ip", { "true-client-ip": "127.0.0.1" }],
    ["via", { via: "1.1 proxy" }],
  ])("never applies for proxy or tunnel traffic: %s", (_name, extra) => {
    enable();
    expect(isDevAutologinRequest(local("/", { ...NEXT_DEV_HEADERS, ...extra }))).toBe(false);
  });

  it("never applies when the Host header names something other than localhost", () => {
    enable();
    expect(isDevAutologinRequest(local("/", { host: "admin.example.test" }))).toBe(false);
  });

  it("mints a token the real session verifier accepts, for the configured admin", async () => {
    enable();
    const token = await mintDevAdminToken();
    const { payload } = await jwtVerify(token!, new TextEncoder().encode(SECRET), { audience: "flipflop-admin" });
    expect(payload.sub).toBe("1");
    expect(payload.exp! - payload.iat!).toBe(60 * 60 * 12);
  });

  it("mints nothing without a secret", async () => {
    enable();
    vi.stubEnv("ADMIN_JWT_SECRET", "");
    expect(await mintDevAdminToken()).toBeNull();
  });

  it("signs a localhost page request in and sets an httpOnly session cookie", async () => {
    enable();
    const response = await proxy(local("/playbooks"));
    expect(response.headers.get("location")).toBeNull();
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain("admin_session=");
    expect(cookie.toLowerCase()).toContain("httponly");
  });

  it("still requires login for the same request through a tunnel", async () => {
    enable();
    const response = await proxy(local("/playbooks", { ...NEXT_DEV_HEADERS, "x-forwarded-for": "203.0.113.9" }));
    expect(response.headers.get("location")).toContain("/login?reason=session_missing");
  });

  it("sends the login page back to the requested page", async () => {
    enable();
    const response = await proxy(local("/login?next=%2Fcatalogue%2Fcases"));
    expect(response.headers.get("location")).toBe("http://localhost:4312/catalogue/cases");
  });

  it.each([
    ["//evil.test/x", "/"],
    ["https://evil.test", "/"],
    ["/\\evil.test", "/"],
    ["/login", "/"],
    [null, "/"],
    ["/catalogue/cases?status=hidden", "/catalogue/cases?status=hidden"],
  ])("only follows same-origin next paths (%s)", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});
