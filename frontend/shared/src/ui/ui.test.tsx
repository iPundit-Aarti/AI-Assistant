import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";

import {
  Badge,
  Breadcrumbs,
  Button,
  Checkbox,
  Combobox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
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
  SheetTitle,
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
} from "./index";

function makeContainer(): HTMLElement {
  const container = document.createElement("div");
  container.dataset.testid = "portal-container";
  document.body.appendChild(container);
  return container;
}

// --- DESIGN §16.3: every portal-based component renders into the given container ----------

describe("portal components take a container", () => {
  it("Dialog", () => {
    const container = makeContainer();
    render(
      <Dialog open>
        <DialogContent container={container}>
          <DialogTitle>Delete source</DialogTitle>
          <DialogDescription>This removes its documents.</DialogDescription>
        </DialogContent>
      </Dialog>,
    );
    expect(within(container).getByText("Delete source")).toBeInTheDocument();
  });

  it("Sheet", () => {
    const container = makeContainer();
    render(
      <Sheet open>
        <SheetContent container={container}>
          <SheetTitle>Source details</SheetTitle>
          <SheetDescription>Settings for this source.</SheetDescription>
        </SheetContent>
      </Sheet>,
    );
    expect(within(container).getByText("Source details")).toBeInTheDocument();
  });

  it("Popover", () => {
    const container = makeContainer();
    render(
      <Popover open>
        <PopoverTrigger>Filters</PopoverTrigger>
        <PopoverContent container={container}>Filter options</PopoverContent>
      </Popover>,
    );
    expect(within(container).getByText("Filter options")).toBeInTheDocument();
  });

  it("Tooltip", () => {
    const container = makeContainer();
    render(
      <TooltipProvider>
        <Tooltip open>
          <TooltipTrigger>Info</TooltipTrigger>
          <TooltipContent container={container}>
            Last synced 5 minutes ago
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>,
    );
    expect(
      within(container).getAllByText("Last synced 5 minutes ago").length,
    ).toBeGreaterThan(0);
  });

  it("DropdownMenu", () => {
    const container = makeContainer();
    render(
      <DropdownMenu open>
        <DropdownMenuTrigger>Actions</DropdownMenuTrigger>
        <DropdownMenuContent container={container}>
          <DropdownMenuItem>Sync now</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>,
    );
    expect(within(container).getByText("Sync now")).toBeInTheDocument();
  });

  it("Select", () => {
    const container = makeContainer();
    render(
      <Select open defaultValue="review">
        <SelectTrigger aria-label="Personal data policy">
          <SelectValue />
        </SelectTrigger>
        <SelectContent container={container}>
          <SelectItem value="review">Hold for review</SelectItem>
          <SelectItem value="redact">Redact</SelectItem>
        </SelectContent>
      </Select>,
    );
    expect(
      within(container).getByRole("option", { name: "Redact" }),
    ).toBeInTheDocument();
  });

  it("Combobox", async () => {
    const container = makeContainer();
    render(
      <Combobox
        label="Owner"
        options={[
          { value: "hr", label: "HR team" },
          { value: "it", label: "IT team" },
        ]}
        container={container}
        defaultOpen
      />,
    );
    expect(within(container).getByText("IT team")).toBeInTheDocument();
  });
});

// --- Behaviour ----------------------------------------------------------------------------

