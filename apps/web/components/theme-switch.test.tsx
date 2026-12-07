import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { THEME_STORAGE_KEY } from "@/lib/theme";
import { useResolvedTheme } from "@/lib/useTheme";

import { ThemeSwitch } from "./theme-switch";

type Listener = (event: { matches: boolean }) => void;

let osDark = false;
let listeners: Listener[] = [];

beforeEach(() => {
  osDark = false;
  listeners = [];
  document.documentElement.className = "";
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({
      get matches() {
        return osDark;
      },
      addEventListener: (_type: string, listener: Listener) => {
        listeners.push(listener);
      },
      removeEventListener: (_type: string, listener: Listener) => {
        listeners = listeners.filter((l) => l !== listener);
      },
    })),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const setOsDark = (value: boolean) => {
  osDark = value;
  act(() => {
    for (const listener of listeners) listener({ matches: value });
  });
};

describe("ThemeSwitch", () => {
  it("offers System, Light and Dark, with System chosen by default", () => {
    render(<ThemeSwitch />);
    const group = screen.getByRole("radiogroup", { name: "Theme" });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "System" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Light" })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: "Dark" })).not.toBeChecked();
  });

  it("shows the stored choice", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    render(<ThemeSwitch />);
    expect(screen.getByRole("radio", { name: "Dark" })).toBeChecked();
  });

  it("switches the page to Dark and back to Light, remembering the choice", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitch />);

    await user.click(screen.getByRole("radio", { name: "Dark" }));
    expect(document.documentElement).toHaveClass("dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    await user.click(screen.getByRole("radio", { name: "Light" }));
    expect(document.documentElement).not.toHaveClass("dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("on System, follows the OS while the page is open", async () => {
    const user = userEvent.setup();
    window.localStorage.setItem(THEME_STORAGE_KEY, "light");
    render(<ThemeSwitch />);
    await user.click(screen.getByRole("radio", { name: "System" }));
    expect(document.documentElement).not.toHaveClass("dark");

    setOsDark(true);
    expect(document.documentElement).toHaveClass("dark");
    setOsDark(false);
    expect(document.documentElement).not.toHaveClass("dark");
  });

  it("on Light, ignores the OS switching to dark", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitch />);
    await user.click(screen.getByRole("radio", { name: "Light" }));

    setOsDark(true);
    expect(document.documentElement).not.toHaveClass("dark");
  });
});

describe("useResolvedTheme", () => {
  it("reports the theme applied to the page, and updates when it changes", async () => {
    const { result } = renderHook(() => useResolvedTheme());
    expect(result.current).toBe("light");

    await act(async () => {
      document.documentElement.classList.add("dark");
      // MutationObserver callbacks run as a microtask.
      await Promise.resolve();
    });
    expect(result.current).toBe("dark");
  });
});
