import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  THEME_INIT_SCRIPT,
  THEME_STORAGE_KEY,
  applyTheme,
  readThemePreference,
  resolveTheme,
  writeThemePreference,
} from "./theme";

const throwingStorage = {
  getItem: () => {
    throw new Error("blocked");
  },
  setItem: () => {
    throw new Error("blocked");
  },
} as unknown as Storage;

const memoryStorage = (initial: Record<string, string> = {}) => {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => {
      values.set(key, value);
    },
    values,
  } as unknown as Storage & { values: Map<string, string> };
};

describe("theme preference", () => {
  it("defaults to System when nothing (or nonsense) is stored", () => {
    expect(readThemePreference(memoryStorage())).toBe("system");
    expect(readThemePreference(memoryStorage({ [THEME_STORAGE_KEY]: "purple" }))).toBe("system");
  });

  it("reads back what was written", () => {
    const storage = memoryStorage();
    writeThemePreference("dark", storage);
    expect(storage.values.get(THEME_STORAGE_KEY)).toBe("dark");
    expect(readThemePreference(storage)).toBe("dark");
  });

  it("survives storage that throws (private windows, blocked site data)", () => {
    expect(readThemePreference(throwingStorage)).toBe("system");
    expect(() => {
      writeThemePreference("light", throwingStorage);
    }).not.toThrow();
    expect(readThemePreference(null)).toBe("system");
  });
});

describe("resolveTheme", () => {
  it.each([
    ["light", false, "light"],
    ["light", true, "light"],
    ["dark", false, "dark"],
    ["dark", true, "dark"],
    ["system", false, "light"],
    ["system", true, "dark"],
  ] as const)("%s with OS dark=%s is %s", (preference, osDark, expected) => {
    expect(resolveTheme(preference, osDark)).toBe(expected);
  });
});

describe("applyTheme", () => {
  it("toggles the dark class and the native color scheme on the root element", () => {
    const root = document.createElement("html");
    applyTheme("dark", root);
    expect(root.classList.contains("dark")).toBe(true);
    expect(root.style.colorScheme).toBe("dark");
    applyTheme("light", root);
    expect(root.classList.contains("dark")).toBe(false);
    expect(root.style.colorScheme).toBe("light");
  });
});

describe("THEME_INIT_SCRIPT (runs before paint)", () => {
  let matches = false;
  beforeEach(() => {
    document.documentElement.className = "";
    document.documentElement.style.colorScheme = "";
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches })),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  const run = () => {
    // Runs the exact text the root layout inlines into <head>: the point of these tests.
    // eslint-disable-next-line @typescript-eslint/no-implied-eval, @typescript-eslint/no-unsafe-call
    new Function(THEME_INIT_SCRIPT)();
  };

  it("applies a stored Dark preference", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    run();
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("follows the OS when the preference is System", () => {
    matches = true;
    run();
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    matches = false;
    document.documentElement.className = "";
    run();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("a stored Light preference wins over a dark OS", () => {
    matches = true;
    window.localStorage.setItem(THEME_STORAGE_KEY, "light");
    run();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("never throws, even when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(run).not.toThrow();
  });
});
