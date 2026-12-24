import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import { SEARCH_SHORTCUT, SearchOfferCard } from "./search-link";
import { type SearchOffer, chatReducer, emptyChat } from "./state";

vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  api: { POST: vi.fn() },
  call: (promise: Promise<unknown>) => promise,
}));

const HEXAGON = "https://docs.hexagonppm.com/search/all?query=2d+symbols";
const hexagon = { id: "s1", name: "Hexagon docs", description: "Product docs" };
const other = { id: "s2", name: "Travel", description: "Travel rules" };

function offer(fields: Partial<SearchOffer> = {}): SearchOffer {
  return {
    offer_id: "o1",
    prominent: true,
    query: "2d symbols",
    warning: null,
    sources: [hexagon],
    ...fields,
  };
}

function card(filters: unknown[] = []) {
  return {
    id: "s1",
    name: "Hexagon docs",
    description: "Product docs",
    filters,
    languages: [],
    language: "en-US",
    query: "2d symbols",
    warning: null,
    notice: "This text will be sent to Hexagon docs when the link opens.",
  };
}

const post = vi.mocked(api.POST);

function answer(path: string, cardBody = card()) {
  if (path.endsWith("/card")) return Promise.resolve(cardBody);
  if (path.endsWith("/link")) return Promise.resolve({ url: HEXAGON });
  if (path.endsWith("/dismiss")) return Promise.resolve({ offers_off: false });
  return Promise.resolve(undefined);
}

beforeEach(() => {
  post.mockReset();
  post.mockImplementation(((path: string) => answer(path)) as never);
});

function show(fields: Partial<SearchOffer> = {}) {
  const onClose = vi.fn();
  render(
    <SearchOfferCard
      offer={offer(fields)}
      conversationId="c1"
      onClose={onClose}
    />,
  );
  return onClose;
}

describe("SearchOfferCard", () => {
  it("is prominent after a not-found answer and compact after a confident one", () => {
    show();
    expect(
      screen.getByText(
        "I couldn’t find this in our company sources. Search a website?",
      ),
    ).toBeTruthy();
  });

  it("shows the small line after a confident answer", () => {
    show({ prominent: false });
    expect(screen.getByText("Also search a website?")).toBeTruthy();
  });

  it("goes straight to the only site, with the topic prefilled and editable", async () => {
    show();
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    const box = await screen.findByLabelText("Search text");
    expect((box as HTMLInputElement).value).toBe("2d symbols");
    fireEvent.change(box, { target: { value: "2d symbol library" } });
    expect((box as HTMLInputElement).value).toBe("2d symbol library");
    expect(
      screen.getByText(
        "This text will be sent to Hexagon docs when the link opens.",
      ),
    ).toBeTruthy();
  });

  it("lists several sites in the given order", () => {
    show({ sources: [hexagon, other] });
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    const names = screen
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(names[0]).toContain("Hexagon docs");
    expect(names[1]).toContain("Travel");
  });

  it("skips the filter step when the site has none and opens in a new tab", async () => {
    show();
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Get link" }));
    const link = await screen.findByRole("link", { name: "Open search" });
    expect(link.getAttribute("href")).toBe(HEXAGON);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText(HEXAGON)).toBeTruthy();
  });

  it("preselects keyword options, defaults to Any and can be reset", async () => {
    const filters = [
      {
        key: "PPMProduct",
        label: "Product",
        multi: false,
        options: [
          { label: "Intergraph Smart 3D", value: "Intergraph Smart 3D" },
        ],
        selected: ["Intergraph Smart 3D"],
      },
      {
        key: "Version_APM",
        label: "Version",
        multi: false,
        options: [{ label: "Q3 2026", value: "Q3 2026" }],
        selected: [],
      },
    ];
    post.mockImplementation(((path: string) =>
      answer(path, card(filters))) as never);
    show();
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Next" }));
    const product = screen.getByLabelText("Product") as HTMLSelectElement;
    expect(product.value).toBe("Intergraph Smart 3D");
    expect((screen.getByLabelText("Version") as HTMLSelectElement).value).toBe(
      "",
    );
    fireEvent.change(product, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Get link" }));
    await screen.findByRole("link", { name: "Open search" });
    const calls = post.mock.calls as unknown as [
      string,
      { body: { selections: object } },
    ][];
    const linkCall = calls.find(([path]) => String(path).endsWith("/link"));
    expect(linkCall?.[1].body.selections).toEqual({
      PPMProduct: [],
      Version_APM: [],
    });
  });

  it("Back returns one step and the cross closes", async () => {
    const onClose = show({ sources: [hexagon, other] });
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "No thanks" })).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Yes, search a website" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("No thanks dismisses the card on the server", async () => {
    const onClose = show();
    fireEvent.click(screen.getByRole("button", { name: "No thanks" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(String(post.mock.calls[0]?.[0])).toContain("/dismiss");
  });
});

describe("search_elsewhere in the chat state", () => {
  it("puts the card on the answer after it has finished", () => {
    let state = chatReducer(emptyChat, {
      type: "asked",
      question: { id: "q1", text: "give 2d symbols info", files: [] },
      pendingId: "p1",
    });
    state = chatReducer(state, {
      type: "event",
      event: {
        event: "done",
        data: { message_id: "a1", low_confidence: true },
      },
    });
    state = chatReducer(state, {
      type: "event",
      event: {
        event: "search_elsewhere",
        data: {
          offer_id: "o1",
          prominent: true,
          query: "2d symbols",
          sources: [hexagon],
        },
      },
    });
    const last = state.messages.at(-1);
    expect(last?.status).toBe("done");
    expect(last?.searchOffer?.offer_id).toBe("o1");
    expect(
      chatReducer(state, { type: "search-offer", offer: null }).messages.at(-1)
        ?.searchOffer,
    ).toBeNull();
  });

  it("recognises typed shortcuts only", () => {
    for (const text of ["yes", "Search online", "search on Hexagon docs"])
      expect(SEARCH_SHORTCUT.test(text)).toBe(true);
    for (const text of ["yes I want leave", "give 2d symbols info"])
      expect(SEARCH_SHORTCUT.test(text)).toBe(false);
  });
});
