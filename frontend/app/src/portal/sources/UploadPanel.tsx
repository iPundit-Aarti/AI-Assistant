// Upload files and folders to an upload source, with progress per file (task 2.5).
// Each file is sent on its own request (XMLHttpRequest: fetch can't report upload
// progress), three at a time, with the CSRF token. Folder structure is kept in the
// names ("Finance/budget.md"); when one folder is chosen, its contents go to the top of
// the source, so a rule for /Finance/ matches its Finance folder.
import {
  type DroppedFile,
  FileDrop,
  Progress,
  StatusChip,
  apiUrl,
  getCsrfToken,
} from "@lumen/shared";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

const AT_ONCE = 3;

interface Item {
  path: string;
  progress: number; // 0-100
  state: "waiting" | "sending" | "uploaded" | "skipped" | "failed";
  message?: string;
}

/** Paths relative to the chosen folder when everything sits in one top folder. */
export function relativePaths(entries: DroppedFile[]): DroppedFile[] {
  const tops = new Set(entries.map((entry) => entry.path.split("/")[0]));
  const oneFolder =
    tops.size === 1 && entries.every((entry) => entry.path.includes("/"));
  if (!oneFolder) return entries;
  return entries.map((entry) => ({
    ...entry,
    path: entry.path.split("/").slice(1).join("/"),
  }));
}

function send(
  sourceId: string,
  entry: DroppedFile,
  onProgress: (percent: number) => void,
): Promise<Item> {
  return new Promise((resolve) => {
    const form = new FormData();
    form.append("files", entry.file, entry.path);
    const request = new XMLHttpRequest();
    request.open("POST", apiUrl(`/api/admin/sources/${sourceId}/upload`));
    request.setRequestHeader("X-CSRF-Token", getCsrfToken() ?? "");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable)
        onProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onerror = () =>
      resolve({
        path: entry.path,
        progress: 0,
        state: "failed",
        message: "Lumen can't be reached.",
      });
    request.onload = () => {
      let body: {
        queued?: string[];
        skipped?: { reason: string }[];
        message?: string;
      } = {};
      try {
        body = JSON.parse(request.responseText) as typeof body;
      } catch {
        // not JSON: handled below by the status
      }
      if (request.status !== 200) {
        resolve({
          path: entry.path,
          progress: 0,
          state: "failed",
          message: body.message ?? `Upload failed (${request.status}).`,
        });
      } else if (body.skipped?.length) {
        resolve({
          path: entry.path,
          progress: 100,
          state: "skipped",
          message: body.skipped[0]?.reason,
        });
      } else {
        resolve({ path: entry.path, progress: 100, state: "uploaded" });
      }
    };
    request.send(form);
  });
}

export function UploadPanel({ sourceId }: { sourceId: string }) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<Item[]>([]);
  const [busy, setBusy] = useState(false);

  async function upload(entries: DroppedFile[]) {
    const files = relativePaths(entries);
    if (files.length === 0) return;
    setBusy(true);
    setItems(
      files.map((entry) => ({
        path: entry.path,
        progress: 0,
        state: "waiting",
      })),
    );
    const update = (index: number, change: Partial<Item>) =>
      setItems((current) =>
        current.map((item, i) => (i === index ? { ...item, ...change } : item)),
      );
    let next = 0;
    async function worker() {
      while (next < files.length) {
        const index = next++;
        const entry = files[index];
        if (!entry) continue;
        update(index, { state: "sending" });
        const result = await send(sourceId, entry, (progress) =>
          update(index, { progress }),
        );
        update(index, result);
        void queryClient.invalidateQueries({
          queryKey: ["documents", { source: sourceId }],
        });
      }
    }
    await Promise.all(
      Array.from({ length: Math.min(AT_ONCE, files.length) }, worker),
    );
    setBusy(false);
    await queryClient.invalidateQueries({ queryKey: ["sources"] });
    await queryClient.invalidateQueries({ queryKey: ["folders", sourceId] });
  }

  const done = items.filter((item) => item.state === "uploaded").length;
  const finished = items.filter(
    (item) => !["waiting", "sending"].includes(item.state),
  ).length;

  return (
    <section aria-labelledby="upload-title" className="flex flex-col gap-3">
      <h2 id="upload-title" className="text-heading font-semibold">
        Upload
      </h2>
      <FileDrop
        onFiles={(files) =>
          void upload(files.map((file) => ({ file, path: file.name })))
        }
        onEntries={(entries) => void upload(entries)}
        disabled={busy}
        hint="PDF, Word, PowerPoint, Excel, text, Markdown, CSV, HTML, e-mail and images. Folders keep their structure."
      />
      {items.length > 0 && (
        <div className="flex flex-col gap-2">
          <p className="text-small text-muted" aria-live="polite">
            {busy
              ? `Uploading: ${finished} of ${items.length} files done`
              : `${done} of ${items.length} files uploaded`}
          </p>
          <ul className="flex max-h-72 flex-col gap-2 overflow-auto">
            {items.map((item) => (
              <li
                key={item.path}
                className="flex flex-col gap-1 rounded-control border border-border p-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-small">{item.path}</span>
                  <ItemStatus item={item} />
                </div>
                {item.state === "sending" && (
                  <Progress
                    value={item.progress}
                    label={`Uploading ${item.path}`}
                  />
                )}
                {item.message && (
                  <span className="text-small text-muted">{item.message}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function ItemStatus({ item }: { item: Item }) {
  switch (item.state) {
    case "waiting":
      return <StatusChip tone="neutral">Waiting</StatusChip>;
    case "sending":
      return <StatusChip tone="working">Uploading {item.progress}%</StatusChip>;
    case "uploaded":
      return <StatusChip tone="success">Uploaded</StatusChip>;
    case "skipped":
      return <StatusChip tone="warning">Skipped</StatusChip>;
    default:
      return <StatusChip tone="danger">Failed</StatusChip>;
  }
}
