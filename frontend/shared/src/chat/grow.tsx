/*
 * The question box: a textarea that grows with its text up to `maxRows`, then scrolls.
 *
 * assistant-ui's default box (react-textarea-autosize) measures with a hidden copy added
 * to `document.body`. In the widget that copy is outside the shadow root, so the host
 * page's CSS (`textarea { padding: 20px !important }`) changes the measurement and the
 * box grows on such pages (found by the task 7.1 check). This one measures itself, with
 * its own styles, wherever it is.
 */
import {
  type ComponentProps,
  type Ref,
  useCallback,
  useLayoutEffect,
  useRef,
} from "react";

function px(value: string): number {
  return Number.parseFloat(value) || 0;
}

/** The height (px) that shows all of the box's text, at most `maxRows` lines. */
export function fitHeight(
  box: HTMLTextAreaElement,
  maxRows: number,
): { height: number; scrolls: boolean } {
  const style = getComputedStyle(box);
  const padding = px(style.paddingTop) + px(style.paddingBottom);
  const border = px(style.borderTopWidth) + px(style.borderBottomWidth);
  const line = px(style.lineHeight) || px(style.fontSize) * 1.5;
  const max = line * maxRows + padding + border;
  const content = box.scrollHeight + border; // scrollHeight includes the padding
  return { height: Math.min(content, max), scrolls: content > max };
}

export function GrowingTextarea({
  maxRows = 8,
  ref,
  ...props
}: ComponentProps<"textarea"> & { maxRows?: number }) {
  const own = useRef<HTMLTextAreaElement | null>(null);
  const setRef = useCallback(
    (node: HTMLTextAreaElement | null) => {
      own.current = node;
      setForwarded(ref, node);
    },
    [ref],
  );

  useLayoutEffect(() => {
    const box = own.current;
    if (!box) return;
    box.style.height = "auto"; // shrink first, so scrollHeight is the text's height
    const { height, scrolls } = fitHeight(box, maxRows);
    box.style.height = `${height}px`;
    box.style.overflowY = scrolls ? "auto" : "hidden";
  }, [props.value, maxRows]);

  return <textarea rows={1} {...props} ref={setRef} />;
}

function setForwarded<T>(ref: Ref<T> | undefined, node: T | null): void {
  if (typeof ref === "function") ref(node);
  else if (ref) ref.current = node;
}
