// People: everyone with an account, their roles and groups; a panel per person with
// their memberships, the roles they hold through groups, and what their searches use.
import {
  Button,
  EmptyState,
  Input,
  Label,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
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
  api,
  call,
  toast,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";

import {
  PERSON_STATUS,
  type Person,
  peopleQuery,
  personLabel,
  personQuery,
  principalLabel,
  rolesQuery,
} from "../queries";

export function PeopleTab() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const people = useQuery(peopleQuery(q));
  const items = people.data?.items ?? [];

  return (
    <div className="flex flex-col gap-4 pt-4">
      <div className="flex max-w-sm flex-col gap-1">
        <Label htmlFor="people-search">Name or email</Label>
        <Input
          id="people-search"
          value={q}
          onChange={(event) => setQ(event.target.value)}
        />
      </div>
      {people.isPending ? (
        <Skeleton className="h-32" />
      ) : items.length === 0 ? (
        <EmptyState
          title={q ? "Nobody matches" : "No people yet"}
          description={
            q
              ? "Try part of a name or an email address."
              : "People appear here after they first sign in, or when an administrator is created."
          }
        />
      ) : (
        <>
          <p className="text-small text-muted">
            {people.data?.total === items.length
              ? `${items.length} ${items.length === 1 ? "person" : "people"}`
              : `Showing ${items.length} of ${people.data?.total} people. Search to narrow the list.`}
          </p>
          <Table aria-label="People">
            <TableHeader>
              <TableRow>
                <TableHead>Person</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Roles</TableHead>
                <TableHead>Groups</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((person) => (
                <PersonRow
                  key={person.id}
                  person={person}
                  onOpen={() => setOpen(person.id)}
                />
              ))}
            </TableBody>
          </Table>
        </>
      )}
      <Sheet
        open={open !== null}
        onOpenChange={(next) => !next && setOpen(null)}
      >
        {open && <PersonSheet userId={open} />}
      </Sheet>
    </div>
  );
}

function PersonRow({ person, onOpen }: { person: Person; onOpen: () => void }) {
  const status = PERSON_STATUS[person.status];
  return (
    <TableRow>
      <TableCell>
        <button
          type="button"
          onClick={onOpen}
          className="text-left font-medium text-accent-text underline-offset-2 hover:underline"
        >
          {person.display_name ?? person.email}
        </button>
        {person.display_name && (
          <div className="text-small text-muted">{person.email}</div>
        )}
        {person.is_admin && (
          <div className="text-small text-muted">Administrator</div>
        )}
      </TableCell>
      <TableCell>
        <StatusChip tone={status?.tone ?? "neutral"}>
          {status?.label ?? person.status}
        </StatusChip>
      </TableCell>
      <TableCell>{person.roles.join(", ") || "None"}</TableCell>
      <TableCell>{person.groups.join(", ") || "None"}</TableCell>
    </TableRow>
  );
}

