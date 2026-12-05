/*
 * Citation numbers in answers (DESIGN §17.2): the model writes `[1]`, `[2]`… The answer
 * is rendered as Markdown, so each known number becomes a link to `#cite-N`, which the
 * renderer shows as a citation chip. Code (inline and fenced) is never changed, and
 * numbers that match no source stay as written.
 */

const CODE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g;
// `[N]` not already followed by a link target `(…)`.
const CITATION = /\[(\d+)\](?!\()/g;
const LINK = /^#cite-(\d+)$/;

/** The answer text with `[N]` turned into `[N](#cite-N)` for each cited number. */
export function markCitations(text: string, numbers: Iterable<number>): string {
  const known = new Set(numbers);
  return text
    .split(CODE)
    .map((part, index) =>
      index % 2 === 1
        ? part // code
        : part.replace(CITATION, (match, n: string) =>
            known.has(Number(n)) ? `[${n}](#cite-${n})` : match,
          ),
    )
    .join("");
}

/** The citation number of a `#cite-N` link, or null for any other link. */
export function citationNumber(href: string | undefined): number | null {
  const match = href ? LINK.exec(href) : null;
  return match ? Number(match[1]) : null;
}
