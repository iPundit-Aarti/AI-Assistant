import { type Page, expect, test } from "@playwright/test";

/*
 * Task 7.1 Check: on the example host page with aggressive global CSS the widget looks
 * the same as on a plain page and doesn't change the page; tooltips and hover cards in
 * the widget are styled; the host page API and events work; modes bubble, inline and
 * panel. Lumen's API is answered here (page.route), so no backend is needed.
 */

const ASSISTANT = {
  assistant_name: "Lumen",
  company_name: "Acme",
  greeting: "Hi, I'm Lumen.",
  suggested_questions: [],
};
const CONVERSATION = {
  id: "c1",
  title: null,
  channel: "widget",
  state: "active",
  remember: true,
  started_at: "2026-12-05T10:00:00Z",
  last_message_at: "2026-12-05T10:00:00Z",
};
const CITATION = {
  n: 1,
  chunk_id: "k1",
  document_id: "d1",
  title: "Leave policy",
  url: null,
  origin: "knowledge",
  snippet: "Employees get 20 days of annual leave each year.",
};
const ANSWER = "You get 20 days of annual leave [1].";
const STREAM = [
  ["start", { message_id: "a1", model: "fake" }],
  ["token", { text: ANSWER }],
  ["citations", [CITATION]],
  [
    "done",
    {
      message_id: "a1",
      text: ANSWER,
      confidence: 0.9,
      low_confidence: false,
      stopped: false,
    },
  ],
]
  .map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
  .join("");

/** Answer Lumen's API; returns the message requests the widget sent. */
async function mockLumen(
  page: Page,
  { signedIn = true } = {},
): Promise<unknown[]> {
  const sent: unknown[] = [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/me") {
      return signedIn
        ? route.fulfill({
            json: {
              user: {
                id: "u1",
                email: "ann@example.com",
                display_name: "Ann",
                is_admin: false,
              },
              csrf_token: "csrf",
            },
          })
        : route.fulfill({
            status: 401,
            json: { code: "unauthorized", message: "Sign in.", details: {} },
          });
    }
    if (path === "/api/assistant") return route.fulfill({ json: ASSISTANT });
    if (path === "/api/conversations" && request.method() === "POST")
      return route.fulfill({ status: 201, json: CONVERSATION });
    if (path.endsWith("/messages")) {
      sent.push(request.postDataJSON());
      return route.fulfill({
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
        body: STREAM,
      });
    }
    if (path.startsWith("/api/citations/"))
      return route.fulfill({
        json: {
          chunk_id: "k1",
          document_id: "d1",
          title: "Leave policy",
          heading: "Annual leave",
          page: null,
          text: CITATION.snippet,
          url: null,
          updated_at: null,
          source_type: "upload",
          source_name: "Handbook",
          origin: "knowledge",
        },
      });
    return route.fulfill({
      status: 404,
      json: { code: "not_found", message: "Not found.", details: {} },
    });
  });
  return sent;
}

async function openAndAsk(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Open the chat with Lumen" }).click();
  const question = page.getByRole("textbox", { name: "Your question" });
  await question.fill("How many days of leave do I get?");
  await question.press("Enter");
  await expect(page.getByText("You get 20 days of annual leave")).toBeVisible();
}

/** Computed styles and sizes of every element in the widget's shadow root. */
async function widgetLooks(page: Page): Promise<string[]> {
  await page.mouse.move(1, 1);
  await page.waitForTimeout(400); // hover colours and fade-ins finish
  return page.evaluate(() => {
    const root = document.querySelector("lumen-chat")?.shadowRoot;
    if (!root) throw new Error("the widget has no shadow root");
    const props = [
      "font-family",
      "font-size",
      "font-weight",
      "line-height",
      "letter-spacing",
      "word-spacing",
      "text-transform",
      "text-align",
      "color",
      "background-color",
      "border-top-width",
      "border-top-style",
      "border-top-color",
      "border-top-left-radius",
      "padding-top",
      "padding-left",
      "margin-top",
      "box-sizing",
      "display",
      "position",
      "cursor",
      "box-shadow",
    ];
    return [...root.querySelectorAll("*")]
      .filter((element) => element.tagName !== "STYLE")
      .map((element) => {
        const style = getComputedStyle(element);
        const box = element.getBoundingClientRect();
        return [
          element.tagName,
          Math.round(box.x),
          Math.round(box.y),
          Math.round(box.width),
          Math.round(box.height),
          ...props.map((name) => style.getPropertyValue(name)),
        ].join("|");
      });
  });
}

/** Computed styles and boxes of the host page's own elements. */
async function pageLooks(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    [
      ...document.body.querySelectorAll(
        "header, h1, h2, p, section, label, input, button",
      ),
    ]
      .map((element) => {
        const style = getComputedStyle(element);
        const box = element.getBoundingClientRect();
        return [
          element.tagName,
          Math.round(box.x),
          Math.round(box.y),
          Math.round(box.width),
          Math.round(box.height),
          style.fontFamily,
          style.fontSize,
          style.color,
          style.backgroundColor,
          style.lineHeight,
          style.overflow,
        ].join("|");
      })
      .concat([
        getComputedStyle(document.documentElement).fontSize,
        getComputedStyle(document.body).backgroundColor,
        getComputedStyle(document.body).overflow,
      ]),
  );
}