describe("Button", () => {
  it("is a button and can be disabled", () => {
    render(<Button disabled>Save</Button>);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("keeps its words while loading (no spinner without words)", () => {
    render(<Button loading>Saving</Button>);
    const button = screen.getByRole("button", { name: "Saving" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
  });
});

describe("form controls", () => {
  it("Input and Textarea work with labels", async () => {
    render(
      <>
        <Label htmlFor="name">Name</Label>
        <Input id="name" />
        <Label htmlFor="notes">Notes</Label>
        <Textarea id="notes" />
      </>,
    );
    await userEvent.type(screen.getByLabelText("Name"), "Handbook");
    expect(screen.getByLabelText("Name")).toHaveValue("Handbook");
    expect(screen.getByLabelText("Notes").tagName).toBe("TEXTAREA");
  });

  it("Checkbox and Switch toggle from their labels", async () => {
    render(
      <>
        <Checkbox id="agree" />
        <Label htmlFor="agree">
          I confirm this source has no personal data
        </Label>
        <Switch id="sync" />
        <Label htmlFor="sync">Sync every hour</Label>
      </>,
    );
    await userEvent.click(
      screen.getByText("I confirm this source has no personal data"),
    );
    await userEvent.click(screen.getByText("Sync every hour"));
    expect(screen.getByRole("checkbox")).toBeChecked();
    expect(screen.getByRole("switch")).toBeChecked();
  });
});

describe("Tabs", () => {
  it("switch with the arrow keys", async () => {
    render(
      <Tabs defaultValue="a">
        <TabsList aria-label="Source views">
          <TabsTrigger value="a">Documents</TabsTrigger>
          <TabsTrigger value="b">Settings</TabsTrigger>
        </TabsList>
        <TabsContent value="a">Document list</TabsContent>
        <TabsContent value="b">Settings form</TabsContent>
      </Tabs>,
    );
    screen.getByRole("tab", { name: "Documents" }).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Settings" })).toHaveAttribute(
      "data-state",
      "active",
    );
  });
});

describe("VirtualTable", () => {
  it("renders only the visible rows of a long list", () => {
    // jsdom has no layout: give elements the size a browser would measure.
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(400);
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800);
    const rows = Array.from({ length: 10_000 }, (_, i) => ({
      id: i,
      name: `Document ${i}`,
    }));
    render(
      <VirtualTable
        caption="Documents"
        rows={rows}
        rowKey={(row) => row.id}
        columns={[{ key: "name", header: "Name", cell: (row) => row.name }]}
        height={400}
      />,
    );
    const rendered = screen.getAllByRole("row").length - 1; // minus the header row
    expect(rendered).toBeGreaterThan(0);
    expect(rendered).toBeLessThan(60);
    expect(screen.getByRole("table")).toHaveAttribute("aria-rowcount", "10001");
  });
});

describe("status and feedback", () => {
  it("StatusChip and Badge always show words, not only colour", () => {
    render(
      <>
        <StatusChip tone="danger">Failed</StatusChip>
        <Badge>Beta</Badge>
      </>,
    );
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Beta")).toBeInTheDocument();
  });

  it("Progress has a label and a value", () => {
    render(<Progress label="Indexing documents" value={40} />);
    const bar = screen.getByRole("progressbar", { name: "Indexing documents" });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    expect(screen.getByText("40%")).toBeInTheDocument();
  });

  it("Skeleton is hidden from screen readers", () => {
    const { container } = render(<Skeleton className="h-4 w-20" />);
    expect(container.firstChild).toHaveAttribute("aria-hidden", "true");
  });

  it("Toast shows its message", async () => {
    render(<Toaster />);
    act(() => {
      toast("Source saved");
    });
    expect(await screen.findByText("Source saved")).toBeInTheDocument();
  });

  it("EmptyState says what to do next", () => {
    render(
      <EmptyState
        title="No sources yet"
        description="Add a source to start indexing documents."
        action={<Button>Add source</Button>}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "No sources yet" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Add source" }),
    ).toBeInTheDocument();
  });
});

describe("FileDrop", () => {
  it("accepts dropped files and has a keyboard-reachable button", () => {
    const onFiles = vi.fn();
    render(
      <FileDrop onFiles={onFiles} hint="PDF, Word or Excel, up to 100 MB" />,
    );
    const file = new File(["x"], "policy.pdf", { type: "application/pdf" });
    fireEvent.drop(screen.getByTestId("file-drop"), {
      dataTransfer: { files: [file] },
    });
    expect(onFiles).toHaveBeenCalledWith([file]);
    expect(
      screen.getByRole("button", { name: "Choose files" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("PDF, Word or Excel, up to 100 MB"),
    ).toBeInTheDocument();
  });
});

describe("navigation", () => {
  it("Breadcrumbs mark the current page", () => {
    render(
      <Breadcrumbs
        items={[
          { label: "Sources", href: "/sources" },
          { label: "HR file share" },
        ]}
      />,
    );
    expect(
      screen.getByRole("navigation", { name: "Breadcrumb" }),
    ).toBeInTheDocument();
    expect(screen.getByText("HR file share")).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Sources" })).toHaveAttribute(
      "href",
      "/sources",
    );
  });

  it("PageHeader has one main heading and actions", () => {
    render(
      <PageHeader
        title="Sources"
        description="Where documents come from."
        actions={<Button>Add source</Button>}
      />,
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Sources" }),
    ).toBeInTheDocument();
  });
});

// --- 04-UX-CHECKLIST §1: only semantic tokens in components ---------------------------------

describe("styling rules", () => {
  it("components use no raw hex colours (only tokens.css defines colours)", () => {
    const folder = import.meta.dirname;
    const offenders = readdirSync(folder)
      .filter((name) => name.endsWith(".tsx") && !name.endsWith(".test.tsx"))
      .filter((name) =>
        /#[0-9a-fA-F]{3,8}\b/.test(readFileSync(join(folder, name), "utf-8")),
      );
    expect(offenders).toEqual([]);
  });
});
