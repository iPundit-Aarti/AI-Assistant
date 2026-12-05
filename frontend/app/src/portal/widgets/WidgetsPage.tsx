// The portal's Widget section (task 7.3, DESIGN §17.3 Widget): every widget with its
// sites, and "Add widget" (name and allowed sites; the signing secret is shown once).
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
  Label,
  PageHeader,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Textarea,
  api,
  call,
} from "@lumen/shared";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";

import { type Widget, widgetsQuery } from "../queries";
import { SecretShown } from "./SecretShown";

/** One site per line, blank lines dropped. */
export const siteLines = (text: string): string[] =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

export function WidgetsPage() {
  const widgets = useQuery(widgetsQuery);
  const [adding, setAdding] = useState(false);
  const addButton = <Button onClick={() => setAdding(true)}>Add widget</Button>;

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader
        title="Widget"
        description="The chat inside your other web apps: where it may appear, how it looks and what it says first."
        actions={addButton}
      />
      {widgets.isPending ? (
        <Skeleton className="h-32" />
      ) : widgets.isError ? (
        <p role="alert">Widgets could not be loaded. Refresh and try again.</p>
      ) : widgets.data.length === 0 ? (
        <EmptyState
          title="No widgets yet"
          description="Add a widget for each web app that should show the chat, with the sites it runs on."
          action={addButton}
        />
      ) : (
        <WidgetTable widgets={widgets.data} />
      )}
      <AddWidgetDialog open={adding} onOpenChange={setAdding} />
    </div>
  );
}

function WidgetTable({ widgets }: { widgets: Widget[] }) {
  return (
    <Table aria-label="Widgets">
      <TableHeader>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead>Allowed sites</TableHead>
          <TableHead>Who can chat</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {widgets.map((widget) => (
          <TableRow key={widget.id}>
            <TableCell>
              <Link
                to="/portal/widget/$widgetId"
                params={{ widgetId: widget.id }}
                className="font-medium text-accent-text underline-offset-2 hover:underline"
              >
                {widget.name}
              </Link>
            </TableCell>
            <TableCell>{widget.allowed_origins.join(", ")}</TableCell>
            <TableCell>
              {widget.allow_anonymous
                ? "Anyone (visitors see public documents only)"
                : "People the host app signs in"}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function AddWidgetDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [sites, setSites] = useState("");
  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/admin/widgets", {
          body: {
            name: name.trim(),
            allowed_origins: siteLines(sites),
            // Set on the widget's page after adding it.
            allow_anonymous: false,
            auto_create_users: false,
          },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["widgets"] }),
  });
  const made = create.data;

  function close(next: boolean) {
    if (next) return;
    onOpenChange(false);
    setName("");
    setSites("");
    create.reset();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        {made ? (
          <>
            <DialogHeader>
              <DialogTitle>Widget added</DialogTitle>
              <DialogDescription>
                Give the signing secret to the host app's developers, then set
                the look and greeting.
              </DialogDescription>
            </DialogHeader>
            <SecretShown secret={made.signing_secret} />
            <DialogFooter>
              <Button
                onClick={() => {
                  close(false);
                  void navigate({
                    to: "/portal/widget/$widgetId",
                    params: { widgetId: made.id },
                  });
                }}
              >
                I've stored it. Open the widget's settings
              </Button>
            </DialogFooter>
          </>
        ) : (
          <form className="flex flex-col gap-5" onSubmit={submit}>
            <DialogHeader>
              <DialogTitle>Add widget</DialogTitle>
              <DialogDescription>
                The chat appears only on the sites listed here.
              </DialogDescription>
            </DialogHeader>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="new-widget-name">Name</Label>
              <Input
                id="new-widget-name"
                value={name}
                maxLength={100}
                placeholder="Intranet"
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="new-widget-sites">Allowed sites</Label>
              <Textarea
                id="new-widget-sites"
                value={sites}
                placeholder="https://intranet.example.com"
                aria-describedby="new-widget-sites-help"
                onChange={(event) => setSites(event.target.value)}
              />
              <p id="new-widget-sites-help" className="text-small text-muted">
                One site address per line, like https://intranet.example.com (no
                path, no wildcard).
              </p>
            </div>
            {create.isError && (
              <p role="alert" className="text-danger-text">
                The widget could not be added: {create.error.message}
              </p>
            )}
            <DialogFooter>
              <Button
                type="submit"
                disabled={!name.trim() || siteLines(sites).length === 0}
                loading={create.isPending}
              >
                Add widget
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
