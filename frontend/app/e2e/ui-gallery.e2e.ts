/*
 * Task 2.3 Check: axe finds no violations in the component gallery, in light and dark,
 * with every overlay open; and light/dark screenshots of every component for the PR.
 * Screenshots are written to frontend/app/screenshots/ (not committed).
 */
import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

const SHOTS = "screenshots";
const overlays = [
  {
    name: "Dialog",
    trigger: "open-dialog",
    ready: "role=dialog",
    scope: "[role=dialog]",
  },
  {
    name: "Sheet",
    trigger: "open-sheet",
    ready: "role=dialog",
    scope: "[role=dialog]",
  },
  {
    name: "Popover",
    trigger: "open-popover",
    ready: "text=Show documents",
    scope: "[data-radix-popper-content-wrapper]",
  },
  {
    name: "DropdownMenu",
    trigger: "open-menu",
    ready: "role=menu",
    scope: "[data-radix-popper-content-wrapper]",
  },
  {
    name: "Select",
    trigger: "open-select",
    ready: "role=listbox",
    scope: "[data-radix-popper-content-wrapper]",
  },
  {
    name: "Combobox",
    trigger: null,
    ready: "role=listbox",
    scope: "[data-radix-popper-content-wrapper]",
  },
  {
    name: "Tooltip",
    trigger: "open-tooltip",
    ready: "role=tooltip",
    scope: "[data-radix-popper-content-wrapper]",
  },
  {
    name: "Toast",
    trigger: "open-toast",
    ready: "text=Source saved",
    scope: "[data-sonner-toaster]",
  },
] as const;

async function expectNoAxeViolations(page: Page, label: string, only?: string) {
  // With a popup open, Radix hides the page (aria-hidden + focus trap, by design), so the
  // popup is checked on its own; the whole page is checked with nothing open.
  const builder = new AxeBuilder({ page });
  if (only) builder.include(only);
  const results = await builder.analyze();
  const summary = results.violations.map(
    (v) =>
      `${v.id} (${v.impact}): ${v.nodes.map((n) => `${n.target.join(" ")} ${n.failureSummary ?? ""}`).join(" | ")}`,
  );
  expect(summary, `axe violations in ${label}`).toEqual([]);
}

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test.beforeEach(async ({ page }) => {
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(`/dev/ui?theme=${theme}`);
      await expect(
        page.getByRole("heading", { level: 1, name: "UI components" }),
      ).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
    });

    test("gallery has no axe violations; screenshot of every section", async ({
      page,
    }) => {
      await expectNoAxeViolations(page, `${theme} gallery`);
      await page.screenshot({
        path: `${SHOTS}/${theme}-00-gallery.png`,
        fullPage: true,
      });
      const sections = page.locator("section[data-gallery]");
      const count = await sections.count();
      for (let i = 0; i < count; i++) {
        const name =
          (await sections.nth(i).getAttribute("data-gallery")) ??
          `section-${i}`;
        const file = name.replace(/[^A-Za-z]+/g, "-");
        await sections.nth(i).screenshot({
          path: `${SHOTS}/${theme}-${String(i + 1).padStart(2, "0")}-${file}.png`,
        });
      }
    });

    for (const overlay of overlays) {
      test(`${overlay.name} open: no axe violations; screenshot`, async ({
        page,
      }) => {
        if (overlay.trigger === null) {
          await page.getByRole("combobox", { name: "Owner" }).click();
        } else if (overlay.name === "Tooltip") {
          await page.getByTestId(overlay.trigger).focus();
        } else {
          await page.getByTestId(overlay.trigger).click();
        }
        await expect(page.locator(overlay.ready).first()).toBeVisible();
        await expectNoAxeViolations(
          page,
          `${theme} ${overlay.name}`,
          overlay.scope,
        );
        await page.screenshot({
          path: `${SHOTS}/${theme}-overlay-${overlay.name}.png`,
        });
      });
    }
  });
}
