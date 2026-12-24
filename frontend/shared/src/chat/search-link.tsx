/*
 * "Search a website too?" (pilot 2026-12-24): the follow-up card under an answer.
 * Steps: ask -> pick a site (skipped with one) -> topic -> filters (skipped without) ->
 * open/copy. Lumen never opens the site: the server builds the link from the site's
 * template and the person's browser opens it. A cross closes every step, Back goes one
 * step back, "No thanks" dismisses (the second time ends offers in the conversation).
 */
import { ArrowLeft, ExternalLink, Globe, X } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { ApiError, type Schema, api, call } from "../api";
import { Button, Input, Label } from "../ui";
import type { SearchOffer } from "./state";

export type SearchCard = Schema<"CardOut">;
type Step = "ask" | "pick" | "topic" | "filters" | "link";

/** Typed shortcuts that may open the card ("yes" only while one is open). */
export const SEARCH_SHORTCUT =
  /^\s*(yes|y|yes please|sure|search online|search a website|search website|search (on|in) .{1,200}?)[\s.!?]*$/i;

export function searchShortcut(
  conversationId: string,
  text: string,
  offerId: string | null,
): Promise<Schema<"ShortcutOut">> {
  return call(
    api.POST("/api/search-links/shortcut", {
      body: { conversation_id: conversationId, text, offer_id: offerId },
    }),
  );
}

function getCard(
  offerId: string,
  ref: Schema<"OfferRef">,
): Promise<SearchCard> {
  return call(
    api.POST("/api/search-links/offers/{offer_id}/card", {
      params: { path: { offer_id: offerId } },
      body: ref,
    }),
  );
}

function getLink(
  offerId: string,
  body: Schema<"LinkIn">,
): Promise<Schema<"LinkOut">> {
  return call(
    api.POST("/api/search-links/offers/{offer_id}/link", {
      params: { path: { offer_id: offerId } },
      body,
    }),
  );
}

function opened(offerId: string, ref: Schema<"OfferRef">): Promise<unknown> {
  return call(
    api.POST("/api/search-links/offers/{offer_id}/opened", {
      params: { path: { offer_id: offerId } },
      body: ref,
    }),
  );
}

function dismissOffer(
  offerId: string,
  conversationId: string,
): Promise<Schema<"DismissOut">> {
  return call(
    api.POST("/api/search-links/offers/{offer_id}/dismiss", {
      params: { path: { offer_id: offerId } },
      body: { conversation_id: conversationId },
    }),
  );
}

function message(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Something went wrong. Please try again.";
}

function firstStep(offer: SearchOffer): Step {
  if (!offer.open) return "ask";
  return offer.sourceId || offer.sources.length === 1 ? "topic" : "pick";
}

export interface SearchOfferCardProps {
  offer: SearchOffer;
  conversationId: string;
  /** The card closed (cross, "No thanks" or done). */
  onClose: () => void;
}

