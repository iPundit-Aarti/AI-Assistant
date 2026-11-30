/*
 * Component gallery at /dev/ui (development only, task 2.3). Shows every component of
 * @lumen/shared in light and dark. Open with ?theme=dark for dark mode.
 * All names and data are fictional.
 */
import {
  Badge,
  Breadcrumbs,
  Button,
  Checkbox,
  Combobox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  FileDrop,
  Input,
  Label,
  PageHeader,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Progress,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
  Skeleton,
  StatusChip,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
  Toaster,
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
  VirtualTable,
  toast,
} from "@lumen/shared";
import {
  FolderOpen,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Settings,
  Trash2,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

const statuses = [
  { tone: "success", label: "Indexed" },
  { tone: "working", label: "Processing" },
  { tone: "warning", label: "Held for review" },
  { tone: "danger", label: "Failed" },
  { tone: "neutral", label: "Queued" },
] as const;

const documents = Array.from({ length: 10_000 }, (_, i) => ({
  id: i,
  name: `Policy document ${i + 1}.pdf`,
  source: ["HR file share", "Confluence: IT", "SharePoint: Finance"][
    i % 3
  ] as string,
  status: statuses[i % statuses.length] as (typeof statuses)[number],
}));

const owners = [
  { value: "hr", label: "HR team" },
  { value: "it", label: "IT team" },
  { value: "finance", label: "Finance team" },
  { value: "sales", label: "Sales team" },
];

function Section({ name, children }: { name: string; children: ReactNode }) {
  return (
    <section
      data-gallery={name}
      aria-labelledby={`gallery-${name}`}
      className="flex flex-col gap-3 rounded-card border border-border bg-surface-raised p-5"
    >
      <h2 id={`gallery-${name}`} className="text-heading font-semibold">
        {name}
      </h2>
      <div className="flex flex-wrap items-start gap-3">{children}</div>
    </section>
  );
}

export default function UiGallery() {
  const [dark, setDark] = useState(
    () => new URLSearchParams(location.search).get("theme") === "dark",
  );
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);

  return (
    <TooltipProvider>
      <main className="mx-auto flex max-w-5xl flex-col gap-5 p-6">
        <PageHeader
          title="UI components"
          description="Every component of the Lumen UI kit, with fictional data."
          breadcrumbs={
            <Breadcrumbs
              items={[
                { label: "Development", href: "/dev/ui" },
                { label: "UI components" },
              ]}
            />
          }
          actions={
            <div className="flex items-center gap-2">
              <Switch id="dark-mode" checked={dark} onCheckedChange={setDark} />
              <Label htmlFor="dark-mode">Dark mode</Label>
            </div>
          }
        />

        <Section name="Button">
          <Button>
            <Plus aria-hidden="true" />
            Add source
          </Button>
          <Button variant="secondary">Cancel</Button>
          <Button variant="ghost">Skip</Button>
          <Button variant="danger">Delete source</Button>
          <Button size="sm" variant="secondary">
            Small
          </Button>
          <Button loading>Saving</Button>
          <Button disabled>Disabled</Button>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon"
                variant="secondary"
                aria-label="Sync now"
                data-testid="open-tooltip"
              >
                <RefreshCw aria-hidden="true" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Sync now</TooltipContent>
          </Tooltip>
        </Section>

        <Section name="Input and Textarea">
          <div className="flex w-64 flex-col gap-1.5">
            <Label htmlFor="source-name">Source name</Label>
            <Input id="source-name" placeholder="For example: HR file share" />
          </div>
          <div className="flex w-64 flex-col gap-1.5">
            <Label htmlFor="source-url">Address</Label>
            <Input
              id="source-url"
              defaultValue="htp:/intranet"
              aria-invalid="true"
              aria-describedby="source-url-error"
            />
            <p id="source-url-error" className="text-small text-danger-text">
              Enter a full address, starting with https://
            </p>
          </div>
          <div className="flex w-full max-w-lg flex-col gap-1.5">
            <Label htmlFor="source-notes">Notes</Label>
            <Textarea
              id="source-notes"
              placeholder="Anything other admins should know"
            />
          </div>
        </Section>

        <Section name="Select and Combobox">
          <div className="flex w-56 flex-col gap-1.5">
            <Label htmlFor="pii-policy">Personal data</Label>
            <Select defaultValue="review">
              <SelectTrigger id="pii-policy" data-testid="open-select">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="review">Hold for review</SelectItem>
                <SelectItem value="redact">Redact and continue</SelectItem>
                <SelectItem value="allow">Allow</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="flex w-56 flex-col gap-1.5">
            <Label htmlFor="owner">Owner</Label>
            <Combobox
              id="owner"
              label="Owner"
              options={owners}
              placeholder="Choose a team"
            />
          </div>
        </Section>

        <Section name="Checkbox and Switch">
          <div className="flex items-center gap-2">
            <Checkbox id="confirm" defaultChecked />
            <Label htmlFor="confirm">
              I confirm this source has no personal data
            </Label>
          </div>
          <div className="flex items-center gap-2">
            <Switch id="hourly" defaultChecked />
            <Label htmlFor="hourly">Sync every hour</Label>
          </div>
          <div className="flex items-center gap-2">
            <Switch id="paused" />
            <Label htmlFor="paused">Pause syncing</Label>
          </div>
        </Section>

        <Section name="Dialog, Sheet, Popover and DropdownMenu">
          <Dialog>
            <DialogTrigger asChild>
              <Button variant="danger" data-testid="open-dialog">
                <Trash2 aria-hidden="true" />
                Delete source
              </Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Delete “HR file share”?</DialogTitle>
                <DialogDescription>
                  Its 1,240 documents are removed from search. You can add the
                  source again later.
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <Button variant="secondary">Cancel</Button>
                <Button variant="danger">Delete source</Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>

          <Sheet>
            <SheetTrigger asChild>
              <Button variant="secondary" data-testid="open-sheet">
                <Settings aria-hidden="true" />
                Source settings
              </Button>
            </SheetTrigger>
            <SheetContent>
              <SheetHeader>
                <SheetTitle>HR file share</SheetTitle>
                <SheetDescription>
                  Last synced 5 minutes ago. 1,240 documents.
                </SheetDescription>
              </SheetHeader>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="sheet-name">Source name</Label>
                <Input id="sheet-name" defaultValue="HR file share" />
              </div>
              <SheetFooter>
                <Button>Save changes</Button>
              </SheetFooter>
            </SheetContent>
          </Sheet>

          <Popover>
            <PopoverTrigger asChild>
              <Button variant="secondary" data-testid="open-popover">
                Filters
              </Button>
            </PopoverTrigger>
            <PopoverContent aria-label="Filters">
              <p className="mb-2 text-small font-medium">Show documents</p>
              <div className="flex items-center gap-2">
                <Checkbox id="filter-held" />
                <Label htmlFor="filter-held">Held for review</Label>
              </div>
            </PopoverContent>
          </Popover>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="secondary"
                size="icon"
                aria-label="More actions"
                data-testid="open-menu"
              >
                <MoreHorizontal aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuLabel>HR file share</DropdownMenuLabel>
              <DropdownMenuItem>
                <RefreshCw aria-hidden="true" />
                Sync now
              </DropdownMenuItem>
              <DropdownMenuItem>
                <Settings aria-hidden="true" />
                Settings
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem danger>
                <Trash2 aria-hidden="true" />
                Delete source
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </Section>

        <Section name="Tabs">
          <Tabs defaultValue="documents" className="w-full">
            <TabsList aria-label="Source views">
              <TabsTrigger value="documents">Documents</TabsTrigger>
              <TabsTrigger value="access">Access</TabsTrigger>
              <TabsTrigger value="history">Sync history</TabsTrigger>
            </TabsList>
            <TabsContent value="documents">
              1,240 documents, 3 held for review.
            </TabsContent>
            <TabsContent value="access">
              Visible to: HR team, Managers.
            </TabsContent>
            <TabsContent value="history">
              Last 30 syncs, all finished.
            </TabsContent>
          </Tabs>
        </Section>

        <Section name="Table">
          <VirtualTable
            caption="Documents (10,000 rows, only the visible ones are rendered)"
            className="w-full"
            height={280}
            rows={documents}
            rowKey={(row) => row.id}
            columns={[
              { key: "name", header: "Name", cell: (row) => row.name },
              {
                key: "source",
                header: "Source",
                cell: (row) => row.source,
                width: "30%",
              },
              {
                key: "status",
                header: "Status",
                width: "22%",
                cell: (row) => (
                  <StatusChip tone={row.status.tone}>
                    {row.status.label}
                  </StatusChip>
                ),
              },
            ]}
          />
        </Section>

        <Section name="Badge and StatusChip">
          <Badge>Draft</Badge>
          <Badge variant="accent">New</Badge>
          <Badge variant="outline">Confluence</Badge>
          {statuses.map((status) => (
            <StatusChip key={status.label} tone={status.tone}>
              {status.label}
            </StatusChip>
          ))}
          <StatusChip tone="info">Retrying in 40 s</StatusChip>
        </Section>

        <Section name="Toast">
          <Button
            variant="secondary"
            data-testid="open-toast"
            onClick={() =>
              toast("Source saved", {
                description: "The first sync starts in a minute.",
              })
            }
          >
            Show a message
          </Button>
          <Button
            variant="secondary"
            onClick={() =>
              toast.error("Sync failed", {
                description:
                  "Confluence asked us to slow down. Retrying in 40 s.",
              })
            }
          >
            Show an error
          </Button>
        </Section>

        <Section name="Progress and Skeleton">
          <Progress className="w-72" label="Indexing documents" value={40} />
          <Progress className="w-72" label="Reading 3 sources" value={null} />
          <div className="flex w-72 flex-col gap-2" aria-busy="true">
            <p className="text-small text-muted">Loading sources…</p>
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-2/3" />
          </div>
        </Section>

        <Section name="EmptyState and FileDrop">
          <EmptyState
            className="w-full"
            icon={<FolderOpen aria-hidden="true" />}
            title="No sources yet"
            description="Add a file share, website or Confluence space to start indexing documents."
            action={<Button>Add source</Button>}
          />
          <FileDrop
            className="w-full"
            onFiles={(files) => toast(`${files.length} file(s) chosen`)}
            hint="PDF, Word, PowerPoint or Excel, up to 100 MB each"
          />
        </Section>
      </main>
      <Toaster theme={dark ? "dark" : "light"} />
    </TooltipProvider>
  );
}
