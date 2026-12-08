/*
 * Lumen's address, from where the widget script came from. The script is always served at
 * `<Lumen>/widget/<file>.js`, so Lumen's address is the script's URL without that last
 * part. This keeps any path in front of it: behind the company portal's reverse proxy,
 * Lumen can live at `https://portal.example.com/chatbot` (pilot, 2026-12-08), and the
 * widget must call `https://portal.example.com/chatbot/api/...`, not the portal's root.
 */

/** Lumen's address for a widget script URL: `https://a.example/chatbot/widget/lumen.js`
 * gives `https://a.example/chatbot`, `https://lumen.example/widget/lumen.js` gives
 * `https://lumen.example`. Any query or hash (a cache-buster) is ignored. */
export function lumenBaseFrom(scriptSrc: string): string {
  const url = new URL(scriptSrc);
  const path = url.pathname.replace(/\/widget\/[^/]*$/, "").replace(/\/+$/, "");
  return url.origin + path;
}