function PersonSheet({ userId }: { userId: string }) {
  const person = useQuery(personQuery(userId));
  const roles = useQuery(rolesQuery);
  const queryClient = useQueryClient();
  const [roleId, setRoleId] = useState("");

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["people"] });
    void queryClient.invalidateQueries({ queryKey: ["roles"] });
  };
  const change = useMutation({
    mutationFn: ({ role, add }: { role: string; add: boolean }) => {
      const params = { path: { role_id: role, user_id: userId } };
      return add
        ? call(
            api.PUT("/api/admin/roles/{role_id}/members/{user_id}", { params }),
          )
        : call(
            api.DELETE("/api/admin/roles/{role_id}/members/{user_id}", {
              params,
            }),
          );
    },
    onSuccess: (_, { add }) => {
      toast.success(add ? "Role given." : "Role taken away.");
      setRoleId("");
      refresh();
    },
  });

  const data = person.data;
  const direct = (data?.memberships ?? []).filter((m) => m.kind === "role");
  const groups = (data?.memberships ?? []).filter((m) => m.kind !== "role");
  const available = (roles.data ?? []).filter(
    (role) => !direct.some((m) => m.id === role.id),
  );

  return (
    <SheetContent className="overflow-y-auto">
      <SheetHeader>
        <SheetTitle>{data ? personLabel(data) : "Person"}</SheetTitle>
        <SheetDescription>
          {data
            ? `${PERSON_STATUS[data.status]?.label ?? data.status}${data.is_admin ? " · Administrator" : ""}`
            : "Loading…"}
        </SheetDescription>
      </SheetHeader>
      {person.isPending ? (
        <Skeleton className="h-40" />
      ) : person.isError ? (
        <p role="alert" className="text-danger-text">
          This person could not be loaded: {person.error.message}
        </p>
      ) : (
        data && (
          <div className="flex flex-col gap-6">
            <section
              aria-labelledby="person-roles"
              className="flex flex-col gap-2"
            >
              <h3 id="person-roles" className="font-semibold">
                Roles given here
              </h3>
              {direct.length === 0 ? (
                <p className="text-muted">None.</p>
              ) : (
                <ul className="flex flex-col gap-1">
                  {direct.map((role) => (
                    <li key={role.id} className="flex items-center gap-2">
                      <span className="flex-1">
                        {role.display_name}{" "}
                        <span className="text-small text-muted">
                          ({role.key})
                        </span>
                      </span>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={change.isPending}
                        onClick={() =>
                          change.mutate({ role: role.id, add: false })
                        }
                      >
                        Take away {role.display_name}
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
              {available.length > 0 && (
                <form
                  className="flex flex-wrap items-end gap-2"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (roleId) change.mutate({ role: roleId, add: true });
                  }}
                >
                  <div className="flex min-w-48 flex-col gap-1">
                    <Label htmlFor="person-add-role">Give a role</Label>
                    <Select value={roleId} onValueChange={setRoleId}>
                      <SelectTrigger id="person-add-role">
                        <SelectValue placeholder="Choose a role" />
                      </SelectTrigger>
                      <SelectContent>
                        {available.map((role) => (
                          <SelectItem key={role.id} value={role.id}>
                            {role.display_name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={!roleId}
                    loading={change.isPending}
                  >
                    Give role
                  </Button>
                </form>
              )}
            </section>

            <section
              aria-labelledby="person-through"
              className="flex flex-col gap-2"
            >
              <h3 id="person-through" className="font-semibold">
                Roles through groups
              </h3>
              {data.roles_through_groups.length === 0 ? (
                <p className="text-muted">None.</p>
              ) : (
                <ul className="flex flex-col gap-1">
                  {data.roles_through_groups.map((item) => (
                    <li key={`${item.role_key}-${item.group_key}`}>
                      {item.role_name}, because they are in group{" "}
                      {item.group_name}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section
              aria-labelledby="person-groups"
              className="flex flex-col gap-2"
            >
              <h3 id="person-groups" className="font-semibold">
                Groups
              </h3>
              <p className="text-small text-muted">
                Groups come from the company sign-in and from sources, and
                change there.
              </p>
              {groups.length === 0 ? (
                <p className="text-muted">None.</p>
              ) : (
                <ul className="flex flex-col gap-1">
                  {groups.map((group) => (
                    <li key={group.id}>
                      {group.display_name}{" "}
                      <span className="text-small text-muted">
                        (
                        {group.kind === "source"
                          ? "source group"
                          : "sign-in group"}
                        )
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section
              aria-labelledby="person-access"
              className="flex flex-col gap-2"
            >
              <h3 id="person-access" className="font-semibold">
                What their searches use
              </h3>
              <p>
                {data.principals.length === 0
                  ? "Nothing: this account can't see any document."
                  : data.principals.map(principalLabel).join(", ")}
              </p>
              <Button asChild variant="secondary" className="self-start">
                <Link
                  to="/portal/people"
                  search={{ tab: "view-as", user: data.id }}
                >
                  View as this person
                </Link>
              </Button>
            </section>
          </div>
        )
      )}
    </SheetContent>
  );
}
