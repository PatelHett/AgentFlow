import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Inbox } from "lucide-react";
import { describe, expect, it, vi } from "vitest";

import { Alert } from "./alert";
import { Badge, StatusPill } from "./badge";
import { Card, CardContent, CardHeader } from "./card";
import { EmptyState } from "./empty-state";
import { Page } from "./page";
import { PageHeader } from "./page-header";
import { Skeleton, SkeletonList } from "./skeleton";
import { Table, TBody, Td, Th, THead, Tr } from "./table";

describe("PageHeader", () => {
  it("renders the title as the page's only level-1 heading, with description and actions", () => {
    render(
      <PageHeader
        title="Workflows"
        description="Automations your team builds."
        actions={<button type="button">New workflow</button>}
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Workflows" })).toBeInTheDocument();
    expect(screen.getByText("Automations your team builds.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New workflow" })).toBeInTheDocument();
  });

  it("shows a back link when given one", () => {
    render(<PageHeader title="Agent" back={{ href: "/agents", label: "All agents" }} />);
    expect(screen.getByRole("link", { name: /All agents/ })).toHaveAttribute("href", "/agents");
  });
});

describe("Page", () => {
  it("is the page's main landmark", () => {
    render(<Page>content</Page>);
    expect(screen.getByRole("main")).toHaveTextContent("content");
  });
});

describe("Card", () => {
  it("renders a header with a level-2 title, description and actions above its content", () => {
    render(
      <Card aria-label="Providers">
        <CardHeader title="Providers" description="Who answers" actions={<button>Add</button>} />
        <CardContent>body</CardContent>
      </Card>,
    );
    const card = screen.getByRole("region", { name: "Providers" });
    expect(within(card).getByRole("heading", { level: 2, name: "Providers" })).toBeInTheDocument();
    expect(within(card).getByText("Who answers")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Add" })).toBeInTheDocument();
    expect(within(card).getByText("body")).toBeInTheDocument();
  });

  it("is a plain container without a label", () => {
    render(<Card>plain</Card>);
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getByText("plain")).toBeInTheDocument();
  });
});

describe("EmptyState", () => {
  it("shows the icon decoratively, the text and the primary action", async () => {
    const onClick = vi.fn();
    const { container } = render(
      <EmptyState
        icon={Inbox}
        title="Nothing here yet"
        description="Create your first one."
        action={
          <button type="button" onClick={onClick}>
            Create
          </button>
        }
      />,
    );
    expect(screen.getByText("Nothing here yet")).toBeInTheDocument();
    expect(screen.getByText("Create your first one.")).toBeInTheDocument();
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    // The title is not a heading: page headings stay unambiguous for assistive technology.
    expect(screen.queryByRole("heading")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(onClick).toHaveBeenCalledOnce();
  });
});

describe("Badge and StatusPill", () => {
  it("renders text with the tone's colours", () => {
    render(<Badge tone="success">Active</Badge>);
    expect(screen.getByText("Active").className).toMatch(/emerald/);
  });

  it("a StatusPill always carries a text label, never colour alone", () => {
    render(<StatusPill tone="danger">Failed</StatusPill>);
    const pill = screen.getByText("Failed").closest("span[data-tone]");
    expect(pill).toHaveAttribute("data-tone", "danger");
    expect(pill?.querySelector("[aria-hidden='true']")).not.toBeNull();
  });
});

describe("Table", () => {
  it("renders an accessible table with header and body rows", () => {
    render(
      <Table aria-label="People">
        <THead>
          <Tr>
            <Th>Name</Th>
          </Tr>
        </THead>
        <TBody>
          <Tr>
            <Td>Ada</Td>
          </Tr>
        </TBody>
      </Table>,
    );
    const table = screen.getByRole("table", { name: "People" });
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(within(table).getByRole("columnheader", { name: "Name" })).toBeInTheDocument();
    expect(within(table).getByRole("cell", { name: "Ada" })).toBeInTheDocument();
  });
});

describe("Skeleton", () => {
  it("is hidden from assistive technology", () => {
    const { container } = render(<Skeleton className="h-4" />);
    expect(container.firstChild).toHaveAttribute("aria-hidden", "true");
  });

  it("a SkeletonList announces loading once, with a label, and renders the placeholder rows", () => {
    const { container } = render(<SkeletonList rows={3} label="Loading workflows" />);
    const busy = container.querySelector("[aria-busy='true']");
    expect(busy).not.toBeNull();
    expect(screen.getByText("Loading workflows")).toHaveClass("sr-only");
    expect(container.querySelectorAll("[data-skeleton-row]")).toHaveLength(3);
    // Not a live status region: pages use role=status for their own messages.
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("Alert", () => {
  it("an error is announced, has a title, text and a next step", async () => {
    const retry = vi.fn();
    render(
      <Alert
        tone="danger"
        title="Workflows could not be loaded"
        action={
          <button type="button" onClick={retry}>
            Try again
          </button>
        }
      >
        Check your connection.
      </Alert>,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Workflows could not be loaded");
    expect(alert).toHaveTextContent("Check your connection.");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("a success or info message is a status, not an alert", () => {
    render(<Alert tone="success">Saved.</Alert>);
    expect(screen.getByRole("status")).toHaveTextContent("Saved.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("a note can opt out of any live role", () => {
    render(
      <Alert tone="info" role="note">
        Only admins can change this.
      </Alert>,
    );
    expect(screen.getByRole("note")).toHaveTextContent("Only admins can change this.");
  });
});
