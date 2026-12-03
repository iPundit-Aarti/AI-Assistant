// Roles: set in the portal. A role is held directly, or by everyone in a group it is
// granted to. Documents name roles in their access ("role:finance"), so a role's key
// never changes; its name can.
import {
  Button,
  Combobox,
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
  Label,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Skeleton,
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
import { useState } from "react";

import {
  type RoleDetail,
  groupsQuery,
  peopleQuery,
  personLabel,
  roleQuery,
  rolesQuery,
} from "../queries";

function useRefresh() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["roles"] });
    void queryClient.invalidateQueries({ queryKey: ["people"] });
    void queryClient.invalidateQueries({ queryKey: ["groups"] });
  };
}

export function RolesTab() {
  const roles = useQuery(rolesQuery);
  const [open, setOpen] = useState<string | null>(null);
  const items = roles.data ?? [];

  return (
    <div className="flex flex-col gap-6 pt-4">
      <AddRoleForm onAdded={setOpen} />
      {roles.isPending ? (
        <Skeleton className="h-32" />
      ) : items.length === 0 ? (
        <EmptyState
          title="No roles yet"
          description="Add a role such as Finance, then give it to people or to a sign-in group. Folder rules and documents can then be limited to it."
        />
      ) : (
        <Table aria-label="Roles">
          <TableHeader>
            <TableRow>
              <TableHead>Role</TableHead>
              <TableHead>Given directly</TableHead>
              <TableHead>Granted to groups</TableHead>
              <TableHead>People who have it</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((role) => (
              <TableRow key={role.id}>
                <TableCell>
                  <button
                    type="button"
                    onClick={() => setOpen(role.id)}
                    className="text-left font-medium text-accent-text underline-offset-2 hover:underline"
                  >
                    {role.display_name}
                  </button>
                  <div className="text-small text-muted">role:{role.key}</div>
                </TableCell>
                <TableCell>{role.members}</TableCell>
                <TableCell>
                  {role.granted_to.map((g) => g.display_name).join(", ") ||
                    "None"}
                </TableCell>
                <TableCell>{role.people}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <Sheet
        open={open !== null}
        onOpenChange={(next) => !next && setOpen(null)}
      >
        {open && <RoleSheet roleId={open} onDeleted={() => setOpen(null)} />}
      </Sheet>
    </div>
  );
}

function AddRoleForm({ onAdded }: { onAdded: (roleId: string) => void }) {
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const refresh = useRefresh();
  const add = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/roles", {
          body: { key: key.trim(), display_name: name.trim() || key.trim() },
        }),
      ),
    onSuccess: (role) => {
      toast.success(`Role ${role.display_name} added.`);
      setKey("");
      setName("");
      refresh();
      onAdded(role.id);
    },
  });
  return (
    <form
      aria-label="Add a role"
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (key.trim()) add.mutate();
      }}
    >
      <div className="flex flex-col gap-1">
        <Label htmlFor="role-key">Role key</Label>
        <Input
          id="role-key"
          value={key}
          onChange={(event) => setKey(event.target.value)}
          placeholder="finance"
          aria-describedby="role-key-help"
        />
      </div>
      <div className="flex flex-col gap-1">
        <Label htmlFor="role-name">Name</Label>
        <Input
          id="role-name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Finance team"
        />
      </div>
      <Button type="submit" disabled={!key.trim()} loading={add.isPending}>
        Add role
      </Button>
      <p id="role-key-help" className="w-full text-small text-muted">
        The key is used in folder rules and document access (role:finance). It
        can't be changed later. Letters, digits, dots, dashes and underscores.
      </p>
    </form>
  );
}

function RoleSheet({
  roleId,
  onDeleted,
}: {
  roleId: string;
  onDeleted: () => void;
}) {
  const role = useQuery(roleQuery(roleId));
  const data = role.data;
  return (
    <SheetContent className="overflow-y-auto">
      <SheetHeader>
        <SheetTitle>{data?.display_name ?? "Role"}</SheetTitle>
        <SheetDescription>
          {data
            ? `role:${data.key} · ${data.people} ${data.people === 1 ? "person has" : "people have"} it`
            : "Loading…"}
        </SheetDescription>
      </SheetHeader>
      {role.isPending ? (
        <Skeleton className="h-40" />
      ) : role.isError ? (
        <p role="alert" className="text-danger-text">
          This role could not be loaded: {role.error.message}
        </p>
      ) : (
        data && (
          <div className="flex flex-col gap-6">
            <RenameRole role={data} />
            <RoleMembers role={data} />
            <RoleGrants role={data} />
            <DeleteRole role={data} onDeleted={onDeleted} />
          </div>
        )
      )}
    </SheetContent>
  );
}

function RenameRole({ role }: { role: RoleDetail }) {
  const [name, setName] = useState(role.display_name);
  const refresh = useRefresh();
  const rename = useMutation({
    mutationFn: () =>
      call(
        api.PATCH("/api/admin/roles/{role_id}", {
          params: { path: { role_id: role.id } },
          body: { display_name: name.trim() },
        }),
      ),
    onSuccess: () => {
      toast.success("Name saved.");
      refresh();
    },
  });
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (name.trim()) rename.mutate();
      }}
    >
      <div className="flex flex-col gap-1">
        <Label htmlFor="role-rename">Name</Label>
        <Input
          id="role-rename"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <Button
        type="submit"
        variant="secondary"
        disabled={!name.trim() || name.trim() === role.display_name}
        loading={rename.isPending}
      >
        Save name
      </Button>
    </form>
  );
}

