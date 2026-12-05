import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

// AI models and the audit page (task 6.2). The provider points at an address nothing
// listens on: these tests save settings, they never call a model.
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

test("a provider and two profiles can be added and the default switched", async ({
  page,
}) => {
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "AI models" })
    .click();
  await expect(
    page.getByRole("heading", { name: "AI models", level: 1 }),
  ).toBeVisible();

  await page.getByRole("tab", { name: "Providers" }).click();
  await page.getByRole("button", { name: "Add provider" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Kind").selectOption("openai_compatible");
  await dialog.getByLabel("Name").fill("Internal");
  await dialog.getByLabel("Endpoint").fill("http://127.0.0.1:9/v1");
  await dialog
    .getByLabel("API key (if the server needs one)")
    .fill("e2e-secret-key");
  await dialog.getByRole("button", { name: "Save provider" }).click();
  const providers = page.getByRole("table", { name: "Providers" });
  await expect(providers.getByRole("cell", { name: "Internal" })).toBeVisible();
  await expect(providers.getByText("Saved")).toBeVisible();
  await expect(page.getByText("e2e-secret-key")).toHaveCount(0);

  await page.getByRole("tab", { name: "Profiles" }).click();
  for (const [name, model] of [
    ["Everyday", "openai/small"],
    ["Careful", "openai/large"],
  ] as const) {
    await page.getByRole("button", { name: "Add profile" }).click();
    const form = page.getByRole("dialog");
    await form.getByLabel("Name", { exact: true }).fill(name);
    const chat = form.getByRole("group", { name: "Chat model" });
    await chat.getByLabel("Provider").selectOption("Internal");
    await chat.getByLabel("Model").fill(model);
    const helper = form.getByRole("group", { name: "Helper model" });
    await helper.getByLabel("Provider").selectOption("Internal");
    await helper.getByLabel("Model").fill("openai/small");
    await form.getByRole("button", { name: "Save profile" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  }

  const profiles = page.getByRole("list", { name: "Profiles" });
  const everyday = profiles.getByRole("listitem", { name: "Everyday" });
  const careful = profiles.getByRole("listitem", { name: "Careful" });
  // The first profile becomes the default, unless another test (chat.e2e) added one first.
  const makeEverydayDefault = everyday.getByRole("button", {
    name: "Make default",
  });
  if (await makeEverydayDefault.isVisible()) await makeEverydayDefault.click();
  await expect(everyday.getByText("Default", { exact: true })).toBeVisible();
  await careful.getByRole("button", { name: "Make default" }).click();
  await expect(careful.getByText("Default", { exact: true })).toBeVisible();
  await expect(everyday.getByText("Default", { exact: true })).toHaveCount(0);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("the audit page finds the changes and exports them", async ({ page }) => {
  await signIn(page);
  await page.goto("/portal/audit");
  await expect(
    page.getByRole("heading", { name: "Audit", level: 1 }),
  ).toBeVisible();
  await page.getByLabel("Action").selectOption("model_profile.default");
  await page.getByRole("button", { name: "Search" }).click();
  const table = page.getByRole("table", { name: "Audit entries" });
  await expect(table.getByText("model_profile.default")).toBeVisible();
  await expect(table.getByText(ADMIN)).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export CSV" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^lumen-audit-.*\.csv$/);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
