import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

// The portal's Widget page (task 7.3 Check): changing the accent colour updates the
// preview immediately (before saving). That the example host page shows the saved
// colour on reload is checked in frontend/widget/e2e/widget.e2e.ts and in the backend
// test test_widget_settings.py.
const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";

test.skip(
  !process.env.LUMEN_TEST_DATABASE_URL,
  "needs a test database: set LUMEN_TEST_DATABASE_URL (a Postgres superuser login)",
);
test.describe.configure({ mode: "serial" });

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(ADMIN);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("heading", { name: "Home", level: 1 }),
  ).toBeVisible();
}

const background = (page: Page, testId: string) =>
  page
    .getByTestId(testId)
    .evaluate((element) => getComputedStyle(element).backgroundColor);

test("a widget is added, its secret shown once, and the preview follows the accent colour", async ({
  page,
}) => {
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Widget" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Widget", level: 1 }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Add widget" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Intranet");
  await dialog.getByLabel("Allowed sites").fill("https://intranet.example.com");
  await dialog.getByRole("button", { name: "Add widget" }).click();
  const secret = await dialog.getByLabel("Signing secret").inputValue();
  expect(secret.length).toBeGreaterThanOrEqual(32);
  await dialog
    .getByRole("button", { name: /Open the widget's settings/ })
    .click();
  await expect(
    page.getByRole("heading", { name: "Intranet", level: 1 }),
  ).toBeVisible();

  // Check: the preview changes as soon as the colour changes, before saving.
  expect(await background(page, "widget-preview-launcher")).toBe(
    "rgb(15, 118, 110)",
  );
  await page.getByLabel("Accent colour", { exact: true }).fill("#b91c1c");
  await expect
    .poll(() => background(page, "widget-preview-launcher"))
    .toBe("rgb(185, 28, 28)");
  expect(await background(page, "widget-preview-send")).toBe(
    "rgb(185, 28, 28)",
  );
  await page.getByLabel("Window title (optional)").fill("Help desk");
  await expect(page.getByTestId("widget-preview")).toContainText("Help desk");
  await page.getByLabel("Greeting (optional)").fill("Welcome to support.");
  await expect(page.getByTestId("widget-preview")).toContainText(
    "Welcome to support.",
  );

  await page.getByRole("button", { name: "Save widget" }).click();
  await expect(page.getByText("Widget saved.")).toBeVisible();

  // After a reload the saved settings are back; the secret is never shown again.
  await page.reload();
  await expect(page.getByLabel("Accent colour", { exact: true })).toHaveValue(
    "#b91c1c",
  );
  await expect
    .poll(() => background(page, "widget-preview-launcher"))
    .toBe("rgb(185, 28, 28)");
  await expect(page.getByText(secret)).toHaveCount(0);
  // The section and its code block are both named "Embed code" (task 7.3).
  await expect(page.getByRole("region", { name: "Embed code" })).toContainText(
    'widget-id="',
  );
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("a new signing secret is shown once after confirming", async ({
  page,
}) => {
  await signIn(page);
  await page.goto("/portal/widget");
  await page.getByRole("link", { name: "Intranet" }).click();
  await page.getByRole("button", { name: "Make a new signing secret" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Make a new secret" }).click();
  const secret = await dialog.getByLabel("Signing secret").inputValue();
  expect(secret.length).toBeGreaterThanOrEqual(32);
  await dialog.getByRole("button", { name: "I've stored it" }).click();
  await expect(page.getByText(secret)).toHaveCount(0);
});
