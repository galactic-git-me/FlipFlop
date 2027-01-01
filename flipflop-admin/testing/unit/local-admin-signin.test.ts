// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const localOrigin = "http://127.0.0.1:4312";
const api = "http://127.0.0.1:4311";
const email = "admin@example.com";
const fetchBackend = vi.fn();

beforeEach(() => {
  vi.resetModules();
  vi.stubEnv("NODE_ENV", "development");
  vi.stubEnv("BACKEND_URL", api);
  vi.stubEnv("FLIPFLOP_LOCAL_ADMIN_ORIGIN", localOrigin);
  vi.stubEnv("FLIPFLOP_LOCAL_ADMIN_KEY", "synthetic-unit-test-key");
  fetchBackend.mockReset().mockResolvedValue(Response.json({ access_token: "fixture-token" }));
  vi.stubGlobal("fetch", fetchBackend);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

async function submit(body: object, extraHeaders: Record<string, string> = {}) {
  const { POST } = await import("../../app/api/session/login/route");
  return POST(new NextRequest(`${localOrigin}/api/session/login`, {
    method: "POST",
    body: JSON.stringify(body),
    headers: {
      host: "127.0.0.1:4312",
      origin: localOrigin,
      "sec-fetch-site": "same-origin",
      "x-forwarded-for": "127.0.0.1",
      ...extraHeaders,
    },
  }));
}

it("exchanges a local browser sign-in for an httpOnly session", async () => {
  const response = await submit({ email });
  expect(response.status).toBe(200);
  expect(response.headers.get("Set-Cookie")).toMatch(/admin_session=fixture-token.*HttpOnly/i);
  expect(fetchBackend).toHaveBeenCalledWith(`${api}/api/admin/auth/dev-login`, expect.objectContaining({
    redirect: "error",
    headers: expect.objectContaining({ "X-FlipFlop-Local-Admin": "synthetic-unit-test-key" }),
  }));
});

const indirectRequestHeaders: Record<string, string>[] = [
  { origin: "https://admin.example.test" },
  { "sec-fetch-site": "cross-site" },
  { "x-forwarded-for": "203.0.113.7" },
];

it.each(indirectRequestHeaders)("requires a direct same-origin local browser request", async (headers) => {
  expect((await submit({ email }, headers)).status).toBe(400);
  expect(fetchBackend).not.toHaveBeenCalled();
});

it.each([
  ["NODE_ENV", "production"],
  ["FLIPFLOP_LOCAL_ADMIN_KEY", ""],
  ["BACKEND_URL", "https://api.example.test"],
])("fails closed when %s does not match the local configuration", async (name, value) => {
  vi.stubEnv(name, value);
  expect((await submit({ email })).status).toBe(400);
  expect(fetchBackend).not.toHaveBeenCalled();
});

it("uses normal password sign-in without sending the launcher key", async () => {
  expect((await submit({ email, password: "fixture-password" })).status).toBe(200);
  expect(fetchBackend).toHaveBeenCalledWith(`${api}/api/admin/auth/login`, expect.objectContaining({
    headers: { "Content-Type": "application/json" },
  }));
});
