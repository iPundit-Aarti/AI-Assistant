// The path Lumen is published under (pilot under the company portal's `/chatbot`,
// 2026-12-08). The server writes `<base href="/chatbot/">` into every page from its
// `server.public_url`; at a site's root it is `<base href="/">`. The build uses relative
// addresses (`./assets/...`), so the page's files follow the <base>; the router and the
// API calls use this path.

/** "/chatbot" for a <base href> of "/chatbot/", "" for "/" or no <base>. */
export function basePathFrom(
  href: string | null | undefined,
  pageUrl: string,
): string {
  if (!href) return "";
  return new URL(href, pageUrl).pathname.replace(/\/+$/, "");
}

/** This page's base path: "/chatbot" under a path of another site, "" at a site's root. */
export function basePath(): string {
  return basePathFrom(
    document.querySelector("base")?.getAttribute("href"),
    window.location.href,
  );
}