test("the widget looks the same on a page with aggressive CSS", async ({
  page,
}) => {
  await mockLumen(page);
  await page.goto("/?plain");
  await openAndAsk(page);
  const plain = await widgetLooks(page);

  await page.evaluate(() => localStorage.clear());
  await page.goto("/");
  await openAndAsk(page);
  const aggressive = await widgetLooks(page);

  expect(plain.length).toBeGreaterThan(20);
  expect(aggressive).toEqual(plain);
});

test("the widget doesn't change the host page", async ({ page }) => {
  await mockLumen(page);
  await page.goto("/?nowidget");
  const without = await pageLooks(page);

  await page.goto("/");
  await openAndAsk(page);
  await page.mouse.move(1, 1);
  const withWidget = await pageLooks(page);

  expect(withWidget).toEqual(without);
});

test("tooltips and hover cards in the widget are styled", async ({ page }) => {
  await mockLumen(page);
  await page.goto("/");
  await openAndAsk(page);

  await page.getByRole("button", { name: "New chat" }).hover();
  // Radix repeats the words in a hidden role="tooltip" child of the visible bubble.
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toHaveText("New chat");
  const tooltipLooks = await tooltip.evaluate((hidden) => {
    const element = hidden.parentElement ?? hidden;
    const style = getComputedStyle(element);
    return {
      inShadowRoot: element.getRootNode() instanceof ShadowRoot,
      background: style.backgroundColor,
      radius: style.borderTopLeftRadius,
      fontSize: style.fontSize,
    };
  });
  expect(tooltipLooks).toEqual({
    inShadowRoot: true,
    background: "rgb(27, 31, 35)", // --text, the tooltip's background
    radius: "6px",
    fontSize: "13px",
  });

  await page.getByRole("button", { name: "Source 1: Leave policy" }).hover();
  const card = page.getByRole("dialog", { name: "Source 1" });
  await expect(card).toBeVisible();
  await expect(card.getByText("Employees get 20 days")).toBeVisible();
  const cardLooks = await card.evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      inShadowRoot: element.getRootNode() instanceof ShadowRoot,
      background: style.backgroundColor,
      shadow: style.boxShadow !== "none",
    };
  });
  expect(cardLooks).toEqual({
    inShadowRoot: true,
    background: "rgb(255, 255, 255)", // --surface-raised
    shadow: true,
  });
});

test("the host page opens, closes and asks through the element", async ({
  page,
}) => {
  const sent = await mockLumen(page);
  await page.goto("/");
  await expect(
    page.getByRole("button", { name: "Open the chat with Lumen" }),
  ).toBeVisible();

  await page
    .getByRole("button", { name: "Ask Lumen about this request" })
    .click();
  await expect(page.getByText("You get 20 days of annual leave")).toBeVisible();
  expect(sent).toEqual([
    {
      text: "What is the approval process for this leave request?",
      file_ids: [],
      context: { page: "Leave request", record_id: "LR-1042" },
    },
  ]);

  // The page's own Open/Close buttons may be under the chat window: call the API directly.
  await page.evaluate(() => document.querySelector("lumen-chat")?.close());
  await expect(page.getByRole("dialog", { name: "Lumen" })).toBeHidden();
  await page.evaluate(() => document.querySelector("lumen-chat")?.open());
  await expect(page.getByRole("dialog", { name: "Lumen" })).toBeVisible();
  // The conversation is kept while the window was closed.
  await expect(page.getByText("You get 20 days of annual leave")).toBeVisible();

  await expect(page.locator("#events li")).toHaveText([
    "lumen-open",
    "lumen-close",
    "lumen-open",
  ]);
});

test("inline mode shows the chat in the page, without a bubble", async ({
  page,
}) => {
  await mockLumen(page);
  await page.goto("/?mode=inline");
  await expect(
    page.getByRole("textbox", { name: "Your question" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Open the chat with Lumen" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Close the chat" }),
  ).toHaveCount(0);
});

test("panel mode docks the chat to the side, full height", async ({ page }) => {
  await mockLumen(page);
  await page.goto("/?mode=panel");
  await page.getByRole("button", { name: "Open the chat with Lumen" }).click();
  const panel = page.getByRole("dialog", { name: "Lumen" });
  await expect(panel).toBeVisible();
  const box = await panel.boundingBox();
  const viewport = page.viewportSize();
  expect(box?.height).toBe(viewport?.height);
  expect(Math.round((box?.x ?? 0) + (box?.width ?? 0))).toBe(viewport?.width);
  await page.getByRole("button", { name: "Close the chat" }).click();
  await expect(panel).toBeHidden();
});

test("signed out, the widget says how to sign in", async ({ page }) => {
  await mockLumen(page, { signedIn: false });
  await page.goto("/");
  await page
    .getByRole("button", { name: "Open the chat with Assistant" })
    .click();
  await expect(
    page.getByText("Sign in to Lumen to ask questions."),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Sign in" })).toHaveAttribute(
    "href",
    "/login",
  );
});
