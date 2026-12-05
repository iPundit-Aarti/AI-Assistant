import AxeBuilder from "@axe-core/playwright";
import {
  type APIRequestContext,
  type Page,
  expect,
  request as playwrightRequest,
  test,
} from "@playwright/test";

/*
 * Task 6.1 Check: sign in → ask → a cited answer streams → hover a citation → open the
 * source panel → thumbs down with a reason. Against the real backend (e2e/backend.py)
 * with the offline "fake" AI model, which answers slowly enough to watch it stream.
 * The admin API sets up the model and one indexed document; the source is deleted
 * again afterwards so the other browser tests start from an empty portal.
 */
const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";
const USER = "e2e-user@example.com";
const BASE = "http://127.0.0.1:5199";
const PASSAGE = "Employees get 20 days of annual leave each year.";
const UNDERSTANDING = {
  search_query: "annual leave days",
  needs_search: true,
  wants_person_data: false,
  wants_human: false,
  title: "Annual leave",
};

test.skip(
  !process.env.LUMEN_TEST_DATABASE_URL,
  "needs a test database: set LUMEN_TEST_DATABASE_URL (a Postgres superuser login)",
);
test.describe.configure({ mode: "serial" });

let admin: APIRequestContext;
let csrf = "";
let sourceId = "";

async function apiCall<T>(
  method: "get" | "post" | "delete",
  path: string,
  options: Parameters<APIRequestContext["post"]>[1] = {},
): Promise<T> {
  const response = await admin[method](path, {
    ...options,
    headers: { "X-CSRF-Token": csrf, ...(options.headers ?? {}) },
  });
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBe(
    true,
  );
  return (response.status() === 204 ? null : await response.json()) as T;
}

test.beforeAll(async () => {
  test.setTimeout(300_000); // processing the first upload loads the screening models
  admin = await playwrightRequest.newContext({ baseURL: BASE });
  const login = await admin.post("/api/auth/login", {
    data: { email: ADMIN, password: PASSWORD },
  });
  expect(login.ok()).toBe(true);
  csrf = ((await login.json()) as { csrf_token: string }).csrf_token;

  // The offline model: an understanding step that searches, then a slow cited reply.
  await apiCall("post", "/api/admin/models/providers", {
    data: {
      kind: "fake",
      name: "Chat e2e",
      config: {
        reply: "Employees get 20 days of annual leave [1].",
        json: JSON.stringify(UNDERSTANDING),
        delay_seconds: 0.25,
      },
    },
  });
  const profile = await apiCall<{ id: string }>(
    "post",
    "/api/admin/models/profiles",
    {
      data: {
        name: "Chat e2e",
        chat_model: "Chat e2e:fake/chat",
        helper_model: "Chat e2e:fake/helper",
      },
    },
  );
  await apiCall("post", `/api/admin/models/profiles/${profile.id}/default`);

  // One document everyone may read.
  const source = await apiCall<{ id: string }>("post", "/api/admin/sources", {
    data: { type: "upload", name: "Chat e2e handbook", config: {} },
  });
  sourceId = source.id;
  await apiCall("post", `/api/admin/sources/${sourceId}/upload`, {
    multipart: {
      files: {
        name: "leave-policy.txt",
        mimeType: "text/plain",
        buffer: Buffer.from(PASSAGE),
      },
    },
  });
  await expect
    .poll(
      async () => {
        const list = await apiCall<{ items: { status: string }[] }>(
          "get",
          `/api/admin/documents?source_id=${sourceId}`,
        );
        return list.items.map((d) => d.status).join(",");
      },
      { timeout: 240_000, intervals: [1000] },
    )
    .toBe("indexed");
});

test.afterAll(async () => {
  if (sourceId) {
    const preview = await apiCall<{ documents: number }>(
      "get",
      `/api/admin/sources/${sourceId}/delete-preview`,
    );
    await apiCall(
      "delete",
      `/api/admin/sources/${sourceId}?documents=${preview.documents}`,
    );
  }
  await admin.dispose();
});

async function signIn(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("check: sign in, ask, a cited answer streams, preview and open the source, thumbs down with a reason", async ({
  page,
}) => {
  // 1. Sign in: an employee lands on the chat.
  await signIn(page, USER);
  await expect(page).toHaveURL(/\/chat$/);
  await expect(
    page.getByRole("list", { name: "Suggested questions" }),
  ).toBeVisible();

  // 2. Ask.
  const input = page.getByRole("textbox", { name: "Your question" });
  await input.fill("How many days of annual leave do I get?");
  await input.press("Enter");

  // 3. The answer streams: Stop is offered while words arrive, then the cited answer.
  const stop = page.getByRole("button", { name: "Stop the answer" });
  await expect(stop).toBeVisible();
  await expect(page.getByText("Employees get 20 days")).toBeVisible();
  await expect(stop).toHaveCount(0, { timeout: 30_000 });
  const chip = page.getByRole("button", { name: /^Source 1: / });
  await expect(chip).toBeVisible();
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/); // the new conversation's address
  await expect(
    page
      .getByRole("navigation", { name: "Conversations" })
      .getByRole("link", { name: /Annual leave/ }),
  ).toBeVisible();

  // 4. Hovering the citation previews the passage.
  await chip.hover();
  const card = page.getByRole("dialog", { name: "Source 1" });
  await expect(card).toBeVisible();
  await expect(card.getByText(PASSAGE)).toBeVisible();
  await expect(card.getByText("leave-policy.txt")).toBeVisible();

  // 5. Clicking it opens the source panel with the whole passage; the input stays usable.
  await chip.click();
  const panel = page.getByRole("complementary", { name: "Source" });
  await expect(
    panel.getByRole("heading", { name: "leave-policy.txt" }),
  ).toBeVisible();
  await expect(panel.getByText(PASSAGE)).toBeVisible();
  await expect(input).toBeVisible();
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await panel.getByRole("button", { name: "Close the source" }).click();
  await expect(panel).toHaveCount(0);

  // 6. Thumbs down with a reason.
  await page.getByRole("button", { name: "Bad answer" }).click();
  const dialog = page.getByRole("dialog", {
    name: "What was wrong with this answer?",
  });
  await dialog.getByLabel("The sources don't support it").check();
  await dialog.getByLabel("Anything else? (optional)").fill("Part-time staff?");
  await dialog.getByRole("button", { name: "Send feedback" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Bad answer" }),
  ).toHaveAttribute("aria-pressed", "true");

  // The feedback was saved: it is still there after reloading the conversation.
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Bad answer" }),
  ).toHaveAttribute("aria-pressed", "true");
});

test("the chat has no accessibility problems in dark mode", async ({
  page,
}) => {
  await signIn(page, USER);
  await expect(page).toHaveURL(/\/chat$/);
  await page.evaluate(() => document.documentElement.classList.add("dark"));
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
});

test("an admin can open the chat from the portal and go back", async ({
  page,
}) => {
  await signIn(page, ADMIN);
  await expect(page).toHaveURL(/\/portal$/);
  await page.getByRole("link", { name: "Open the chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page.getByRole("link", { name: "Portal" }).click();
  await expect(
    page.getByRole("heading", { name: "Home", level: 1 }),
  ).toBeVisible();
});

test("works at 360 px wide: the list folds away and the input stays visible", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await signIn(page, USER);
  await expect(page).toHaveURL(/\/chat$/);
  await expect(
    page.getByRole("navigation", { name: "Conversations" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Show conversations" }).click();
  await expect(
    page.getByRole("navigation", { name: "Conversations" }),
  ).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "Your question" }),
  ).toBeVisible();
});
