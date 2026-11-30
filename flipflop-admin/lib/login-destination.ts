export function safeLoginDestination(requestedPath: string | null, origin: string): string {
  if (!requestedPath?.startsWith("/")) return "/";

  try {
    const candidate = new URL(requestedPath, origin);
    if (candidate.origin !== origin) return "/";
    return `${candidate.pathname}${candidate.search}${candidate.hash}`;
  } catch {
    return "/";
  }
}
