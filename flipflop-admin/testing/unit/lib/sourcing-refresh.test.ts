import { afterEach, expect, it, vi } from "vitest";
import { fetchSourcingData, QUEUE_STATUS_TIMEOUT_MS } from "../../../lib/sourcing-refresh";

afterEach(() => { vi.unstubAllGlobals(); });

it("allows a listing response to finish while the queue request is pending", async () => {
  let failQueue!: (error: Error) => void;
  const pending = new Promise<Response>((_resolve, reject) => { failQueue = reject; });
  vi.stubGlobal("fetch", vi.fn((url: string) =>
    url === "/queue" ? pending : Promise.resolve(Response.json({ items: [1] }))));
  const queue = fetchSourcingData("/queue", QUEUE_STATUS_TIMEOUT_MS);
  await expect(fetchSourcingData("/listings", 30_000)).resolves.toEqual({ items: [1] });
  const failure = expect(queue).rejects.toThrow("queue timed out");
  failQueue(new Error("queue timed out"));
  await failure;
});

it("passes a four-second deadline to queue fetches and rejects HTTP errors", async () => {
  const timeout = vi.spyOn(AbortSignal, "timeout");
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 503 })));
  try {
    await expect(fetchSourcingData("/queue", QUEUE_STATUS_TIMEOUT_MS)).rejects.toThrow("HTTP 503");
    expect(timeout).toHaveBeenCalledWith(4_000);
  } finally {
    timeout.mockRestore();
  }
});
