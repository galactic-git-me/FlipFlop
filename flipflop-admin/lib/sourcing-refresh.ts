/** Refresh only the data used by the selected sourcing tab. */
export async function loadSourcingRefresh<TListings, TQueue>(
  tab: string,
  listingsUrl: string,
  request: <T>(url: string) => Promise<T | null>,
) {
  const [listingsData, queueData] = await Promise.all([
    tab === "listings" ? request<TListings>(listingsUrl) : Promise.resolve(null),
    request<TQueue>("/api/gem-radar/queue-status"),
  ]);
  const failedEndpoints = [
    ...(tab === "listings" && !listingsData ? ["Listings"] : []),
    ...(!queueData ? ["Processing queue"] : []),
  ];
  return { listingsData, queueData, failedEndpoints };
}

export const QUEUE_STATUS_TIMEOUT_MS = 4_000;

export async function fetchSourcingData<T>(url: string, timeoutMs: number): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}
