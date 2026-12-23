// Website source helpers for the portal form (pilot change 2026-12-23). The server does
// the real checks (backend/lumen/connectors/website.py); these only show the admin, while
// typing, what the server will do.

/** Entries of a "one per line" box: trimmed, empty lines dropped. */
export function parseLines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

/** The host of an address as typed ("www.example.com/about" -> "www.example.com"),
 * or null when it is not an http(s) address. */
export function hostOf(address: string): string | null {
  const value = address.trim();
  if (!value) return null;
  // Same rule as the server: "https//x", "https:x" and "mailto:x" are typos, not hosts.
  if (
    !value.includes("://") &&
    /^(?:https?[:/]|[a-z][a-z0-9+.-]*:(?!\d))/i.test(value)
  )
    return null;
  const full = value.includes("://") ? value : `https://${value}`;
  try {
    const url = new URL(full);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    if (url.username || url.password) return null;
    return url.hostname.toLowerCase().replace(/\.$/, "") || null;
  } catch {
    return null;
  }
}

/** The allowed domains the server uses when the box is left empty: the start URLs' hosts. */
export function defaultDomains(config: Record<string, unknown>): string[] {
  const urls = Array.isArray(config.start_urls)
    ? (config.start_urls as string[])
    : [];
  const hosts: string[] = [];
  for (const url of urls) {
    const host = hostOf(url);
    if (host && !hosts.includes(host)) hosts.push(host);
  }
  return hosts;
}

/** True when the admin left Allowed domains empty. */
export function domainsLeftEmpty(config: Record<string, unknown>): boolean {
  const domains = config.allowed_domains;
  return !Array.isArray(domains) || domains.length === 0;
}

export function isLive(config: Record<string, unknown> | undefined): boolean {
  return config?.mode === "live";
}

/** "Live (not stored)" or "Indexed (stored)" for a website source; null for other types. */
export function modeLabel(
  type: string,
  config: Record<string, unknown> | undefined,
): string | null {
  if (type !== "website") return null;
  return isLive(config) ? "Live (not stored)" : "Indexed (stored)";
}
