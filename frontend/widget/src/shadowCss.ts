/*
 * The widget's stylesheet, made to work inside a shadow root (DESIGN §16.3).
 * - Sizes in px: Tailwind sizes in rem, which follow the host page's root font size
 *   (`html { font-size: 10px }` would shrink the widget).
 * - Browsers ignore `@property` inside a shadow root, so Tailwind's variables (shadows,
 *   rings, transforms) would have no starting value; they get one on every element in
 *   the base layer, where utilities still override them.
 */

const PROPERTY = /@property\s+(--[\w-]+)\s*\{([^}]*)\}/g;
const INITIAL = /initial-value\s*:\s*([^;]+?)\s*(?:;|$)/;
// A number followed by rem, not inside an escaped class name like `w-\[2rem\]` or
// `w-\[calc\(100\%-2rem\)\]` (escapes come right before or after it there).
const REM = /(?<![\w\\[.])(\d*\.?\d+)rem(?![\w\\-])/g;

export function shadowCss(css: string): string {
  const px = css.replace(
    REM,
    (_, value: string) => `${Number((parseFloat(value) * 16).toFixed(3))}px`,
  );
  const fallbacks = [...css.matchAll(PROPERTY)].map(
    ([, name, body]) => `${name}:${INITIAL.exec(body ?? "")?.[1] ?? "initial"}`,
  );
  if (fallbacks.length === 0) return px;
  return `${px}@layer base{:host,*,::before,::after,::backdrop{${fallbacks.join(";")}}}`;
}
