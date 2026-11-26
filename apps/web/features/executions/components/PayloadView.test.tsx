import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { PayloadView } from "./PayloadView";

describe("PayloadView", () => {
  it("shows hostile text as literal text: no element, link, image or script is created", () => {
    const hostile = {
      html: "<script>window.__pwned = 1</script><img src=x onerror=alert(1)>",
      md: "**bold** [click](https://evil.example/x) ![i](https://evil.example/i.png)",
      url: "https://evil.example/path and mail@evil.example",
    };

    const { container } = render(<PayloadView label="Output" value={hostile} bytes={300} />);

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain(
      "<script>window.__pwned = 1</script>",
    );
    expect(container.querySelector("pre")?.textContent).toContain(
      "[click](https://evil.example/x)",
    );
    expect((window as unknown as Record<string, unknown>)["__pwned"]).toBeUndefined();
  });

  it("shows redacted markers as returned and says some values are hidden", () => {
    const { container } = render(
      <PayloadView label="Input" value={{ api_key: "[REDACTED]", q: "x" }} bytes={40} />,
    );

    expect(container.querySelector("pre")?.textContent).toContain('"api_key": "[REDACTED]"');
    expect(screen.getByText(/some values are hidden for security/i)).toBeInTheDocument();
  });

  it("an entirely hidden payload says so; a missing one is different from an empty object", () => {
    const hidden = render(<PayloadView label="Input" value={{ token: "[REDACTED]" }} bytes={20} />);
    expect(screen.getByText("Hidden for security")).toBeInTheDocument();
    hidden.unmount();

    const missing = render(<PayloadView label="Input" value={null} bytes={null} />);
    expect(screen.getByText("No data recorded")).toBeInTheDocument();
    missing.unmount();

    const empty = render(<PayloadView label="Input" value={{}} bytes={2} />);
    expect(empty.container.querySelector("pre")?.textContent).toBe("{}");
  });

  it("truncates an oversized payload with its total size and fetches the full content on demand", async () => {
    const preview = "é".repeat(30_000);
    const full = { text: "x".repeat(70_000) };
    const load = vi.fn(() => Promise.resolve(full));
    render(
      <PayloadView
        label="Output"
        value={null}
        preview={preview}
        bytes={1_258_291}
        onLoadFull={load}
      />,
    );

    expect(screen.getByText(/Truncated, 1\.2 MiB total/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show full content" }));

    await waitFor(() => {
      expect(screen.getByLabelText("Output").textContent).toContain("x".repeat(70_000));
    });
    expect(load).toHaveBeenCalledOnce();
  });

  it("a failed full-content fetch keeps the truncated view and offers Retry", async () => {
    const load = vi.fn(() => Promise.reject(new Error("boom")));
    render(
      <PayloadView
        label="Output"
        value={null}
        preview="first part"
        bytes={900_000}
        onLoadFull={load}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Show full content" }));

    expect(await screen.findByText("Could not load the full content")).toBeInTheDocument();
    expect(screen.getByLabelText("Output").textContent).toContain("first part");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("an inline payload over 64 KiB (as UTF-8 bytes) is cut too", () => {
    const value = { t: "é".repeat(40_000) };
    render(<PayloadView label="Output" value={value} bytes={80_020} />);

    expect(screen.getByText(/Truncated, 78\.1 KiB total/)).toBeInTheDocument();
    expect(
      new TextEncoder().encode(screen.getByLabelText("Output").textContent).length,
    ).toBeLessThanOrEqual(65536 + 8);
  });

  it("shows control and bidirectional characters escaped", () => {
    const value = { t: ["a", String.fromCharCode(0x202e), "b", String.fromCharCode(0)].join("") };
    render(<PayloadView label="Output" value={value} bytes={30} />);

    expect(screen.getByLabelText("Output").textContent).toContain("\\u202E");
    expect(screen.getByLabelText("Output").textContent).toContain("\\u0000");
  });
});
