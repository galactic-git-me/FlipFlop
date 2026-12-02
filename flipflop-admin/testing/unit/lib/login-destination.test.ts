import { describe, expect, it } from "vitest";
import { safeLoginDestination } from "@/lib/login-destination";

describe("safe login destination", () => {
  const origin = "https://admin.example.test";

  it("preserves a requested internal path and query", () => {
    expect(safeLoginDestination("/admin/google-shopping?tab=merchant", origin)).toBe(
      "/admin/google-shopping?tab=merchant",
    );
  });

  it.each([
    null,
    "",
    "https://attacker.example/",
    "//attacker.example/",
    "/\\attacker.example/",
    "/internal/..//attacker.example/",
  ])("falls back to admin home for unsafe destination %s", (requestedPath) => {
    expect(safeLoginDestination(requestedPath, origin)).toBe("/");
  });
});