function RoleMembers({ role }: { role: RoleDetail }) {
  const people = useQuery(peopleQuery(""));
  const [userId, setUserId] = useState("");
  const refresh = useRefresh();
  const change = useMutation({
    mutationFn: ({ user, add }: { user: string; add: boolean }) => {
      const params = { path: { role_id: role.id, user_id: user } };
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
      setUserId("");
      refresh();
    },
  });
  const options = (people.data?.items ?? [])
    .filter((person) => !role.member_list.some((m) => m.id === person.id))
    .map((person) => ({ value: person.id, label: personLabel(person) }));

  return (
    <section aria-labelledby="role-members" className="flex flex-col gap-2">
      <h3 id="role-members" className="font-semibold">
        Given directly
      </h3>
      {role.member_list.length === 0 ? (
        <p className="text-muted">Nobody yet.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {role.member_list.map((person) => (
            <li key={person.id} className="flex items-center gap-2">
              <span className="flex-1">{personLabel(person)}</span>
              <Button
                size="sm"
                variant="secondary"
                disabled={change.isPending}
                onClick={() => change.mutate({ user: person.id, add: false })}
                aria-label={`Take the role away from ${personLabel(person)}`}
              >
                Take away
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (userId) change.mutate({ user: userId, add: true });
        }}
      >
        <div className="flex min-w-64 flex-col gap-1">
          <Label htmlFor="role-add-person">Give to a person</Label>
          <Combobox
            id="role-add-person"
            label="Person"
            options={options}
            value={userId}
            onValueChange={setUserId}
            placeholder="Choose a person"
            searchPlaceholder="Search people…"
          />
        </div>
        <Button
          type="submit"
          variant="secondary"
          disabled={!userId}
          loading={change.isPending}
        >
          Give role
        </Button>
      </form>
    </section>
  );
}

function RoleGrants({ role }: { role: RoleDetail }) {
  const groups = useQuery(groupsQuery);
  const [groupId, setGroupId] = useState("");
  const refresh = useRefresh();
  const change = useMutation({
    mutationFn: ({ group, add }: { group: string; add: boolean }) => {
      const params = { path: { role_id: role.id, group_id: group } };
      return add
        ? call(
            api.PUT("/api/admin/roles/{role_id}/grants/{group_id}", { params }),
          )
        : call(
            api.DELETE("/api/admin/roles/{role_id}/grants/{group_id}", {
              params,
            }),
          );
    },
    onSuccess: (_, { add }) => {
      toast.success(add ? "Role granted to the group." : "Grant removed.");
      setGroupId("");
      refresh();
    },
  });
  const options = (groups.data ?? [])
    .filter((group) => !role.granted_to.some((g) => g.id === group.id))
    .map((group) => ({
      value: group.id,
      label: `${group.display_name} (${group.kind === "source" ? "source group" : "sign-in group"})`,
    }));

  return (
    <section aria-labelledby="role-grants" className="flex flex-col gap-2">
      <h3 id="role-grants" className="font-semibold">
        Granted to groups
      </h3>
      <p className="text-small text-muted">
        Everyone in these groups has the role.
      </p>
      {role.granted_to.length === 0 ? (
        <p className="text-muted">No groups yet.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {role.granted_to.map((group) => (
            <li key={group.id} className="flex items-center gap-2">
              <span className="flex-1">{group.display_name}</span>
              <Button
                size="sm"
                variant="secondary"
                disabled={change.isPending}
                onClick={() => change.mutate({ group: group.id, add: false })}
                aria-label={`Remove the grant to ${group.display_name}`}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (groupId) change.mutate({ group: groupId, add: true });
        }}
      >
        <div className="flex min-w-64 flex-col gap-1">
          <Label htmlFor="role-add-group">Grant to a group</Label>
          <Combobox
            id="role-add-group"
            label="Group"
            options={options}
            value={groupId}
            onValueChange={setGroupId}
            placeholder="Choose a group"
            searchPlaceholder="Search groups…"
            emptyText="No group matches. Groups appear after people sign in."
          />
        </div>
        <Button
          type="submit"
          variant="secondary"
          disabled={!groupId}
          loading={change.isPending}
        >
          Grant role
        </Button>
      </form>
    </section>
  );
}

function DeleteRole({
  role,
  onDeleted,
}: {
  role: RoleDetail;
  onDeleted: () => void;
}) {
  const [open, setOpen] = useState(false);
  const refresh = useRefresh();
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/admin/roles/{role_id}", {
          params: { path: { role_id: role.id } },
        }),
      ),
    onSuccess: () => {
      toast.success(`Role ${role.display_name} deleted.`);
      setOpen(false);
      refresh();
      onDeleted();
    },
  });
  const members = role.member_list.length;
  const grants = role.granted_to.length;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        variant="danger"
        className="self-start"
        onClick={() => setOpen(true)}
      >
        Delete role…
      </Button>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete {role.display_name}?</DialogTitle>
          <DialogDescription>
            {members} {members === 1 ? "person loses" : "people lose"} the role
            given directly, and {grants} {grants === 1 ? "grant" : "grants"} to
            groups {grants === 1 ? "is" : "are"} removed. Documents and folder
            rules limited to role:{role.key} stay limited to it, so nobody can
            see them through this role any more. This can't be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary">Cancel</Button>
          </DialogClose>
          <Button
            variant="danger"
            loading={remove.isPending}
            onClick={() => remove.mutate()}
          >
            Delete role
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
