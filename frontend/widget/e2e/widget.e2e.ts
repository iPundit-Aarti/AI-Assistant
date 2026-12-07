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

// The host app's token endpoint in the tests (a path matcher: a glob like "**/lumen-token"
// would also match the page itself, "/?token-url=/lumen-token").
const HOST_TOKEN_URL = (url: URL) => url.pathname === "/lumen-token";

/** The example page with the widget "example" (signs in through the widget, task 7.2);
 *  `options` are the page's other options, like "plain" or "mode=inline". */
function address(options = ""): string {
  const query = new URLSearchParams(options);
  query.set("widget-id", "example");
  return `/?${query}`;
}

// The widget's sign-in requests (`POST /api/widget/session` bodies), per test.
let signIns: unknown[] = [];
test.beforeEach(() => {
  signIns = [];
});

/** Answer Lumen's API; returns the message requests the widget sent. `assistant` gives
 *  the `GET /api/assistant` answer, read on every request (task 7.3). */
async function mockLumen(
  page: Page,
  {
    signedIn = true,
    assistant = (): unknown => ASSISTANT,
  }: { signedIn?: boolean; assistant?: () => unknown } = {},
): Promise<unknown[]> {
  const sent: unknown[] = [];
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/widget/session") {
      signIns.push(request.postDataJSON());
      return signedIn
        ? route.fulfill({
            status: 201,
            json: {
              token: "widget-session-1",
              expires_in: 1800,
              anonymous: true,
              display_name: null,
            },
          })
        : route.fulfill({
            status: 401,
            json: {
              code: "widget_sign_in_refused",
              message: "This widget needs the host app to sign you in.",
              details: { reason: "anonymous_off" },
            },
          });
    }
    // Every other call carries the widget session, never a cookie or CSRF token.
    if (request.headers()["authorization"] !== "Bearer widget-session-1")
      return route.fulfill({
        status: 401,
        json: { code: "unauthorized", message: "Sign in.", details: {} },
      });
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
    if (path === "/api/assistant") return route.fulfill({ json: assistant() });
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
      .filter(
        (element) =>
          element.tagName !== "STYLE" &&
          // The React mount point draws nothing (display: contents); its own inherited
          // font comes from the page, but `.lumen-root` resets everything inside it.
          getComputedStyle(element).display !== "contents",
      )
      .map((element) => {
        const style = getComputedStyle(element);
        const box = element.getBoundingClientRect();
        // An empty box (the zero-height root in the page's flow) sits wherever the page
        // put <lumen-chat>; only boxes that show something must be in the same place.
        const place =
          box.width > 0 && box.height > 0
            ? [box.x, box.y, box.width, box.height].map(Math.round)
            : ["empty"];
        return [
          element.tagName,
          ...place,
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
  await page.goto(address("plain"));
  await openAndAsk(page);
  const plain = await widgetLooks(page);

  await page.evaluate(() => localStorage.clear());
  await page.goto(address());
  await openAndAsk(page);
  const aggressive = await widgetLooks(page);

  expect(plain.length).toBeGreaterThan(20);
  expect(aggressive).toEqual(plain);
});

test("the widget doesn't change the host page", async ({ page }) => {
  await mockLumen(page);
  await page.goto(address("nowidget"));
  const without = await pageLooks(page);

  await page.goto(address());
  await openAndAsk(page);
  await page.mouse.move(1, 1);
  // The page's own event log grew ("lumen-open"); that is the page, not the widget.
  await page.evaluate(() =>
    document.getElementById("events")?.replaceChildren(),
  );
  const withWidget = await pageLooks(page);

  expect(withWidget).toEqual(without);
});

test("tooltips and hover cards in the widget are styled", async ({ page }) => {
  await mockLumen(page);
  await page.goto(address());
  await openAndAsk(page);

  await page.getByRole("button", { name: "New chat" }).hover();
  // role="tooltip" is on the visible bubble (Radix moves it to a hidden child only when
  // the tooltip has an aria-label); the bubble is the element with data-state.
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toHaveText("New chat");
  const tooltipLooks = await tooltip.evaluate((found) => {
    const element = found.closest("[data-state]") ?? found;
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
  await page.goto(address());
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
  await page.goto(address("mode=inline"));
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
  await page.goto(address("mode=panel"));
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

test("an anonymous visitor signs in with the widget's ID only", async ({
  page,
}) => {
  await mockLumen(page);
  await page.goto(address());
  await openAndAsk(page);
  expect(signIns).toEqual([{ widget_id: "example" }]);
});

test("the host app's token signs the person in (task 7.2)", async ({
  page,
}) => {
  await mockLumen(page);
  const hostCalls: string[] = [];
  await page.route(HOST_TOKEN_URL, (route) => {
    hostCalls.push(route.request().url());
    return route.fulfill({ json: { token: "host-signed-jwt" } });
  });
  await page.goto(address("token-url=/lumen-token"));
  await openAndAsk(page);
  expect(hostCalls).toHaveLength(1);
  expect(signIns).toEqual([{ widget_id: "example", token: "host-signed-jwt" }]);
});

test("signed out of the host app, the widget says so", async ({ page }) => {
  await mockLumen(page);
  await page.route(HOST_TOKEN_URL, (route) =>
    route.fulfill({ status: 401, json: {} }),
  );
  await page.goto(address("token-url=/lumen-token"));
  await page
    .getByRole("button", { name: "Open the chat with Assistant" })
    .click();
  await expect(
    page.getByText("Sign in to this site to ask questions."),
  ).toBeVisible();
  expect(signIns).toEqual([]);
});

test("when Lumen refuses, the widget shows why", async ({ page }) => {
  await mockLumen(page, { signedIn: false });
  await page.goto(address());
  await page
    .getByRole("button", { name: "Open the chat with Assistant" })
    .click();
  await expect(
    page.getByText("This widget needs the host app to sign you in."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

// --- Task 7.3: settings from the portal ------------------------------------------------

/** The open button's background colour, as the browser draws it. */
async function launcherColour(page: Page): Promise<string> {
  const button = page.getByRole("button", { name: /^Open the chat with/ });
  await expect(button).toBeVisible();
  return button.evaluate(
    (element) => getComputedStyle(element).backgroundColor,
  );
}

test("the accent colour set in the portal shows on the host page after a reload", async ({
  page,
}) => {
  let accent = "#b91c1c";
  await mockLumen(page, {
    assistant: () => ({
      ...ASSISTANT,
      look: { accent_color: accent, title: "Help desk" },
      handover_enabled: true,
    }),
  });
  await page.goto(address());
  await expect.poll(() => launcherColour(page)).toBe("rgb(185, 28, 28)");
  await expect(
    page.getByRole("button", { name: "Open the chat with Help desk" }),
  ).toBeVisible();

  // The admin picks another colour in the portal; the page is reloaded.
  accent = "#1d4ed8";
  await page.reload();
  await expect.poll(() => launcherColour(page)).toBe("rgb(29, 78, 216)");
});

test("without a portal colour the widget keeps Lumen's teal", async ({
  page,
}) => {
  await mockLumen(page, {
    assistant: () => ({
      ...ASSISTANT,
      look: { accent_color: null, title: null },
    }),
  });
  await page.goto(address());
  await expect.poll(() => launcherColour(page)).toBe("rgb(15, 118, 110)");
});
