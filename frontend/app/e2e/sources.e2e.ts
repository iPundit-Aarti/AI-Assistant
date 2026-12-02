/*
 * Task 2.5 Check, automated: the steps of docs/demos/M2.md (part 1) in a real browser
 * against a real backend with its worker (e2e/backend.py): add an upload source, set
 * /Finance/ to role finance, upload a folder, watch the files become indexed.
 * The Check itself is done by a person new to the product, following the same document.
 */
import { join } from "node:path";

import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";
const FOLDER = join(
  import.meta.dirname,
  "..",
  "..",
  "..",
  "deploy",
  "local",
  "demo",
  "M2",
  "company-files",
);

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

async function noAxeViolations(page: Page) {
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
}

function row(page: Page, text: string) {
  return page.getByRole("row").filter({ hasText: text });
}

test("check: M2 — add an upload source, /Finance/ for finance, upload a folder, see it indexed", async ({
  page,
}) => {
  test.setTimeout(300_000); // the first upload loads Docling and Presidio
  await signIn(page);

  // 1. Sources -> Add source (the wizard)
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Sources" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Sources", level: 1 }),
  ).toBeVisible();
  await expect(page.getByText("No sources yet")).toBeVisible();
  await noAxeViolations(page);
  await page.getByRole("link", { name: "Add source" }).first().click();
  await expect(
    page.getByRole("heading", { name: "Add a source", level: 1 }),
  ).toBeVisible();
  await page.getByRole("radio", { name: /Upload/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel("Name").fill("Company files");
  await page.getByRole("button", { name: "Next" }).click();
  await expect(
    page.getByRole("radio", { name: "Everyone who signs in" }),
  ).toBeChecked();
  await noAxeViolations(page);
  await page.getByRole("button", { name: "Next" }).click();
  await expect(
    page.getByRole("radio", { name: /Hold for review/ }),
  ).toBeChecked();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Company files")).toBeVisible(); // the review step
  await page.getByRole("button", { name: "Create source" }).click();
  await expect(
    page.getByRole("heading", { name: "Company files", level: 1 }),
  ).toBeVisible();

  // 2. Access: /Finance/ is for the role finance
  await page.getByRole("tab", { name: "Access" }).click();
  await page.getByLabel("Folder", { exact: true }).fill("/Finance/");
  await page.getByLabel("Roles").fill("finance");
  await page.getByRole("button", { name: "Add rule" }).click();
  await expect(row(page, "/Finance/")).toContainText("Role finance");
  await noAxeViolations(page);

  // 3. Documents: upload the folder; each file shows its own progress
  await page.getByRole("tab", { name: "Documents" }).click();
  await page.getByTestId("choose-folder").setInputFiles(FOLDER);
  await expect(page.getByText("5 of 5 files uploaded")).toBeVisible({
    timeout: 60_000,
  });
  await expect(
    page.getByRole("listitem").filter({ hasText: "Finance/budget-2027.md" }),
  ).toContainText("Uploaded");

  // 4. Watch them become indexed (the table refreshes by itself)
  const documents = page.getByRole("table", { name: "Documents" });
  await expect(
    documents.getByRole("row").filter({ hasText: "Finance/budget-2027.md" }),
  ).toContainText("Indexed", { timeout: 240_000 });
  for (const name of [
    "Handbook/travel-policy.md",
    "Handbook/office-hours.md",
    "Products/pump-xr-4471.md",
  ]) {
    await expect(
      documents.getByRole("row").filter({ hasText: name }),
    ).toContainText("Indexed", {
      timeout: 120_000,
    });
  }
  await expect(
    documents.getByRole("row").filter({ hasText: "HR/salaries.csv" }),
  ).toContainText("Held for review", { timeout: 120_000 });
  await expect(
    documents.getByRole("row").filter({ hasText: "Finance/budget-2027.md" }),
  ).toContainText("Role finance");
  await expect(
    documents.getByRole("row").filter({ hasText: "Handbook/travel-policy.md" }),
  ).toContainText("Everyone");
  await noAxeViolations(page);

  // The folder list shows the rule on /Finance/
  await page.getByRole("tab", { name: "Access" }).click();
  await expect(
    page
      .getByRole("list", { name: "Folders" })
      .getByRole("listitem")
      .filter({ hasText: "Finance" }),
  ).toContainText("Role finance");

  // Home: the cards count what happened
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Home" })
    .click();
  await expect(
    page.getByRole("region", { name: "Held for review" }),
  ).toContainText("1");
  await expect(page.getByRole("region", { name: "Sources" })).toContainText(
    "1",
  );
  await noAxeViolations(page);
});

test("the sources list and source settings", async ({ page }) => {
  await signIn(page);
  await page.goto("/portal/sources");
  await expect(row(page, "Company files")).toContainText("Upload");
  await row(page, "Company files")
    .getByRole("link", { name: "Company files" })
    .click();
  await page.getByRole("tab", { name: "Settings" }).click();
  await page.getByLabel("Name").fill("Company files 2026");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(
    page.getByRole("heading", { name: "Company files 2026", level: 1 }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(page.getByText("Uploads don't sync")).toBeVisible();
});
