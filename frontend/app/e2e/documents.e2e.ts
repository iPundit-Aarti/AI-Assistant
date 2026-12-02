import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";
const SALARIES = Buffer.from(
  "Name,Salary\nAlice Smith,85000\nBob Jones,72000\n",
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

test("review a held document, restrict it, and search all indexed documents", async ({
  page,
}) => {
  await signIn(page);
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Sources" })
    .click();
  await page.getByRole("link", { name: "Add source" }).first().click();
  await page.getByRole("radio", { name: /Upload/ }).check();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel("Name").fill("Review test");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Create source" }).click();

  await page.getByTestId("choose-files").setInputFiles({
    name: "salaries.csv",
    mimeType: "text/csv",
    buffer: SALARIES,
  });
  const uploaded = page.getByRole("table", { name: "Documents" });
  await expect(
    uploaded.getByRole("row").filter({ hasText: "salaries.csv" }),
  ).toContainText("Held for review", { timeout: 120_000 });

  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Review" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Review", level: 1 }),
  ).toBeVisible();
  await row(page, "salaries.csv")
    .getByRole("link", { name: "salaries.csv" })
    .click();
  await expect(page.locator("mark").first()).toBeVisible();
  await noAxeViolations(page);

  await page.getByRole("button", { name: "Restrict and index" }).click();
  await page.getByLabel("Roles or principals").fill("hr");
  await page.getByRole("button", { name: "Restrict and index" }).last().click();
  await expect(page.getByText("Indexed", { exact: true })).toBeVisible({
    timeout: 120_000,
  });
  await expect(page.getByText("Role hr", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "History" })).toContainText(
    "pii.decision",
  );
  await noAxeViolations(page);

  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "Documents" })
    .click();
  await page.getByLabel("Document name or path").fill("salaries.csv");
  await page.getByLabel("Status").selectOption("indexed");
  await expect(
    page.getByRole("table", { name: "Documents" }).getByText("salaries.csv"),
  ).toBeVisible();
  await page.getByLabel("Try a search").fill("Alice Smith salary");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(
    page.getByRole("table", { name: "Search results" }),
  ).toContainText("Alice Smith");
  await noAxeViolations(page);
});
