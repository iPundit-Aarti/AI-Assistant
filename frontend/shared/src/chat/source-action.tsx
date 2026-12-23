import { useEffect, useState } from "react";
import { X } from "lucide-react";

import type { Schema } from "../api";
import { Button, Label, Textarea, toast } from "../ui";
import {
  cancelSourceAction,
  chooseAttachmentIntent,
  chooseDeleteAccess,
  confirmSourceDeletion,
  confirmDeleteAccess,
  confirmSourceArchive,
  confirmSourceImport,
  downloadAllOlderFiles,
  downloadOlderFile,
  downloadSourceFile,
  getSourceAudiences,
  getSourceFolders,
  importSourceAction,
  removeSourceImportFile,
  refreshSourceAction,
  selectSourceDeletion,
  selectSourceUpdate,
  setSourceImportAccess,
  setSourceImportExclusions,
  setSourceImportFolder,
  setSourceImportFolderName,
  setSourceImportType,
  type SourceActionCard,
  type AttachmentChoiceResponse,
  type SourceAudienceDirectory,
  type SourceFolderDirectory,
  confirmSourceUpdate,
  confirmSourceWebsiteUpdate,
  setSourceImportWebsite,
  setSourceImportWebsiteMode,
  updateSourceWebsite,
} from "./client";

const fieldClass =
  "w-full rounded-control border border-border-control bg-surface px-3 py-2 text-body";
const EMPTY_FILES: NonNullable<SourceActionCard["files"]> = [];

