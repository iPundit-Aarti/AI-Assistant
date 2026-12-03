// Groups: from the company sign-in (synced at each sign-in, task 4.1) and from sources.
// They are changed where they come from; here they are listed with their members and
// the roles granted to them (grants are set on the Roles tab).
import {
  EmptyState,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Skeleton,
  StatusChip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@lumen/shared";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  PERSON_STATUS,
  groupQuery,
  groupsQuery,
  personLabel,
} from "../queries";

const KIND = { group: "Sign-in group", source: "Source group" } as const;

export function GroupsTab() {
  const groups = useQuery(groupsQuery);
  const [open, setOpen] = useState<string | null>(null);
  const items = groups.data ?? [];

  return (
    <div className="flex flex-col gap-4 pt-4">
      {groups.isPending ? (
        <Skeleton className="h-32" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No groups yet"
          description="Groups appear when people sign in with the company account, or when a source shares its own groups."
        />
      ) : (
        <Table aria-label="Groups">
          <TableHeader>
            <TableRow>
              <TableHead>Group</TableHead>
              <TableHead>Comes from</TableHead>
              <TableHead>Members</TableHead>
              <TableHead>Roles granted</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((group) => (
              <TableRow key={group.id}>
                <TableCell>
                  <button
                    type="button"
                    onClick={() => setOpen(group.id)}
                    className="text-left font-medium text-accent-text underline-offset-2 hover:underline"
                  >
                    {group.display_name}
                  </button>
                  {group.display_name !== group.key && (
                    <div className="text-small text-muted">{group.key}</div>
                  )}
                </TableCell>
                <TableCell>{KIND[group.kind]}</TableCell>
                <TableCell>{group.members}</TableCell>
                <TableCell>{group.roles.join(", ") || "None"}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <Sheet
        open={open !== null}
        onOpenChange={(next) => !next && setOpen(null)}
      >
        {open && <GroupSheet groupId={open} />}
      </Sheet>
    </div>
  );
}

function GroupSheet({ groupId }: { groupId: string }) {
  const group = useQuery(groupQuery(groupId));
  const data = group.data;
  return (
    <SheetContent className="overflow-y-auto">
      <SheetHeader>
        <SheetTitle>{data?.display_name ?? "Group"}</SheetTitle>
        <SheetDescription>
          {data
            ? `${KIND[data.kind]} · ${data.members} ${data.members === 1 ? "member" : "members"}`
            : "Loading…"}
        </SheetDescription>
      </SheetHeader>
      {group.isPending ? (
        <Skeleton className="h-40" />
      ) : group.isError ? (
        <p role="alert" className="text-danger-text">
          This group could not be loaded: {group.error.message}
        </p>
      ) : (
        data && (
          <div className="flex flex-col gap-4">
            <p>
              Roles granted:{" "}
              {data.roles.length ? data.roles.join(", ") : "none"}.
            </p>
            {data.member_list.length === 0 ? (
              <p className="text-muted">Nobody is in this group yet.</p>
            ) : (
              <ul className="flex flex-col gap-1" aria-label="Members">
                {data.member_list.map((person) => (
                  <li key={person.id} className="flex items-center gap-2">
                    <span className="flex-1">{personLabel(person)}</span>
                    {person.status !== "active" && (
                      <StatusChip tone={PERSON_STATUS[person.status]?.tone}>
                        {PERSON_STATUS[person.status]?.label ?? person.status}
                      </StatusChip>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )
      )}
    </SheetContent>
  );
}
