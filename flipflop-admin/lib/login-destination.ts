export function safeLoginDestination(requestedPath: string | null, origin: string): string {
  if (!requestedPath?.startsWith("/")) return "/";

  try {
    const candidate = new URL(requestedPath, origin);
    // URL normalization can produce a protocol-relative-looking pathname even
    // when the parsed origin matches; returning that path would escape when
    // passed to location.replace().
    if (candidate.origin !== origin || candidate.pathname.startsWith("//")) return "/";
    return `${candidate.pathname}${candidate.search}${candidate.hash}`;
  } catch {
    return "/";
  }
}
