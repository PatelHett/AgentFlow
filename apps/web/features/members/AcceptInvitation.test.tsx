import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AcceptInvitation } from "./AcceptInvitation";
import { MembersApiError } from "./api";

describe("AcceptInvitation", () => {
  it("joins only when the person presses Accept, then links into the app", async () => {
    const accept = vi.fn().mockResolvedValue({ organization_id: "org", role: "editor" });
    render(<AcceptInvitation token="tok" accept={accept} />);

    expect(accept).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /accept invitation/i }));

    expect(accept).toHaveBeenCalledWith("tok");
    expect(await screen.findByRole("status")).toHaveTextContent(/joined.*as an editor/i);
    expect(screen.getByRole("link", { name: /go to workflows/i })).toHaveAttribute(
      "href",
      "/workflows",
    );
  });

  it("asks a signed-out visitor to sign in first", async () => {
    const accept = vi.fn().mockRejectedValue(new MembersApiError(401, "not authenticated"));
    render(<AcceptInvitation token="tok" accept={accept} />);

    await userEvent.click(screen.getByRole("button", { name: /accept invitation/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/sign in/i);
    expect(screen.getByRole("link", { name: /sign in/i })).toHaveAttribute("href", "/login");
  });

  it("explains an unusable invitation without saying why", async () => {
    const accept = vi.fn().mockRejectedValue(new MembersApiError(400, "invalid"));
    render(<AcceptInvitation token="tok" accept={accept} />);

    await userEvent.click(screen.getByRole("button", { name: /accept invitation/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/expired|used|different email/i);
  });

  it("says so when the link has no token", () => {
    render(<AcceptInvitation token="" accept={vi.fn()} />);

    expect(screen.getByRole("alert")).toHaveTextContent(/incomplete/i);
    expect(screen.queryByRole("button", { name: /accept/i })).not.toBeInTheDocument();
  });
});
