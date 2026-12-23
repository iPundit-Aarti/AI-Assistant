import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Schema } from "../api";
import { SourceActionView, sourceModeSuffix } from "./source-action";
import {
  confirmSourceWebsiteUpdate,
  setSourceImportWebsite,
  setSourceImportWebsiteMode,
  updateSourceWebsite,
  confirmSourceImport,
  confirmSourceDeletion,
  getSourceAudiences,
  importSourceAction,
  selectSourceDeletion,
  setSourceImportAccess,
} from "./client";

vi.mock("./client", () => ({
  cancelSourceAction: vi.fn(),
  confirmSourceImport: vi.fn(),
  confirmSourceDeletion: vi.fn(),
  getSourceAudiences: vi.fn(),
  importSourceAction: vi.fn(),
  selectSourceDeletion: vi.fn(),
  setSourceImportAccess: vi.fn(),
  setSourceImportExclusions: vi.fn(),
  setSourceImportType: vi.fn(),
  setSourceImportWebsite: vi.fn(),
  setSourceImportWebsiteMode: vi.fn(),
  updateSourceWebsite: vi.fn(),
  confirmSourceWebsiteUpdate: vi.fn(),
}));

const card: Schema<"SourceActionCard"> = {
  action_id: "action-1",
  status: "review",
  file_count: 0,
  filename: "staff.csv",
  audience_change_warning: false,
  broadened_sources_count: 0,
  file_kind: "table",
  columns: ["email", "id", "name"],
  sections: [],
  column_risks: {},
  import_type: "personal_dataset",
  files: [],
  dataset: {
    name: "staff_data",
    description: "Staff",
    owner_match_column: "email",
    key_column: "id",
    fields: [
      {
        name: "name",
        label: "Name",
        type: "text",
        description: "",
        sensitive: false,
      },
    ],
  },
  audience_columns: {},
  exclusions: { columns: [], row_conditions: [], sections: [] },
  result: null,
  attachment_choice: false,
};

const result = (status: Schema<"SourceActionCard">["status"]) => ({
  action_id: card.action_id,
  card: { ...card, status },
});