export function SourceActionView({
  card,
  conversationId,
  onUpdate,
  onRetryUpload,
  onAskAboutAttachments,
  uploadProgress = {},
}: {
  card: SourceActionCard;
  conversationId: string | null;
  onUpdate: (card: SourceActionCard) => void;
  onRetryUpload?: (actionId: string) => void;
  onAskAboutAttachments?: (response: AttachmentChoiceResponse) => Promise<void>;
  uploadProgress?: Record<string, number>;
}) {
  const [busy, setBusy] = useState(false);
  const [directory, setDirectory] = useState<SourceAudienceDirectory | null>(
    null,
  );
  const [directoryError, setDirectoryError] = useState(false);
  const [folders, setFolders] = useState<SourceFolderDirectory | null>(null);
  const [folderError, setFolderError] = useState(false);

  useEffect(() => {
    if (
      !["choose_access", "change_access"].includes(card.status) ||
      !conversationId
    )
      return;
    let active = true;
    void getSourceAudiences(conversationId)
      .then((result) => {
        if (active) setDirectory(result);
      })
      .catch(() => {
        if (active) setDirectoryError(true);
      });
    return () => {
      active = false;
    };
  }, [card.status, conversationId]);

  useEffect(() => {
    if (card.status !== "archive_processing" || !conversationId) return;
    let active = true;
    const timer = window.setTimeout(() => {
      void refreshSourceAction(conversationId, card.action_id)
        .then((result) => {
          if (active) onUpdate(result.card);
        })
        .catch((error: unknown) => {
          if (active)
            toast.error(
              error instanceof Error
                ? error.message
                : "Archive status could not be loaded.",
            );
        });
    }, 2000);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [card.action_id, card.status, conversationId, onUpdate]);

  useEffect(() => {
    if (card.status !== "choose_folder" || !conversationId) return;
    let active = true;
    void getSourceFolders(conversationId)
      .then((result) => {
        if (active) setFolders(result);
      })
      .catch(() => {
        if (active) setFolderError(true);
      });
    return () => {
      active = false;
    };
  }, [card.status, conversationId]);

  async function submit(
    action: () => Promise<{ card: SourceActionCard }>,
  ): Promise<void> {
    setBusy(true);
    try {
      const result = await action();
      onUpdate(result.card);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "The source action failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (!conversationId) return null;
  const activeConversationId = conversationId;

  const cancel = () =>
    void submit(() => cancelSourceAction(activeConversationId, card.action_id));
  const actionLabel =
    card.action_kind === "delete"
      ? "Manage sources"
      : card.action_kind === "older_files"
        ? "Older files"
        : card.action_kind === "all_sources"
          ? "All sources"
          : "Add to sources";
  const terminalStatuses = ["complete", "cancelled", "expired"];
  const files = card.files ?? EMPTY_FILES;

  async function chooseAttachment(choice: "ask" | "add") {
    setBusy(true);
    try {
      const response = await chooseAttachmentIntent(
        activeConversationId,
        card.action_id,
        choice,
      );
      onUpdate(response.card);
      if (response.source_card) onUpdate(response.source_card);
      if (choice === "ask" && onAskAboutAttachments)
        await onAskAboutAttachments(response);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "The file choice failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function download(
    load: () => Promise<Blob>,
    name: string,
  ): Promise<void> {
    setBusy(true);
    try {
      saveDownloadedBlob(await load(), name);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "The download failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (card.attachment_choice && card.status === "file_required")
    return (
      <section
        className="my-2 w-full max-w-[760px] rounded-card border border-border bg-surface-raised p-4"
        aria-label="Choose how to use the attached file"
      >
        <h3 className="font-semibold">
          What would you like to do with this file?
        </h3>
        {card.file_count > 1 && (
          <p className="mt-1 text-small text-muted">
            {card.file_count} files are attached.
          </p>
        )}
        {card.filename && (
          <p className="mt-1 break-all text-small text-muted">
            {card.filename}
          </p>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <Button disabled={busy} onClick={() => void chooseAttachment("ask")}>
            Ask about this file
          </Button>
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => void chooseAttachment("add")}
          >
            Add to sources
          </Button>
          <Button variant="ghost" disabled={busy} onClick={cancel}>
            Cancel
          </Button>
        </div>
      </section>
    );

  return (
    <section
      className="my-2 w-full max-w-[760px] rounded-card border border-border bg-surface-raised p-4"
      aria-label={`${actionLabel} action`}
    >
      <header className="mb-3 flex items-start justify-between gap-3">
        <div>
          <h3 className="font-semibold">{actionLabel}</h3>
          {card.filename && (
            <p className="mt-1 break-all text-small text-muted">
              {card.filename}
            </p>
          )}
        </div>
        {card.expires_at && !terminalStatuses.includes(card.status) && (
          <span className="shrink-0 text-small text-muted">
            Expires {new Date(card.expires_at).toLocaleString()}
          </span>
        )}
        {!terminalStatuses.includes(card.status) && (
          <Button
            variant="ghost"
            size="icon"
            aria-label="Cancel source action"
            disabled={busy}
            onClick={cancel}
          >
            <X aria-hidden="true" />
          </Button>
        )}
      </header>

      {card.file_count > 0 && (
        <div className="mb-3 flex flex-col gap-2">
          <p className="text-small text-muted">{card.file_count} of 10 files</p>
          <ul className="flex flex-col gap-2" aria-label="Files in this batch">
            {files.map((file) => (
              <li
                key={file.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-border px-3 py-2 text-small"
              >
                <span className="min-w-0 break-all">{file.name}</span>
                <span className="text-muted">{file.status}</span>
                {!terminalStatuses.includes(card.status) && (
                  <Button
                    variant="ghost"
                    disabled={busy}
                    aria-label={`Remove ${file.name}`}
                    onClick={() =>
                      void submit(() =>
                        removeSourceImportFile(
                          conversationId,
                          card.action_id,
                          file.id,
                        ),
                      )
                    }
                  >
                    Remove
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {(card.upload_errors ?? []).length > 0 && (
        <ul
          className="mb-3 flex flex-col gap-1 text-small text-warning"
          role="alert"
        >
          {(card.upload_errors ?? []).map((error, index) => (
            <li key={`${error.name}-${index}`}>
              {error.name}: {error.reason}
            </li>
          ))}
        </ul>
      )}
      {Object.entries(uploadProgress).map(([name, progress]) => (
        <p key={name} className="mb-2 text-small text-muted" role="status">
          Uploading {name}: {Math.round(progress * 100)}%
        </p>
      ))}
      {(card.status === "file_required" || card.status === "choose_type") &&
        onRetryUpload && (
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => onRetryUpload(card.action_id)}
          >
            {card.file_count > 0 ? "Add files" : "Choose files"}
          </Button>
        )}
      {card.status === "file_required" && (
        <>
          <p className="mt-2 text-small text-muted">
            Upload files, or add a website by its link.
          </p>
          {card.file_count === 0 && (
            <WebsiteLinkStep
              busy={busy}
              onSubmit={(url) =>
                void submit(() =>
                  setSourceImportWebsite(conversationId, card.action_id, url),
                )
              }
            />
          )}
        </>
      )}
      {card.status === "choose_website_mode" && (
        <WebsiteModeStep
          card={card}
          busy={busy}
          onSubmit={(mode) =>
            void submit(() =>
              setSourceImportWebsiteMode(conversationId, card.action_id, mode),
            )
          }
        />
      )}
      {card.status === "update_website" && (
        <WebsiteUpdateStep
          card={card}
          busy={busy}
          onSubmit={(url, mode) =>
            void submit(() =>
              updateSourceWebsite(conversationId, card.action_id, url, mode),
            )
          }
        />
      )}
      {card.status === "review_website_update" && (
        <div className="flex flex-col gap-3 text-small">
          <p>
            Change <strong>{card.website_name ?? "this website"}</strong> to{" "}
            <span className="break-all">{card.website_url}</span> (
            {websiteModeLabel(card.website_mode)}).
          </p>
          {card.website_mode === "live" && (
            <p
              className="rounded-control border border-warning p-3 text-warning"
              role="alert"
            >
              Live websites keep no pages: any pages stored for this website
              will be removed.
            </p>
          )}
          <div className="flex gap-2">
            <Button
              loading={busy}
              onClick={() =>
                void submit(() =>
                  confirmSourceWebsiteUpdate(conversationId, card.action_id),
                )
              }
            >
              Confirm change
            </Button>
            <Button variant="secondary" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {card.status === "choose_type" && (
        <TypeStep
          card={card}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              setSourceImportType(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "choose_folder" && (
        <FolderStep
          card={card}
          folders={folders}
          error={folderError}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              setSourceImportFolder(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "choose_folder_name" && (
        <CreateFolderNameStep
          card={card}
          busy={busy}
          onSubmit={(name) =>
            void submit(() =>
              setSourceImportFolderName(conversationId, card.action_id, name),
            )
          }
        />
      )}
      {card.status === "choose_access" && (
        <AccessStep
          card={card}
          directory={directory}
          directoryError={directoryError}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              setSourceImportAccess(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "choose_exclusions" && (
        <ExclusionStep
          card={card}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              setSourceImportExclusions(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "manage_sources" && (
        <DeleteSelectionStep
          card={card}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              selectSourceDeletion(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "change_access" && (
        <AccessStep
          card={card}
          directory={directory}
          directoryError={directoryError}
          busy={busy}
          onSubmit={(body) =>
            void submit(() =>
              chooseDeleteAccess(conversationId, card.action_id, body),
            )
          }
        />
      )}
      {card.status === "review_access" && (
        <AccessChangeReviewStep
          card={card}
          busy={busy}
          onConfirm={(broadenConfirmed) =>
            void submit(() =>
              confirmDeleteAccess(
                conversationId,
                card.action_id,
                broadenConfirmed,
              ),
            )
          }
          onCancel={cancel}
        />
      )}
      {card.status === "review_archive" && (
        <ArchiveReviewStep
          card={card}
          busy={busy}
          onConfirm={() =>
            void submit(() =>
              confirmSourceArchive(conversationId, card.action_id),
            )
          }
          onCancel={cancel}
        />
      )}
      {card.status === "archive_processing" && (
        <p className="text-small" role="status">
          Preparing the encrypted archive in the background. This file remains
          available in search until the archive is ready.
        </p>
      )}
      {card.status === "archive_failed" && (
        <p className="text-small text-danger" role="alert">
          The archive could not be created. The original source was kept.
        </p>
      )}
      {card.status === "older_files" && (
        <OlderFilesStep
          card={card}
          busy={busy}
          onDownload={(archive) =>
            void download(
              () =>
                downloadOlderFile(
                  conversationId,
                  card.action_id,
                  String(archive.id),
                ),
              String(archive.name),
            )
          }
          onDownloadAll={() =>
            void download(
              () => downloadAllOlderFiles(conversationId, card.action_id),
              "older-files.zip",
            )
          }
        />
      )}
      {card.status === "all_sources" && (
        <SourceListStep
          card={card}
          busy={busy}
          onDownload={(source) =>
            void download(
              () =>
                downloadSourceFile(
                  conversationId,
                  card.action_id,
                  String(source.id),
                ),
              String(source.name),
            )
          }
        />
      )}
      {card.status === "update_source" && (
        <UpdateSelectionStep
          card={card}
          busy={busy}
          onSubmit={(sourceId) =>
            void submit(() =>
              selectSourceUpdate(conversationId, card.action_id, sourceId),
            )
          }
        />
      )}
      {card.status === "update_file_required" && onRetryUpload && (
        <div className="flex flex-col gap-2">
          <p className="text-small text-muted">Attach one replacement file.</p>
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => onRetryUpload(card.action_id)}
          >
            Choose replacement file
          </Button>
        </div>
      )}
      {card.status === "review_delete" && (
        <div className="flex flex-col gap-3 text-small">
          <p>
            Selected: {String(card.delete_summary?.sources ?? 0)} source(s),{" "}
            {String(card.delete_summary?.folders ?? 0)} folder(s), including{" "}
            {String(card.delete_summary?.folder_sources ?? 0)} folder source(s).
          </p>
          <p
            className="rounded-control border border-warning p-3 text-warning"
            role="alert"
          >
            {String(
              card.delete_summary?.warning ??
                "Stored files, chunks, embeddings, and personal records will be removed.",
            )}
          </p>
          {[...(card.source_items ?? []), ...(card.folder_items ?? [])].map(
            (item) => (
              <p key={String(item.id)} className="break-all">
                {String(item.name)}
                {sourceModeSuffix(item)}
                {item.audience_label ? ` — ${String(item.audience_label)}` : ""}
              </p>
            ),
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              loading={busy}
              variant="danger"
              onClick={() =>
                void submit(() =>
                  confirmSourceDeletion(conversationId, card.action_id),
                )
              }
            >
              Delete permanently
            </Button>
            <Button variant="secondary" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {card.status === "review" && (
        <div className="flex flex-col gap-3 text-small">
          {card.folder_name && (
            <p>
              Folder: {card.folder_name} (
              {card.folder_audience_label ?? card.audience_label})
            </p>
          )}
          {card.website_url && (
            <div className="rounded-control border border-border p-3">
              <p className="font-medium break-all">{card.website_url}</p>
              <p>Type: Website · {websiteModeLabel(card.website_mode)}</p>
            </div>
          )}
          <p>Audience: {card.audience_label ?? "Only me"}</p>
          {card.audience_change_warning && (
            <p
              className="rounded-control border border-warning p-3 text-warning"
              role="alert"
            >
              This change broadens access for existing sources in this folder.
            </p>
          )}
          {files.map((file) => (
            <div
              key={file.id}
              className="rounded-control border border-border p-3"
            >
              <p className="font-medium break-all">{file.name}</p>
              <p>
                Type:{" "}
                {file.import_type === "personal_dataset"
                  ? "Personal data set"
                  : "Company source"}
              </p>
              {file.dataset && <p>Data set: {file.dataset.name}</p>}
              {file.file_kind === "table" && (
                <div>
                  <p>
                    Included columns:{" "}
                    {file.included_columns?.join(", ") || "None"}
                  </p>
                  <p>
                    Excluded columns:{" "}
                    {file.excluded_columns?.join(", ") || "None"}
                  </p>
                </div>
              )}
              <p>
                Excluded columns:{" "}
                {file.exclusions?.columns.join(", ") || "None"}
              </p>
              <p>
                Excluded rows:{" "}
                {file.exclusions?.row_conditions
                  .map(
                    (rule) =>
                      `${rule.column} ${rule.operator} ${JSON.stringify(rule.value)}`,
                  )
                  .join("; ") || "None"}
              </p>
              <p>
                Excluded sections:{" "}
                {file.exclusions?.sections.join(", ") || "None"}
              </p>
            </div>
          ))}
          {files.length === 0 && card.filename && (
            <div className="rounded-control border border-border p-3">
              <p className="font-medium break-all">{card.filename}</p>
              <p>
                Type:{" "}
                {card.import_type === "personal_dataset"
                  ? "Personal data set"
                  : "Company source"}
              </p>
              {card.dataset && <p>Data set: {card.dataset.name}</p>}
              {card.file_kind === "table" && (
                <div>
                  <p>
                    Included columns:{" "}
                    {card.included_columns?.join(", ") || "None"}
                  </p>
                  <p>
                    Excluded columns:{" "}
                    {card.excluded_columns?.join(", ") || "None"}
                  </p>
                </div>
              )}
              {card.included_columns?.some(
                (column) => card.column_risks?.[column] === "blocked",
              ) && (
                <p className="text-warning">
                  A password-like column was explicitly overridden and will be
                  included.
                </p>
              )}
            </div>
          )}
          {card.audience_columns &&
            Object.keys(card.audience_columns).length > 0 && (
              <ul className="list-disc pl-5">
                {Object.entries(card.audience_columns).map(
                  ([principal, columns]) => (
                    <li key={principal}>
                      {principal}: {columns.join(", ")}
                    </li>
                  ),
                )}
              </ul>
            )}
          <div className="flex flex-wrap gap-2">
            <Button
              loading={busy}
              onClick={() =>
                void submit(() =>
                  confirmSourceImport(conversationId, card.action_id),
                )
              }
            >
              Confirm settings
            </Button>
            <Button variant="secondary" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {card.status === "confirmed" && (
        <div className="flex gap-2">
          <Button
            loading={busy}
            onClick={() =>
              void submit(() =>
                importSourceAction(conversationId, card.action_id),
              )
            }
          >
            Import
          </Button>
          <Button variant="secondary" disabled={busy} onClick={cancel}>
            Cancel
          </Button>
        </div>
      )}
      {card.status === "review_update" && (
        <div className="flex flex-col gap-3 text-small">
          <p>
            Replace <strong>{card.filename ?? "this source"}</strong> with{" "}
            <strong>the new file</strong>.
          </p>
          <p>Folder and audience will remain unchanged.</p>
          <div className="flex gap-2">
            <Button
              loading={busy}
              onClick={() =>
                void submit(() =>
                  confirmSourceUpdate(conversationId, card.action_id),
                )
              }
            >
              Confirm replacement
            </Button>
            <Button variant="secondary" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {card.status === "complete" && (
        <p className="text-small" role="status">
          {card.management_result?.archived
            ? "Archive complete"
            : card.management_result?.access_changed
              ? "Access updated"
              : card.action_kind === "delete"
                ? "Deletion complete"
                : card.website_url && card.action_kind === "update"
                  ? "Website updated"
                  : card.website_url
                    ? "Website added"
                    : "Import complete"}
          {card.website_url && card.result?.queued
            ? " — the first sync is queued"
            : ""}
          {card.result?.rows ? ` — ${card.result.rows} rows processed` : ""}.
        </p>
      )}
      {card.status === "cancelled" && (
        <p className="text-small text-muted">This import was cancelled.</p>
      )}
      {card.status === "expired" && (
        <p className="text-small text-muted">
          This pending import expired. Start a new one to continue.
        </p>
      )}
    </section>
  );
}

type WebsiteMode = "indexed" | "live";

/** "Live" or "Indexed", for a website's mode. */
export function websiteModeLabel(mode: unknown): string {
  return mode === "live" ? "Live" : "Indexed";
}

/** " · Live" / " · Indexed" after a website in source lists; nothing for files. */
export function sourceModeSuffix(item: Record<string, unknown>): string {
  return item.kind === "website" ? ` · ${websiteModeLabel(item.mode)}` : "";
}

function WebsiteLinkStep({
  busy,
  onSubmit,
}: {
  busy: boolean;
  onSubmit: (url: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  if (!open)
    return (
      <Button
        className="mt-2"
        variant="secondary"
        disabled={busy}
        onClick={() => setOpen(true)}
      >
        Website link
      </Button>
    );
  return (
    <form
      className="mt-3 flex flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (url.trim()) onSubmit(url.trim());
      }}
    >
      <Label>
        Website address
        <input
          className={fieldClass}
          type="text"
          inputMode="url"
          placeholder="https://www.example.com"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          required
        />
      </Label>
      <Button type="submit" loading={busy} disabled={!url.trim()}>
        Continue
      </Button>
    </form>
  );
}

function WebsiteModeChoice({
  mode,
  onChange,
}: {
  mode: WebsiteMode;
  onChange: (mode: WebsiteMode) => void;
}) {
  const options: { value: WebsiteMode; label: string; help: string }[] = [
    {
      value: "live",
      label: "Live",
      help: "Pages are read when someone asks. Nothing is stored.",
    },
    {
      value: "indexed",
      label: "Indexed",
      help: "Pages are copied and searched. Synced now and every night.",
    },
  ];
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-1 font-medium">How should it be used?</legend>
      {options.map((option) => (
        <label key={option.value} className="flex items-start gap-2">
          <input
            type="radio"
            name="website-mode"
            value={option.value}
            checked={mode === option.value}
            onChange={() => onChange(option.value)}
          />
          <span>
            {option.label}
            <span className="block text-small text-muted">{option.help}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

function WebsiteModeStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (mode: WebsiteMode) => void;
}) {
  const [mode, setMode] = useState<WebsiteMode>("live");
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit(mode);
      }}
    >
      <p className="break-all text-small">{card.website_url}</p>
      <WebsiteModeChoice mode={mode} onChange={setMode} />
      <Button type="submit" loading={busy}>
        Continue
      </Button>
    </form>
  );
}

function WebsiteUpdateStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (url: string, mode: WebsiteMode) => void;
}) {
  const [url, setUrl] = useState(card.website_url ?? "");
  const [mode, setMode] = useState<WebsiteMode>(card.website_mode ?? "live");
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (url.trim()) onSubmit(url.trim(), mode);
      }}
    >
      <p className="font-medium">{card.website_name}</p>
      <Label>
        Website address
        <input
          className={fieldClass}
          type="text"
          inputMode="url"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          required
        />
      </Label>
      <WebsiteModeChoice mode={mode} onChange={setMode} />
      <Button type="submit" loading={busy} disabled={!url.trim()}>
        Review change
      </Button>
    </form>
  );
}

function UpdateSelectionStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (sourceId: string) => void;
}) {
  const [sourceId, setSourceId] = useState("");
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (sourceId) onSubmit(sourceId);
      }}
    >
      <Label>
        Source to update
        <select
          className={fieldClass}
          value={sourceId}
          onChange={(event) => setSourceId(event.target.value)}
          required
        >
          <option value="">Choose a source</option>
          {(card.source_items ?? []).map((item) => (
            <option key={String(item.id)} value={String(item.id)}>
              {String(item.name)}
              {sourceModeSuffix(item)} — {String(item.audience_label)} —{" "}
              {String(item.status)}
            </option>
          ))}
        </select>
      </Label>
      <Button type="submit" loading={busy} disabled={!sourceId}>
        Choose source
      </Button>
    </form>
  );
}

function DeleteSelectionStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (body: Schema<"DeleteSelectionIn">) => void;
}) {
  const [query, setQuery] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const [sourceModes, setSourceModes] = useState<
    Record<string, "delete" | "access" | "archive">
  >({});
  const [folders, setFolders] = useState<string[]>([]);
  const [folderModes, setFolderModes] = useState<
    Record<string, "folder_only" | "with_sources">
  >({});
  const matches = (name: string) =>
    name.toLowerCase().includes(query.toLowerCase());
  const selectedModes = new Set(
    sources.map((id) => sourceModes[id] ?? "delete"),
  );
  const mixedModes = selectedModes.size > 1;
  const selectedMode = [...selectedModes][0] ?? "delete";
  const invalidCombination =
    (selectedMode !== "delete" && folders.length > 0) ||
    (selectedMode === "archive" && sources.length > 1);

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          source_ids: sources,
          source_modes: Object.fromEntries(
            sources.map((id) => [id, sourceModes[id] ?? "delete"]),
          ),
          folder_ids: folders,
          folder_delete_modes: Object.fromEntries(
            folders.map((id) => [id, folderModes[id] ?? "folder_only"]),
          ),
        });
      }}
    >
      <Label>
        Search sources and folders
        <input
          className={fieldClass}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </Label>
      <fieldset className="flex flex-col gap-2">
        <legend className="font-medium">Sources</legend>
        {(card.source_items ?? [])
          .filter((item) => matches(String(item.name)))
          .map((item) => {
            const id = String(item.id);
            return (
              <div key={id} className="flex flex-wrap items-center gap-2">
                <Label className="flex flex-wrap items-center gap-2">
                  <input
                    type="checkbox"
                    aria-label={`Source: ${String(item.name)}`}
                    checked={sources.includes(id)}
                    onChange={(event) => {
                      const checked = event.target.checked;
                      setSources((current) =>
                        checked
                          ? [...current, id]
                          : current.filter((sourceId) => sourceId !== id),
                      );
                      if (checked)
                        setSourceModes((current) => ({
                          ...current,
                          [id]: current[id] ?? "delete",
                        }));
                    }}
                  />
                  <span className="break-all">{String(item.name)}</span>
                  <span className="text-muted">
                    {item.kind === "website"
                      ? `Website${sourceModeSuffix(item)}`
                      : String(item.folder_name ?? "No folder")}{" "}
                    · {String(item.audience_label)} · {String(item.status)}
                  </span>
                </Label>
                {String(item.kind) === "document" && sources.includes(id) && (
                  <Label>
                    Action for {String(item.name)}
                    <select
                      className={fieldClass}
                      value={sourceModes[id] ?? "delete"}
                      onChange={(event) =>
                        setSourceModes((current) => ({
                          ...current,
                          [id]: event.target.value as
                            "delete" | "access" | "archive",
                        }))
                      }
                    >
                      <option value="delete">Delete permanently</option>
                      <option value="access">Change access</option>
                      <option value="archive">Archive as zip</option>
                    </select>
                  </Label>
                )}
              </div>
            );
          })}
      </fieldset>
      <fieldset className="flex flex-col gap-2">
        <legend className="font-medium">Folders</legend>
        {(card.folder_items ?? [])
          .filter((item) => matches(String(item.name)))
          .map((item) => {
            const id = String(item.id);
            return (
              <div key={id} className="flex flex-wrap items-center gap-2">
                <Label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    aria-label={`Folder: ${String(item.name)}`}
                    checked={folders.includes(id)}
                    onChange={(event) =>
                      setFolders((current) =>
                        event.target.checked
                          ? [...current, id]
                          : current.filter((folderId) => folderId !== id),
                      )
                    }
                  />
                  {String(item.name)} ({String(item.documents)} sources) —{" "}
                  {String(item.audience_label)}
                </Label>
                {folders.includes(id) && (
                  <Label>
                    Folder deletion behavior: {String(item.name)}
                    <select
                      className={fieldClass}
                      value={folderModes[id] ?? "folder_only"}
                      onChange={(event) =>
                        setFolderModes((current) => ({
                          ...current,
                          [id]: event.target.value as
                            "folder_only" | "with_sources",
                        }))
                      }
                    >
                      <option value="folder_only">
                        Delete folder only; keep sources
                      </option>
                      <option value="with_sources">
                        Delete folder and its sources
                      </option>
                    </select>
                  </Label>
                )}
              </div>
            );
          })}
      </fieldset>
      {mixedModes && (
        <p className="text-small text-warning" role="status">
          Review one action at a time. Select the same action for all chosen
          files.
        </p>
      )}
      {selectedMode === "archive" && sources.length > 1 && (
        <p className="text-small text-warning" role="status">
          Archive one file at a time.
        </p>
      )}
      {selectedMode !== "delete" && folders.length > 0 && (
        <p className="text-small text-warning" role="status">
          Handle selected files and folders in separate steps.
        </p>
      )}
      <Button
        type="submit"
        loading={busy}
        disabled={
          (!sources.length && !folders.length) ||
          mixedModes ||
          invalidCombination
        }
      >
        Review selection
      </Button>
    </form>
  );
}

function AccessChangeReviewStep({
  card,
  busy,
  onConfirm,
  onCancel,
}: {
  card: SourceActionCard;
  busy: boolean;
  onConfirm: (broadenConfirmed: boolean) => void;
  onCancel: () => void;
}) {
  const [understood, setUnderstood] = useState(false);
  const items = card.source_items ?? [];
  return (
    <div className="flex flex-col gap-3 text-small">
      <p>
        Change the selected file audience to{" "}
        <strong>{card.audience_label ?? "Selected audience"}</strong>.
      </p>
      {items.map((item) => (
        <p key={String(item.id)} className="break-all">
          {String(item.name)} — {String(item.audience_label)}
        </p>
      ))}
      {card.audience_change_warning && (
        <div className="rounded-control border border-warning p-3 text-warning">
          <p role="alert">
            This will broaden access for {String(items.length)} selected
            file(s).
            {card.broadened_sources_count
              ? ` Affected: ${String(card.broadened_sources_count)}.`
              : ""}
          </p>
          <Label className="mt-2 flex items-center gap-2">
            <input
              type="checkbox"
              checked={understood}
              onChange={(event) => setUnderstood(event.target.checked)}
            />
            I understand and confirm the broader audience.
          </Label>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          loading={busy}
          variant={card.audience_change_warning ? "danger" : "primary"}
          disabled={card.audience_change_warning && !understood}
          onClick={() => onConfirm(understood)}
        >
          {card.audience_change_warning
            ? "Confirm broader access"
            : "Confirm access change"}
        </Button>
        <Button variant="secondary" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function ArchiveReviewStep({
  card,
  busy,
  onConfirm,
  onCancel,
}: {
  card: SourceActionCard;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const [item] = card.source_items ?? [];
  return (
    <div className="flex flex-col gap-3 text-small">
      <p className="font-medium break-all">
        {String(item?.name ?? "Selected source")}
      </p>
      <p>Original folder: {String(item?.folder_name ?? "No folder")}</p>
      <p>Audience: {String(item?.audience_label ?? "Unknown")}</p>
      <p>
        An encrypted zip of the stored, filtered copy will be saved in{" "}
        <strong>Older files</strong>. The source and its chunks will be removed
        from search after the archive is ready.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button loading={busy} variant="danger" onClick={onConfirm}>
          Archive as zip
        </Button>
        <Button variant="secondary" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function OlderFilesStep({
  card,
  busy,
  onDownload,
  onDownloadAll,
}: {
  card: SourceActionCard;
  busy: boolean;
  onDownload: (
    archive: NonNullable<SourceActionCard["archive_items"]>[number],
  ) => void;
  onDownloadAll: () => void;
}) {
  const archives = card.archive_items ?? [];
  const ready = archives.filter((archive) => archive.status === "ready");
  return (
    <div className="flex flex-col gap-3 text-small">
      {archives.length === 0 ? (
        <p role="status">No older files yet</p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Archived files">
          {archives.map((archive) => (
            <li
              key={String(archive.id)}
              className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-border p-3"
            >
              <div className="min-w-0">
                <p className="break-all font-medium">{String(archive.name)}</p>
                <p className="text-muted">
                  {String(archive.original_folder)} ·{" "}
                  {new Date(String(archive.archived_at)).toLocaleString()} ·{" "}
                  {formatSize(archive.size_bytes)} · {String(archive.status)}
                </p>
              </div>
              <Button
                variant="secondary"
                loading={busy}
                disabled={busy || archive.status !== "ready"}
                onClick={() => onDownload(archive)}
              >
                Download
              </Button>
            </li>
          ))}
        </ul>
      )}
      {ready.length > 0 && (
        <div className="flex flex-col items-start gap-1">
          <Button
            variant="secondary"
            loading={busy}
            disabled={busy}
            onClick={onDownloadAll}
          >
            Download all
          </Button>
          <p className="text-muted">
            If the combined download exceeds its size limit, download the listed
            files individually.
          </p>
        </div>
      )}
    </div>
  );
}

function SourceListStep({
  card,
  busy,
  onDownload,
}: {
  card: SourceActionCard;
  busy: boolean;
  onDownload: (
    source: NonNullable<SourceActionCard["source_items"]>[number],
  ) => void;
}) {
  const [query, setQuery] = useState("");
  const [folder, setFolder] = useState("");
  const sources = card.source_items ?? [];
  const folders = Array.from(
    new Set(sources.map((source) => String(source.folder_name ?? "No folder"))),
  ).sort((left, right) => left.localeCompare(right));
  const visible = sources.filter((source) => {
    const sourceFolder = String(source.folder_name ?? "No folder");
    const searchable = [
      source.name,
      sourceFolder,
      source.audience_label,
      source.status,
    ]
      .map((value) => String(value ?? ""))
      .join(" ")
      .toLowerCase();
    return (
      searchable.includes(query.toLowerCase()) &&
      (!folder || sourceFolder === folder)
    );
  });
  return (
    <div className="flex flex-col gap-3 text-small">
      <Label>
        Search sources
        <input
          className={fieldClass}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </Label>
      <Label>
        Filter by folder
        <select
          className={fieldClass}
          value={folder}
          onChange={(event) => setFolder(event.target.value)}
        >
          <option value="">All folders</option>
          {folders.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </Label>
      {visible.length === 0 ? (
        <p role="status">No sources match this search.</p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="All sources">
          {visible.map((source) => (
            <li
              key={String(source.id)}
              className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-border p-3"
            >
              <div className="min-w-0">
                <p className="break-all font-medium">{String(source.name)}</p>
                <p>
                  {source.kind === "personal_dataset"
                    ? "Personal data set"
                    : source.kind === "website"
                      ? `Website${sourceModeSuffix(source)}`
                      : "Company file"}{" "}
                  · {String(source.folder_name || "No folder")} ·{" "}
                  {String(source.audience_label)} · {String(source.status)} ·{" "}
                  {formatSize(source.size_bytes)}
                </p>
                {source.downloadable !== true &&
                  source.download_reason !== undefined &&
                  source.download_reason !== null && (
                    <p className="text-muted">
                      {String(source.download_reason)}
                    </p>
                  )}
              </div>
              <Button
                variant="secondary"
                loading={busy}
                disabled={busy || source.downloadable !== true}
                onClick={() => onDownload(source)}
              >
                Download
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function formatSize(value: unknown): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function saveDownloadedBlob(blob: Blob, name: string): void {
  const safeName = name
    // eslint-disable-next-line no-control-regex -- remove control characters from download names
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")
    .replace(/[. ]+$/, "");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = safeName || "download";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

function TypeStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (body: Schema<"TypeIn">) => void;
}) {
  const [type, setType] = useState<"company_document" | "personal_dataset">(
    "company_document",
  );
  const [decisions, setDecisions] = useState<
    Record<string, "include" | "exclude">
  >({});
  const [datasetName, setDatasetName] = useState("");
  const [description, setDescription] = useState("");
  const [ownerColumn, setOwnerColumn] = useState("");
  const [keyColumn, setKeyColumn] = useState("");
  const files = card.files ?? EMPTY_FILES;
  const [selectedFileId, setSelectedFileId] = useState(
    files[0]?.id ?? card.action_id,
  );
  const selectedFile = files.find((file) => file.id === selectedFileId);
  const columns = selectedFile?.columns ?? card.columns ?? [];
  const fileKind = selectedFile?.file_kind ?? card.file_kind;
  const columnRisks = selectedFile?.column_risks ?? card.column_risks;

  function selectFile(fileId: string) {
    const file = files.find((item) => item.id === fileId);
    setSelectedFileId(fileId);
    setType(file?.import_type ?? "company_document");
    setDecisions({});
    setDatasetName(file?.dataset?.name ?? "");
    setDescription(file?.dataset?.description ?? "");
    setOwnerColumn(file?.dataset?.owner_match_column ?? "");
    setKeyColumn(file?.dataset?.key_column ?? "");
  }

  function decide(column: string, value: "include" | "exclude") {
    setDecisions((current) => ({ ...current, [column]: value }));
  }

  function submit() {
    onSubmit({
      type,
      file_id: selectedFileId,
      column_decisions: decisions,
      dataset_name: type === "personal_dataset" ? datasetName : null,
      dataset_description: type === "personal_dataset" ? description : null,
      owner_match_column: type === "personal_dataset" ? ownerColumn : null,
      key_column: type === "personal_dataset" ? keyColumn : null,
    });
  }

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {files.length > 1 && (
        <Label>
          File type
          <select
            className={fieldClass}
            value={selectedFileId}
            onChange={(event) => selectFile(event.target.value)}
          >
            {files.map((file) => (
              <option key={file.id} value={file.id}>
                {file.name}
                {file.import_type ? " — type selected" : ""}
              </option>
            ))}
          </select>
        </Label>
      )}
      <Label>
        Source type
        <select
          className={fieldClass}
          value={type}
          onChange={(event) =>
            setType(
              event.target.value as "company_document" | "personal_dataset",
            )
          }
        >
          <option value="company_document">Company source</option>
          {fileKind === "table" && (
            <option value="personal_dataset">Personal data set</option>
          )}
        </select>
      </Label>
      {fileKind === "table" && (
        <fieldset className="flex flex-col gap-2">
          <legend className="font-medium">Columns</legend>
          {columns.map((column) => {
            const risk = columnRisks?.[column] ?? "none";
            if (risk === "none")
              return (
                <Label key={column} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={decisions[column] !== "exclude"}
                    onChange={(event) =>
                      decide(
                        column,
                        event.target.checked ? "include" : "exclude",
                      )
                    }
                  />
                  {column}
                </Label>
              );
            const value =
              decisions[column] ?? (risk === "blocked" ? "exclude" : "");
            return (
              <Label key={column} className="flex flex-wrap items-center gap-2">
                <span className="min-w-32">{column}</span>
                <select
                  className={`${fieldClass} max-w-48`}
                  value={value}
                  required
                  onChange={(event) =>
                    decide(column, event.target.value as "include" | "exclude")
                  }
                >
                  <option value="">Choose</option>
                  <option value="include">
                    {risk === "blocked"
                      ? "Override default block and include"
                      : "Include"}
                  </option>
                  <option value="exclude">Exclude</option>
                </select>
                <span className="text-small text-muted">
                  {risk === "blocked"
                    ? "Password-like; excluded by default"
                    : "Salary-like; choose include or exclude"}
                </span>
              </Label>
            );
          })}
        </fieldset>
      )}
      {type === "personal_dataset" && (
        <>
          <Label>
            Data set name
            <input
              className={fieldClass}
              value={datasetName}
              onChange={(event) => setDatasetName(event.target.value)}
              pattern="[a-z][a-z0-9_]{1,62}"
              required
            />
          </Label>
          <Label>
            Description
            <Textarea
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              required
            />
          </Label>
          <ColumnSelect
            label="Owner email column"
            columns={columns}
            value={ownerColumn}
            onChange={setOwnerColumn}
          />
          <ColumnSelect
            label="Unique row key column"
            columns={columns}
            value={keyColumn}
            onChange={setKeyColumn}
          />
        </>
      )}
      <div className="flex gap-2">
        <Button type="submit" loading={busy}>
          Continue
        </Button>
        <span className="self-center text-small text-muted">
          Password-like columns stay excluded unless explicitly overridden.
        </span>
      </div>
    </form>
  );
}

function ColumnSelect({
  label,
  columns,
  value,
  onChange,
}: {
  label: string;
  columns: string[];
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Label>
      {label}
      <select
        className={fieldClass}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        required
      >
        <option value="">Choose a column</option>
        {columns.map((column) => (
          <option key={column} value={column}>
            {column}
          </option>
        ))}
      </select>
    </Label>
  );
}

function CreateFolderNameStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (name: string) => void;
}) {
  const [name, setName] = useState(card.suggested_folder_name ?? "");
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit(name.trim());
      }}
    >
      <Label>
        Folder name
        <input
          className={fieldClass}
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={100}
          pattern="[^/\\\\]+"
          required
        />
      </Label>
      <Button type="submit" loading={busy} disabled={!name.trim()}>
        Continue
      </Button>
    </form>
  );
}

function FolderStep({
  card,
  folders,
  error,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  folders: SourceFolderDirectory | null;
  error: boolean;
  busy: boolean;
  onSubmit: (body: Schema<"FolderIn">) => void;
}) {
  const [choice, setChoice] = useState<"none" | "existing" | "new">("none");
  const [folderId, setFolderId] = useState("");
  const [name, setName] = useState(card.suggested_folder_name ?? "");
  const [sourceIds, setSourceIds] = useState<string[]>([]);

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          choice,
          folder_id: choice === "existing" ? folderId : null,
          name: choice === "new" ? name : null,
          source_ids: sourceIds,
        });
      }}
    >
      <Label>
        Add these files to
        <select
          className={fieldClass}
          value={choice}
          onChange={(event) => setChoice(event.target.value as typeof choice)}
        >
          <option value="none">No folder</option>
          <option value="existing">An existing folder</option>
          <option value="new">A new folder</option>
        </select>
      </Label>
      {choice === "existing" && (
        <>
          <Label>
            Folder
            <select
              className={fieldClass}
              value={folderId}
              onChange={(event) => setFolderId(event.target.value)}
              required
            >
              <option value="">Choose a folder</option>
              {(folders?.folders ?? []).map((folder) => (
                <option key={folder.id} value={folder.id}>
                  {folder.name} — {folder.audience_label}
                </option>
              ))}
            </select>
          </Label>
          {card.suggested_folder_name && (
            <fieldset className="flex flex-col gap-2">
              <legend className="font-medium">Existing sources to move</legend>
              {(card.source_items ?? []).map((item) => (
                <Label
                  key={String(item.id)}
                  className="flex items-center gap-2"
                >
                  <input
                    type="checkbox"
                    checked={sourceIds.includes(String(item.id))}
                    onChange={(event) =>
                      setSourceIds((current) =>
                        event.target.checked
                          ? [...current, String(item.id)]
                          : current.filter((id) => id !== String(item.id)),
                      )
                    }
                  />
                  {String(item.name)} — {String(item.audience_label)}
                </Label>
              ))}
            </fieldset>
          )}
        </>
      )}
      {choice === "new" && (
        <Label>
          New folder name
          <input
            className={fieldClass}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={100}
            pattern="[^/\\]+"
            required
          />
        </Label>
      )}
      {error && (
        <p role="alert" className="text-small text-danger">
          Folders could not be loaded. Try again later.
        </p>
      )}
      <Button
        type="submit"
        loading={busy}
        disabled={error || (choice === "existing" && !folderId)}
      >
        Continue
      </Button>
    </form>
  );
}

function AccessStep({
  card,
  directory,
  directoryError,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  directory: SourceAudienceDirectory | null;
  directoryError: boolean;
  busy: boolean;
  onSubmit: (body: Schema<"AccessIn">) => void;
}) {
  const [choice, setChoice] = useState<
    "only_me" | "hr" | "everyone" | "custom"
  >("only_me");
  const [folderAudienceChoice, setFolderAudienceChoice] = useState<
    "keep" | "change"
  >("keep");
  const [selected, setSelected] = useState<string[]>([]);
  const [visible, setVisible] = useState<Record<string, string[]>>({});
  const files = card.files ?? EMPTY_FILES;
  const options = [
    ...(directory?.roles ?? []),
    ...(directory?.departments ?? []),
    ...(directory?.people ?? []),
  ];
  const hrOptions = options.filter(
    (option) =>
      option.principal.startsWith("role:") &&
      `${option.principal} ${option.label}`.toLowerCase().includes("hr"),
  );
  const audiences = choice === "hr" ? hrOptions : options;
  const personalFields = Array.from(
    new Map(
      [
        ...files.flatMap((file) => file.dataset?.fields ?? []),
        ...(card.dataset?.fields ?? []),
      ].map((field) => [field.name, field]),
    ).values(),
  );
  const hasPersonalDataset =
    files.some((file) => file.import_type === "personal_dataset") ||
    card.import_type === "personal_dataset";
  const audienceTargets =
    choice === "everyone" ? ["everyone"] : choice === "only_me" ? [] : selected;

  function togglePrincipal(principal: string) {
    setSelected((current) =>
      current.includes(principal)
        ? current.filter((entry) => entry !== principal)
        : [...current, principal],
    );
  }

  function toggleVisible(principal: string, column: string) {
    setVisible((current) => {
      const columns = current[principal] ?? [];
      return {
        ...current,
        [principal]: columns.includes(column)
          ? columns.filter((entry) => entry !== column)
          : [...columns, column],
      };
    });
  }

  function submit() {
    const keepFolderAudience =
      card.folder_id && folderAudienceChoice === "keep";
    const principals = keepFolderAudience
      ? []
      : choice === "only_me"
        ? []
        : choice === "everyone"
          ? ["everyone"]
          : selected;
    onSubmit({
      choice,
      principals,
      folder_audience_choice: card.folder_id ? folderAudienceChoice : null,
      visible_columns: hasPersonalDataset
        ? Object.fromEntries(
            audienceTargets.map((principal) => [
              principal,
              visible[principal] ?? [],
            ]),
          )
        : {},
    });
  }

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {card.folder_id && (
        <Label>
          Existing folder access: {card.folder_audience_label}
          <select
            className={fieldClass}
            value={folderAudienceChoice}
            onChange={(event) =>
              setFolderAudienceChoice(
                event.target.value as typeof folderAudienceChoice,
              )
            }
          >
            <option value="keep">Keep this audience</option>
            <option value="change">Change audience</option>
          </select>
        </Label>
      )}
      {(!card.folder_id || folderAudienceChoice === "change") && (
        <Label>
          Who can access this?
          <select
            className={fieldClass}
            value={choice}
            onChange={(event) => setChoice(event.target.value as typeof choice)}
          >
            <option value="only_me">Only me</option>
            <option value="hr">HR</option>
            <option value="everyone">Everyone</option>
            <option value="custom">Custom selection</option>
          </select>
        </Label>
      )}
      {(!card.folder_id || folderAudienceChoice === "change") &&
        (choice === "custom" || choice === "hr") && (
          <fieldset className="flex max-h-56 flex-col gap-2 overflow-auto">
            <legend className="font-medium">
              {choice === "hr"
                ? "Select HR roles"
                : "Select roles, departments, or people"}
            </legend>
            {directoryError && (
              <p role="alert" className="text-small text-danger">
                Audience choices could not be loaded. Try again later.
              </p>
            )}
            {audiences.map((option) => (
              <Label key={option.principal} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={selected.includes(option.principal)}
                  onChange={() => togglePrincipal(option.principal)}
                />
                {option.label}
              </Label>
            ))}
            {choice === "hr" && hrOptions.length === 0 && (
              <p className="text-small text-muted">
                No HR role is available in this workspace.
              </p>
            )}
          </fieldset>
        )}
      {(!card.folder_id || folderAudienceChoice === "change") &&
        hasPersonalDataset &&
        audienceTargets.map((principal) => (
          <fieldset key={principal} className="flex flex-col gap-2">
            <legend className="font-medium">
              Columns visible to {principal}
            </legend>
            {personalFields.map((field) => (
              <Label key={field.name} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={(visible[principal] ?? []).includes(field.name)}
                  onChange={() => toggleVisible(principal, field.name)}
                />
                {field.label}
              </Label>
            ))}
          </fieldset>
        ))}
      <Button
        type="submit"
        loading={busy}
        disabled={
          ((!card.folder_id || folderAudienceChoice === "change") &&
            (choice === "custom" || choice === "hr") &&
            selected.length === 0) ||
          (choice === "hr" && hrOptions.length === 0)
        }
      >
        Continue
      </Button>
    </form>
  );
}

function ExclusionStep({
  card,
  busy,
  onSubmit,
}: {
  card: SourceActionCard;
  busy: boolean;
  onSubmit: (body: Schema<"ExclusionsIn">) => void;
}) {
  const files = card.files ?? EMPTY_FILES;
  const [none, setNone] = useState(true);
  const [text, setText] = useState("");
  const [selectedFileId, setSelectedFileId] = useState(
    files.find((file) => !file.exclusion_confirmed)?.id ??
      files[0]?.id ??
      card.action_id,
  );
  const unfinished = files.find((file) => !file.exclusion_confirmed);
  const selectedFile = files.find((file) => file.id === selectedFileId);
  const activeFileId =
    selectedFile?.exclusion_confirmed && unfinished
      ? unfinished.id
      : selectedFileId;
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          none,
          text: none ? null : text,
          file_id: activeFileId,
        });
      }}
    >
      {files.length > 1 && (
        <Label>
          File
          <select
            className={fieldClass}
            value={activeFileId}
            onChange={(event) => {
              setSelectedFileId(event.target.value);
              setNone(true);
              setText("");
            }}
          >
            {files.map((file) => (
              <option key={file.id} value={file.id}>
                {file.name}
                {file.exclusion_confirmed ? " — confirmed" : ""}
              </option>
            ))}
          </select>
        </Label>
      )}
      <fieldset className="flex flex-col gap-2">
        <legend className="font-medium">Exclude any data?</legend>
        <Label className="flex items-center gap-2">
          <input
            type="radio"
            name="source-exclusions"
            checked={none}
            onChange={() => setNone(true)}
          />
          None
        </Label>
        <Label className="flex items-center gap-2">
          <input
            type="radio"
            name="source-exclusions"
            checked={!none}
            onChange={() => setNone(false)}
          />
          Describe rows, columns, or sections to exclude
        </Label>
      </fieldset>
      {!none && (
        <Label>
          Exclusion instructions
          <Textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            maxLength={4000}
            required
            placeholder="For example: exclude rows where status is archived"
          />
        </Label>
      )}
      <p className="text-small text-muted">
        The instruction is checked against the inspected columns and sections.
        You will review the structured exclusions before confirming.
      </p>
      <Button type="submit" loading={busy}>
        Review
      </Button>
    </form>
  );
}
