export const QUEUE_STATUS_TIMEOUT_MS = 4_000;

export async function fetchSourcingData<T>(url: string, timeoutMs: number): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

export const QUEUE_STATUS_TIMEOUT_MS = 4_000;

export async function fetchSourcingData<T>(url: string, timeoutMs: number): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(timeoutMs) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}