describe("SourceActionView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("collects visible columns for the Everyone audience", async () => {
    vi.mocked(getSourceAudiences).mockResolvedValue({
      roles: [],
      departments: [],
      people: [],
    });
    vi.mocked(setSourceImportAccess).mockResolvedValue(
      result("choose_exclusions"),
    );

    render(
      <SourceActionView
        card={{ ...card, status: "choose_access" }}
        conversationId="conversation-1"
        onUpdate={() => undefined}
      />,
    );

    fireEvent.change(screen.getByLabelText("Who can access this?"), {
      target: { value: "everyone" },
    });
    fireEvent.click(await screen.findByLabelText("Name"));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));

    await waitFor(() => {
      expect(setSourceImportAccess).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
        {
          choice: "everyone",
          principals: ["everyone"],
          folder_audience_choice: null,
          visible_columns: { everyone: ["name"] },
        },
      );
    });
  });

  it("requires a separate import action after review confirmation", async () => {
    vi.mocked(confirmSourceImport).mockResolvedValue(result("confirmed"));
    vi.mocked(importSourceAction).mockResolvedValue(result("complete"));

    const onUpdate = vi.fn();
    const { rerender } = render(
      <SourceActionView
        card={card}
        conversationId="conversation-1"
        onUpdate={onUpdate}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Confirm settings" }));
    await waitFor(() =>
      expect(confirmSourceImport).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
      ),
    );
    expect(importSourceAction).not.toHaveBeenCalled();
    expect(onUpdate).toHaveBeenCalledWith(result("confirmed").card);

    rerender(
      <SourceActionView
        card={result("confirmed").card}
        conversationId="conversation-1"
        onUpdate={onUpdate}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() =>
      expect(importSourceAction).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
      ),
    );
  });

  it("shows included and excluded columns before confirmation", () => {
    render(
      <SourceActionView
        card={{
          ...card,
          file_kind: "table",
          columns: ["email", "password", "salary"],
          included_columns: ["email", "password"],
          excluded_columns: ["salary"],
          column_risks: { password: "blocked", salary: "review" },
        }}
        conversationId="conversation-1"
        onUpdate={() => undefined}
      />,
    );

    expect(screen.getByText("Included columns: email, password")).toBeVisible();
    expect(screen.getByText("Excluded columns: salary")).toBeVisible();
    expect(
      screen.getByText(
        "A password-like column was explicitly overridden and will be included.",
      ),
    ).toBeVisible();
  });

  it("reviews selected sources and requires confirmation before deletion", async () => {
    const managementCard: Schema<"SourceActionCard"> = {
      ...card,
      status: "manage_sources",
      action_kind: "delete",
      source_items: [
        {
          id: "document-1",
          name: "HR.csv",
          kind: "document",
          folder_name: "HR",
          audience_label: "HR",
          status: "indexed",
        },
      ],
      folder_items: [
        {
          id: "folder-1",
          name: "HR",
          audience_label: "HR",
          documents: 1,
        },
      ],
    };
    vi.mocked(selectSourceDeletion).mockResolvedValue({
      action_id: "action-1",
      card: {
        ...managementCard,
        status: "review_delete",
        delete_summary: {
          sources: 1,
          folders: 1,
          folder_sources: 1,
          folder_only_sources: 0,
          warning:
            "Stored files, chunks, embeddings, and personal records will be removed.",
        },
      },
    });

    const onUpdate = vi.fn();
    const { rerender } = render(
      <SourceActionView
        card={managementCard}
        conversationId="conversation-1"
        onUpdate={onUpdate}
      />,
    );

    fireEvent.click(screen.getByLabelText("Source: HR.csv"));
    fireEvent.click(screen.getByLabelText("Folder: HR"));
    fireEvent.change(screen.getByLabelText("Folder deletion behavior: HR"), {
      target: { value: "with_sources" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review selection" }));

    await waitFor(() =>
      expect(selectSourceDeletion).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
        {
          source_ids: ["document-1"],
          source_modes: { "document-1": "delete" },
          folder_ids: ["folder-1"],
          folder_delete_modes: { "folder-1": "with_sources" },
        },
      ),
    );
    expect(onUpdate).toHaveBeenCalledWith(
      expect.objectContaining({ status: "review_delete" }),
    );

    vi.mocked(confirmSourceDeletion).mockResolvedValue({
      action_id: "action-1",
      card: { ...managementCard, status: "complete" },
    });
    rerender(
      <SourceActionView
        card={{
          ...managementCard,
          status: "review_delete",
          delete_summary: {
            sources: 1,
            folders: 1,
            folder_sources: 1,
            folder_only_sources: 0,
            warning:
              "Stored files, chunks, embeddings, and personal records will be removed.",
          },
        }}
        conversationId="conversation-1"
        onUpdate={onUpdate}
      />,
    );
    expect(screen.getByText(/Stored files, chunks, embeddings/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Delete permanently" }));
    await waitFor(() =>
      expect(confirmSourceDeletion).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
      ),
    );
  });

  it("adds a website by its link from the add card", async () => {
    const websiteCard: Schema<"SourceActionCard"> = {
      ...card,
      status: "file_required",
      filename: null,
      import_type: null,
      dataset: null,
    };
    vi.mocked(setSourceImportWebsite).mockResolvedValue({
      action_id: card.action_id,
      card: {
        ...websiteCard,
        status: "choose_website_mode",
        website_url: "https://example.com",
      },
    });
    const onUpdate = vi.fn();
    render(
      <SourceActionView
        card={websiteCard}
        conversationId="conversation-1"
        onUpdate={onUpdate}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Website link" }));
    fireEvent.change(screen.getByLabelText("Website address"), {
      target: { value: " example.com " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() =>
      expect(setSourceImportWebsite).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
        "example.com",
      ),
    );
    expect(onUpdate).toHaveBeenCalled();
  });

  it("asks Live or Indexed for a new website", async () => {
    vi.mocked(setSourceImportWebsiteMode).mockResolvedValue(
      result("choose_access"),
    );
    render(
      <SourceActionView
        card={{
          ...card,
          status: "choose_website_mode",
          filename: null,
          website_url: "https://example.com",
        }}
        conversationId="conversation-1"
        onUpdate={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("radio", { name: /Indexed/ }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() =>
      expect(setSourceImportWebsiteMode).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
        "indexed",
      ),
    );
  });

  it("changes a website and warns before switching it to Live", async () => {
    vi.mocked(updateSourceWebsite).mockResolvedValue(
      result("review_website_update"),
    );
    vi.mocked(confirmSourceWebsiteUpdate).mockResolvedValue(result("complete"));
    const website = {
      ...card,
      filename: null,
      website_url: "https://example.com",
      website_mode: "indexed" as const,
      website_name: "example.com",
    };
    const { rerender } = render(
      <SourceActionView
        card={{ ...website, status: "update_website" }}
        conversationId="conversation-1"
        onUpdate={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("radio", { name: /Live/ }));
    fireEvent.click(screen.getByRole("button", { name: "Review change" }));
    await waitFor(() =>
      expect(updateSourceWebsite).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
        "https://example.com",
        "live",
      ),
    );
    rerender(
      <SourceActionView
        card={{
          ...website,
          status: "review_website_update",
          website_mode: "live",
        }}
        conversationId="conversation-1"
        onUpdate={vi.fn()}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/will be removed/);
    fireEvent.click(screen.getByRole("button", { name: "Confirm change" }));
    await waitFor(() =>
      expect(confirmSourceWebsiteUpdate).toHaveBeenCalledWith(
        "conversation-1",
        "action-1",
      ),
    );
  });

  it("labels websites Live or Indexed in source lists", () => {
    expect(sourceModeSuffix({ kind: "website", mode: "live" })).toBe(" · Live");
    expect(sourceModeSuffix({ kind: "website", mode: "indexed" })).toBe(
      " · Indexed",
    );
    expect(sourceModeSuffix({ kind: "document" })).toBe("");
  });
});
