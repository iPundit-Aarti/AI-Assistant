/*
 * The conversation list (DESIGN §17.2): search, rename, delete; collapsible. The newest
 * conversation first, as the API returns them.
 */
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Input,
  Skeleton,
  cn,
  deleteConversation,
  focusRing,
  renameConversation,
  toast,
} from "@lumen/shared";
import type { Conversation } from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { MoreHorizontal, Pencil, Plus, Search, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";

import { conversationsQuery } from "./queries";

const UNTITLED = "New conversation";
const dayFormat = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
});

function titleOf(conversation: Conversation): string {
  return conversation.title || UNTITLED;
}

export function ConversationList({
  currentId,
  className,
}: {
  currentId: string | null;
  className?: string;
}) {
  const conversations = useQuery(conversationsQuery);
  const [filter, setFilter] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const shown = (conversations.data ?? []).filter((c) =>
    titleOf(c).toLowerCase().includes(filter.trim().toLowerCase()),
  );

  let list;
  if (conversations.isPending) {
    list = (
      <div
        className="flex flex-col gap-2 px-2"
        aria-label="Loading conversations"
      >
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-3/4" />
      </div>
    );
  } else if (conversations.isError) {
    list = (
      <div className="flex flex-col gap-2 px-2 text-small text-muted">
        <p>Your conversations couldn't be loaded.</p>
        <Button
          size="sm"
          variant="secondary"
          className="self-start"
          onClick={() => void conversations.refetch()}
        >
          Try again
        </Button>
      </div>
    );
  } else if (shown.length === 0) {
    list = (
      <p className="px-2 text-small text-muted">
        {filter.trim()
          ? "No conversation title matches your search."
          : "Your conversations appear here once you ask something."}
      </p>
    );
  } else {
    list = (
      <ul className="flex flex-col gap-0.5" aria-label="Conversations">
        {shown.map((conversation) =>
          renaming === conversation.id ? (
            <RenameRow
              key={conversation.id}
              conversation={conversation}
              onDone={() => setRenaming(null)}
            />
          ) : (
            <ConversationRow
              key={conversation.id}
              conversation={conversation}
              current={conversation.id === currentId}
              onRename={() => setRenaming(conversation.id)}
              onDelete={() => setDeleting(conversation)}
            />
          ),
        )}
      </ul>
    );
  }

  return (
    <nav
      aria-label="Conversations"
      className={cn(
        "flex min-h-0 w-64 shrink-0 flex-col gap-3 border-r border-border bg-surface-sunken p-3",
        className,
      )}
    >
      <Button asChild variant="secondary" className="justify-start">
        <Link to="/chat">
          <Plus aria-hidden="true" />
          New chat
        </Link>
      </Button>
      <div className="relative">
        <Search
          className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted"
          aria-hidden="true"
        />
        <Input
          type="search"
          aria-label="Search conversations"
          placeholder="Search"
          className="pl-8"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">{list}</div>
      <DeleteDialog
        conversation={deleting}
        currentId={currentId}
        onClose={() => setDeleting(null)}
      />
    </nav>
  );
}

function ConversationRow({
  conversation,
  current,
  onRename,
  onDelete,
}: {
  conversation: Conversation;
  current: boolean;
  onRename: () => void;
  onDelete: () => void;
}) {
  const title = titleOf(conversation);
  return (
    <li
      className={cn(
        "group flex items-center rounded-control hover:bg-surface-hover",
        current && "bg-accent-subtle hover:bg-accent-subtle",
      )}
    >
      <Link
        to="/chat/$conversationId"
        params={{ conversationId: conversation.id }}
        aria-current={current ? "page" : undefined}
        className={cn(
          "flex min-w-0 flex-1 items-baseline justify-between gap-2 rounded-control px-2 py-1.5",
          current ? "text-accent-text" : "text-text",
          focusRing,
        )}
      >
        <span className="truncate">{title}</span>
        <span className="shrink-0 text-small text-muted">
          {dayFormat.format(new Date(conversation.last_message_at))}
        </span>
      </Link>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="size-8 shrink-0 text-muted"
            aria-label={`More actions for ${title}`}
          >
            <MoreHorizontal aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={onRename}>
            <Pencil aria-hidden="true" />
            Rename
          </DropdownMenuItem>
          <DropdownMenuItem danger onSelect={onDelete}>
            <Trash2 aria-hidden="true" />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  );
}

function RenameRow({
  conversation,
  onDone,
}: {
  conversation: Conversation;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState(conversation.title ?? "");
  const rename = useMutation({
    mutationFn: () => renameConversation(conversation.id, title.trim()),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim() || title.trim() === conversation.title) {
      onDone();
      return;
    }
    rename.mutate();
  }

  return (
    <li className="px-1 py-1">
      <form onSubmit={submit}>
        <Input
          autoFocus
          aria-label="Conversation title"
          maxLength={200}
          value={title}
          disabled={rename.isPending}
          onChange={(event) => setTitle(event.target.value)}
          onBlur={submit}
          onKeyDown={(event) => {
            if (event.key === "Escape") onDone();
          }}
        />
      </form>
    </li>
  );
}

function DeleteDialog({
  conversation,
  currentId,
  onClose,
}: {
  conversation: Conversation | null;
  currentId: string | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const remove = useMutation({
    mutationFn: (id: string) => deleteConversation(id),
    onSuccess: async (_, id) => {
      onClose();
      toast.success("Conversation deleted.");
      if (id === currentId) await navigate({ to: "/chat" });
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
  });
  return (
    <Dialog
      open={conversation !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete this conversation?</DialogTitle>
          <DialogDescription>
            “{conversation ? titleOf(conversation) : ""}” is deleted with all
            its messages and the files attached in it. This can’t be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="secondary" onClick={onClose}>
            Keep it
          </Button>
          <Button
            variant="danger"
            loading={remove.isPending}
            onClick={() => conversation && remove.mutate(conversation.id)}
          >
            Delete conversation
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
