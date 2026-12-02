import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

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

test("search and ingestion settings can be tested and saved", async ({
  page,
}) => {
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Settings" })
    .click();
  await expect(
    page.getByRole("heading", {
      name: "Search and ingestion settings",
      level: 1,
    }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Test embedder" }).click();
  await expect(page.getByRole("status")).toContainText("1,024");
  await page.getByRole("button", { name: "Test reranker" }).click();
  await expect(page.getByRole("status")).toContainText("2 scores");

  await page.getByLabel("Maximum file size (MB)").fill("75");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByRole("status")).toContainText("Settings saved");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});
