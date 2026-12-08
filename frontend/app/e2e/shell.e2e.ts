/*
 * Task 2.4 Check: sign in -> portal home; signed-out users are sent to /login.
 * Runs against a real backend on a throwaway database (e2e/backend.py), started by
 * playwright.config.ts when LUMEN_TEST_DATABASE_URL is set.
 */
import AxeBuilder from "@axe-core/playwright";
import { type Page, expect, test } from "@playwright/test";

const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";
const USER = "e2e-user@example.com";

test.skip(
  !process.env.LUMEN_TEST_DATABASE_URL,
  "needs a test database: set LUMEN_TEST_DATABASE_URL (a Postgres superuser login)",
);

async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("check: signed-out users are sent to /login", async ({ page }) => {
  await page.goto("/portal");
  await expect(page).toHaveURL(/\/login\?redirect=%2Fportal/);
  await expect(
    page.getByRole("heading", { name: "Sign in to Lumen" }),
  ).toBeVisible();
});

test("check: sign in -> portal home", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, ADMIN);
  await expect(page).toHaveURL(/\/portal$/);
  await expect(
    page.getByRole("heading", { name: "Home", level: 1 }),
  ).toBeVisible();
  const nav = page.getByRole("navigation", { name: "Portal" });
  await expect(nav.getByRole("link", { name: "Home" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  // Only sections that exist are shown (DESIGN §17.3): Home, Sources, Documents, Review,
  // People & roles, Personal data sets, AI models, Widget, Handover (task 10.4), Audit and
  // Settings so far.
  await expect(nav.getByRole("link")).toHaveCount(11);
  await expect(page.getByRole("banner").getByText(ADMIN)).toBeVisible();
});

test("a wrong password says so, without saying which part", async ({
  page,
}) => {
  await page.goto("/login");
  await signIn(page, ADMIN, "not the password");
  await expect(page.getByRole("alert")).toHaveText("Wrong email or password.");
  await expect(page).toHaveURL(/\/login/);
});

test("after signing in, the page that was asked for opens", async ({
  page,
}) => {
  await page.goto("/portal/somewhere-else");
  await expect(page).toHaveURL(/\/login\?redirect=/);
  await signIn(page, ADMIN);
  await expect(page).toHaveURL(/\/portal\/somewhere-else$/);
  await expect(
    page.getByRole("heading", { name: "Page not found" }),
  ).toBeVisible();
});

test("signing out closes the portal again", async ({ page }) => {
  await page.goto("/login");
  await signIn(page, ADMIN);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/portal");
  await expect(page).toHaveURL(/\/login\?redirect=/);
});

test("a signed-in person who is not an admin is told the portal is for admins", async ({
  page,
}) => {
  await page.goto("/login");
  await signIn(page, USER);
  // Since task 6.1 everyone who isn't an admin lands on the chat.
  await expect(page).toHaveURL(/\/chat$/);
  await page.goto("/portal");
  await expect(
    page.getByRole("heading", { name: "The portal is for administrators" }),
  ).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Portal" })).toHaveCount(0);
});

for (const theme of ["light", "dark"] as const) {
  test(`sign-in page and portal home have no accessibility problems (${theme})`, async ({
    page,
  }) => {
    const useTheme = () =>
      page.evaluate(
        (dark) => document.documentElement.classList.toggle("dark", dark),
        theme === "dark",
      );
    await page.goto("/login");
    await useTheme();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await signIn(page, ADMIN);
    await expect(
      page.getByRole("heading", { name: "Home", level: 1 }),
    ).toBeVisible();
    await useTheme();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  });
}
