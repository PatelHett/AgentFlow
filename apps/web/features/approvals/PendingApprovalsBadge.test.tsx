import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PendingApprovalsBadge, POLL_MS } from "./PendingApprovalsBadge";

describe("PendingApprovalsBadge", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const settle = async () => {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  };

  it("shows how many approvals wait, and polls every 30 seconds", async () => {
    const count = vi.fn().mockResolvedValueOnce(3).mockResolvedValueOnce(5);
    render(<PendingApprovalsBadge organizationId="org-1" count={count} />);
    await settle();

    expect(count).toHaveBeenCalledWith("org-1");
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("3 waiting")).toHaveClass("sr-only");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });

    expect(POLL_MS).toBe(30_000);
    expect(count).toHaveBeenCalledTimes(2);
    expect(screen.getByText("5")).toBeInTheDocument();
  });

  it("hides the count at zero", async () => {
    const { container } = render(
      <PendingApprovalsBadge organizationId="org-1" count={vi.fn().mockResolvedValue(0)} />,
    );
    await settle();
    expect(container).toBeEmptyDOMElement();
  });

  it("caps a large count", async () => {
    render(<PendingApprovalsBadge organizationId="org-1" count={vi.fn().mockResolvedValue(250)} />);
    await settle();
    expect(screen.getByText("99+")).toBeInTheDocument();
  });

  it("tolerates errors silently and keeps the last count", async () => {
    const count = vi.fn().mockResolvedValueOnce(2).mockRejectedValueOnce(new Error("offline"));
    render(<PendingApprovalsBadge organizationId="org-1" count={count} />);
    await settle();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("stops polling when it goes away", async () => {
    const count = vi.fn().mockResolvedValue(1);
    const { unmount } = render(<PendingApprovalsBadge organizationId="org-1" count={count} />);
    await settle();
    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    });
    expect(count).toHaveBeenCalledTimes(1);
  });
});
