import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import path from "node:path";

const page = readFileSync(path.resolve(process.cwd(), "app/sourcing/page.tsx"), "utf8");

it("stops the initial queue and pipeline loading indicators after request failures", () => {
  expect(page).toContain('if (path === "/api/gem-radar/pipeline-status") setStatusLoaded(true)');
  expect(page).toContain("setComponentGemsLoading(false);");
  expect(page).toContain("setMarketSnapshotRetrying(true)");
});

it("spaces expensive pipeline polls and gives loaded market data time to return", () => {
  expect(page).toContain("setTimeout(() => void poll(), 30_000)");
  expect(page).not.toContain("if (loading) return;");
  expect(page).toContain('readStatus("/api/gem-radar/pipeline-status").then(applyStatus)');
  expect(page).toContain("Queue status unavailable.");
});
