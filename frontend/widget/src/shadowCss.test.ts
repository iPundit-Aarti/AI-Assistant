import { describe, expect, it } from "vitest";

import { shadowCss } from "./shadowCss";

describe("shadowCss", () => {
  it("sizes in px, so a host page's root font size can't scale the widget", () => {
    expect(shadowCss(".p-4{padding:1rem}.m-1{margin:-.25rem}")).toBe(
      ".p-4{padding:16px}.m-1{margin:-4px}",
    );
  });

  it("keeps rem written inside escaped class names", () => {
    expect(shadowCss(".w-\\[2rem\\]{width:2rem}")).toBe(
      ".w-\\[2rem\\]{width:32px}",
    );
    expect(
      shadowCss(".w-\\[calc\\(100\\%-2rem\\)\\]{width:calc(100% - 2rem)}"),
    ).toBe(".w-\\[calc\\(100\\%-2rem\\)\\]{width:calc(100% - 32px)}");
  });

  it("gives @property variables their initial values (ignored in shadow roots)", () => {
    const css = [
      "@layer theme, base, components, utilities;",
      '@property --tw-shadow{syntax:"*";inherits:false;initial-value:0 0 #0000}',
      '@property --tw-ring-inset{syntax:"*";inherits:false}',
      ".shadow{box-shadow:var(--tw-shadow)}",
    ].join("");
    const out = shadowCss(css);
    expect(out.startsWith(css)).toBe(true);
    expect(out).toContain(
      "@layer base{:host,*,::before,::after,::backdrop{--tw-shadow:0 0 #0000;--tw-ring-inset:initial}}",
    );
  });

  it("adds nothing when there are no @property rules", () => {
    expect(shadowCss("a{color:red}")).toBe("a{color:red}");
  });
});
