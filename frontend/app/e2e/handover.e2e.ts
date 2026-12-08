import { existsSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import {
  type APIRequestContext,
  type Browser,
  type Page,
  expect,
  request as playwrightRequest,
  test,
} from "@playwright/test";

/*
 * Task 10.3 Check, with two browsers against the real backend (e2e/backend.py):
 * the person asks for a person in the widget → the agent picks it in the agent console
 * and replies → the person sees the agent's name and reply → the agent returns it → the
 * assistant answers the next question.
 *
 * The widget runs on the example host page (frontend/widget, port 5197), which passes
 * /api, including the live-updates WebSocket, to the same backend; without a widget-id it
 * uses the person's Lumen sign-in. The agent uses the web app (port 5199). The offline
 * "fake" AI model answers.
 */
const PASSWORD = "e2e password 1234";
const ADMIN = "e2e-admin@example.com";
const USER = "e2e-user@example.com";
const AGENT = "e2e-agent@example.com";
const AGENT_NAME = "Alex Agent";
const APP = "http://127.0.0.1:5199";
const HOST_PAGE = "http://127.0.0.1:5197";
const MODEL_ANSWER = "Opening hours are 9 to 5 on weekdays.";
const REPLY = "Hi, I'm Alex from support. I can help with that.";
const UNDERSTANDING = {
  search_query: "opening hours",
  needs_search: false,
  wants_person_data: false,
  wants_human: false,
  title: "Opening hours",
};

test.skip(
  !process.env.LUMEN_TEST_DATABASE_URL,
  "needs a test database: set LUMEN_TEST_DATABASE_URL (a Postgres superuser login)",
);
test.skip(
  !existsSync("../widget/dist/lumen.js"),
  "needs the built widget: run pnpm -r build first",
);
test.describe.configure({ mode: "serial" });

let admin: APIRequestContext;
let csrf = "";

async function adminCall<T>(
  method: "get" | "post",
  path: string,
  data?: unknown,
): Promise<T> {
  const response = await admin[method](path, {
    data,
    headers: { "X-CSRF-Token": csrf },
  });
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBe(
    true,
  );
  return (await response.json()) as T;
}

test.beforeAll(async () => {
  admin = await playwrightRequest.newContext({ baseURL: APP });
  const login = await admin.post("/api/auth/login", {
    data: { email: ADMIN, password: PASSWORD },
  });
  expect(login.ok()).toBe(true);
  csrf = ((await login.json()) as { csrf_token: string }).csrf_token;

  // The offline model, as the default profile (no documents needed).
  await adminCall("post", "/api/admin/models/providers", {
    kind: "fake",
    name: "Handover e2e",
    config: { reply: MODEL_ANSWER, json: JSON.stringify(UNDERSTANDING) },
  });
  const profile = await adminCall<{ id: string }>(
    "post",
    "/api/admin/models/profiles",
    {
      name: "Handover e2e",
      chat_model: "Handover e2e:fake/chat",
      helper_model: "Handover e2e:fake/helper",
    },
  );
  await adminCall("post", `/api/admin/models/profiles/${profile.id}/default`);
});

test.afterAll(async () => {
  await admin.dispose();
});

/** The person's browser: signed in to Lumen, on the host page with the widget open. */
async function personWithWidget(browser: Browser): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  const login = await page.request.post(`${HOST_PAGE}/api/auth/login`, {
    data: { email: USER, password: PASSWORD },
  });
  expect(login.ok()).toBe(true);
  await page.goto(`${HOST_PAGE}/?plain`);
  await page.getByRole("button", { name: /^Open the chat with / }).click();
  return page;
}

/** The agent's browser: signed in to the web app, on the agent console. */
async function agentConsole(browser: Browser): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(`${APP}/login`);
  await page.getByLabel("Email").fill(AGENT);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(
    page.getByRole("heading", { name: "Agent console", level: 1 }),
  ).toBeVisible();
  return page;
}

async function ask(page: Page, question: string) {
  const input = page.getByRole("textbox", { name: "Your question" });
  await input.fill(question);
  await input.press("Enter");
}

test("check: ask for a person in the widget, the agent picks and replies, returns it, the assistant answers again", async ({
  browser,
}) => {
  test.setTimeout(120_000);
  const person = await personWithWidget(browser);
  const agent = await agentConsole(browser);

  // The person asks something, then asks for a person.
  await ask(person, "When are you open?");
  await expect(person.getByText(MODEL_ANSWER)).toBeVisible({
    timeout: 30_000,
  });
  await person.getByRole("button", { name: "Talk to a person" }).click();
  await expect(
    person.getByText("A person will join this conversation soon."),
  ).toBeVisible();

  // The agent sees it in the queue (live), picks it and replies.
  await agent.getByRole("switch").click();
  await expect(agent.getByText("Available", { exact: true })).toBeVisible();
  const waiting = agent.getByRole("list", { name: "Waiting conversations" });
  await waiting.getByRole("button", { name: new RegExp(USER) }).click();
  const transcript = agent.getByRole("list", { name: "Transcript" });
  await expect(transcript.getByText("When are you open?")).toBeVisible();
  await expect(transcript.getByText(MODEL_ANSWER)).toBeVisible();
  await agent.getByRole("button", { name: "Pick this conversation" }).click();
  await expect(agent.getByText("With you")).toBeVisible();
  expect((await new AxeBuilder({ page: agent }).analyze()).violations).toEqual(
    [],
  );
  await agent.getByLabel("Your reply").fill(REPLY);
  await agent.getByRole("button", { name: "Reply", exact: true }).click();
  await expect(transcript.getByText(REPLY)).toBeVisible();

  // The person sees the agent's name and reply, live.
  const reply = person.getByTestId("agent-message");
  await expect(reply).toContainText(AGENT_NAME);
  await expect(reply).toContainText(REPLY);
  await expect(
    person.getByText(`You’re talking to ${AGENT_NAME}.`),
  ).toBeVisible();

  // The agent returns it to the assistant.
  await agent.getByRole("button", { name: "Return to assistant" }).click();
  await expect(
    agent.getByText("The assistant answers this person again."),
  ).toBeVisible();
  await expect(
    person.getByRole("button", { name: "Talk to a person" }),
  ).toBeVisible();

  // The assistant answers the next question.
  await ask(person, "And on Saturdays?");
  await expect(person.getByText(MODEL_ANSWER)).toHaveCount(2, {
    timeout: 30_000,
  });

  await person.context().close();
  await agent.context().close();
});

test("someone who isn't an agent is told the console isn't for them", async ({
  page,
}) => {
  await page.goto(`${APP}/login`);
  await page.getByLabel("Email").fill(USER);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page.goto(`${APP}/agent`);
  await expect(
    page.getByText("The agent console is for support agents"),
  ).toBeVisible();
});