export function SearchOfferCard({
  offer,
  conversationId,
  onClose,
}: SearchOfferCardProps) {
  const [step, setStep] = useState<Step>(firstStep(offer));
  const [history, setHistory] = useState<Step[]>([]);
  const [sourceId, setSourceId] = useState<string | null>(
    offer.sourceId ??
      (offer.sources.length === 1 ? (offer.sources[0]?.id ?? null) : null),
  );
  const [card, setCard] = useState<SearchCard | null>(null);
  const [topic, setTopic] = useState(offer.query);
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const topicId = useId();
  const ref = { conversation_id: conversationId, source_id: sourceId ?? "" };

  function go(next: Step) {
    setHistory((h) => [...h, step]);
    setError(null);
    setStep(next);
  }

  function back() {
    const previous = history.at(-1);
    if (!previous) return;
    setHistory((h) => h.slice(0, -1));
    setError(null);
    setStep(previous);
  }

  async function run<T>(work: () => Promise<T>): Promise<T | null> {
    setBusy(true);
    setError(null);
    try {
      return await work();
    } catch (failure) {
      setError(message(failure));
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function chooseSite(id: string | null, push = true) {
    if (!id) return;
    setSourceId(id);
    const loaded = await run(() =>
      getCard(offer.offer_id, {
        conversation_id: conversationId,
        source_id: id,
      }),
    );
    if (!loaded) return;
    setCard(loaded);
    setTopic(loaded.query || offer.query);
    setPicked(
      Object.fromEntries(loaded.filters.map((f) => [f.key, f.selected])),
    );
    setStatus(`${loaded.name}: check the search text.`);
    if (push) go("topic");
    else setStep("topic");
  }

  async function buildLink() {
    const built = await run(() =>
      getLink(offer.offer_id, { ...ref, query: topic, selections: picked }),
    );
    if (!built) return;
    setUrl(built.url);
    setStatus("The link is ready.");
    go("link");
  }

  async function noThanks() {
    await run(() => dismissOffer(offer.offer_id, conversationId));
    onClose();
  }

  // A typed "yes" with one site, or "search on <site>", opens at its topic step.
  const opensAtTopic = firstStep(offer) === "topic";
  const startId = sourceId;
  useEffect(() => {
    if (!opensAtTopic || !startId) return;
    // Load after the first render, not inside the effect itself.
    const timer = setTimeout(() => void chooseSite(startId, false), 0);
    return () => clearTimeout(timer);
    // Only when the card first opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const site = card?.name ?? offer.sources.find((s) => s.id === sourceId)?.name;
  const hasFilters = (card?.filters.length ?? 0) > 0;

  return (
    <section
      aria-label="Search a website"
      className={
        offer.prominent || step !== "ask"
          ? "flex flex-col gap-3 rounded-card border border-border bg-surface-raised p-3"
          : "flex flex-wrap items-center gap-2 text-small text-muted"
      }
    >
      <p className="sr-only" aria-live="polite">
        {status}
      </p>
      <div className="flex items-start gap-2">
        {(offer.prominent || step !== "ask") && (
          <Globe
            className="mt-0.5 size-4 shrink-0 text-muted"
            aria-hidden="true"
          />
        )}
        <div className="flex-1">
          {step === "ask" && (
            <p className={offer.prominent ? "font-medium" : undefined}>
              {offer.prominent
                ? "I couldn’t find this in our company sources. Search a website?"
                : "Also search a website?"}
            </p>
          )}
          {step === "pick" && <p className="font-medium">Which website?</p>}
          {step === "topic" && site && (
            <p className="font-medium">Search {site} for</p>
          )}
          {step === "filters" && (
            <p className="font-medium">Narrow the search</p>
          )}
          {step === "link" && <p className="font-medium">Your search link</p>}
        </div>
        <Button
          size="icon"
          variant="ghost"
          aria-label="Close"
          className="size-8"
          onClick={step === "ask" ? () => void noThanks() : onClose}
        >
          <X aria-hidden="true" />
        </Button>
      </div>

      {step === "ask" && (
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant={offer.prominent ? "primary" : "secondary"}
            disabled={busy}
            onClick={() =>
              offer.sources.length === 1
                ? void chooseSite(offer.sources[0]?.id ?? null)
                : go("pick")
            }
          >
            Yes, search a website
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => void noThanks()}
          >
            No thanks
          </Button>
        </div>
      )}

      {step === "pick" && (
        <ul className="flex flex-col gap-2">
          {offer.sources.map((source) => (
            <li key={source.id}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void chooseSite(source.id)}
                className="w-full rounded-card border border-border p-2 text-left hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-accent"
              >
                <span className="block font-medium">{source.name}</span>
                <span className="block truncate text-small text-muted">
                  {source.description}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {step === "topic" && card && (
        <div className="flex flex-col gap-2">
          <Label htmlFor={topicId}>Search text</Label>
          <Input
            id={topicId}
            value={topic}
            maxLength={500}
            onChange={(event) => setTopic(event.target.value)}
          />
          {card.warning && (
            <p className="text-small text-warning-text" role="alert">
              {card.warning}
            </p>
          )}
          <p className="text-small text-muted">{card.notice}</p>
          <Button
            size="sm"
            className="self-start"
            disabled={busy}
            onClick={() => (hasFilters ? go("filters") : void buildLink())}
          >
            {hasFilters ? "Next" : "Get link"}
          </Button>
        </div>
      )}

      {step === "filters" && card && (
        <div className="flex flex-col gap-3">
          {card.filters.map((filter) => (
            <FilterField
              key={filter.key}
              filter={filter}
              value={picked[filter.key] ?? []}
              onChange={(values) =>
                setPicked((p) => ({ ...p, [filter.key]: values }))
              }
            />
          ))}
          <Button
            size="sm"
            className="self-start"
            disabled={busy}
            onClick={() => void buildLink()}
          >
            Get link
          </Button>
        </div>
      )}

      {step === "link" && url && (
        <div className="flex flex-col gap-2">
          <p className="break-all text-small text-muted">{url}</p>
          <div className="flex flex-wrap gap-2">
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              onClick={() =>
                void opened(offer.offer_id, ref).catch(() => undefined)
              }
              className="inline-flex h-8 items-center gap-1.5 rounded-control bg-accent px-3 text-small text-accent-contrast focus-visible:outline-2 focus-visible:outline-accent"
            >
              <ExternalLink className="size-4" aria-hidden="true" />
              Open search
            </a>
            <Button
              size="sm"
              variant="secondary"
              onClick={() =>
                void navigator.clipboard
                  .writeText(url)
                  .then(() => setStatus("Link copied."))
                  .catch(() => setError("The link couldn’t be copied."))
              }
            >
              Copy link
            </Button>
          </div>
        </div>
      )}

      {error && (
        <p className="text-small text-danger-text" role="alert">
          {error}
        </p>
      )}
      {history.length > 0 && step !== "ask" && (
        <Button
          size="sm"
          variant="ghost"
          className="self-start"
          disabled={busy}
          onClick={back}
        >
          <ArrowLeft aria-hidden="true" />
          Back
        </Button>
      )}
    </section>
  );
}

function FilterField({
  filter,
  value,
  onChange,
}: {
  filter: SearchCard["filters"][number];
  value: string[];
  onChange: (values: string[]) => void;
}) {
  const id = useId();
  if (!filter.multi)
    return (
      <div className="flex flex-col gap-1">
        <Label htmlFor={id}>{filter.label}</Label>
        <select
          id={id}
          value={value[0] ?? ""}
          onChange={(event) =>
            onChange(event.target.value ? [event.target.value] : [])
          }
          className="h-9 rounded-control border border-border-control bg-surface-raised px-2 text-body"
        >
          <option value="">Any</option>
          {filter.options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
    );
  return (
    <fieldset className="flex flex-col gap-1">
      <legend className="text-small font-medium">{filter.label}</legend>
      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          id={`${id}-any`}
          checked={value.length === 0}
          onChange={() => onChange([])}
        />
        <Label htmlFor={`${id}-any`}>Any</Label>
      </div>
      {filter.options.map((option, index) => (
        <div key={option.value} className="flex items-center gap-2">
          <input
            type="checkbox"
            id={`${id}-${index}`}
            checked={value.includes(option.value)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...value, option.value]
                  : value.filter((v) => v !== option.value),
              )
            }
          />
          <Label htmlFor={`${id}-${index}`}>{option.label}</Label>
        </div>
      ))}
    </fieldset>
  );
}
