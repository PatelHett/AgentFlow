"use client";

import { useCallback, useEffect, useSyncExternalStore } from "react";

import {
  DARK_QUERY,
  applyTheme,
  osPrefersDark,
  readThemePreference,
  resolveTheme,
  writeThemePreference,
  type ResolvedTheme,
  type ThemePreference,
} from "./theme";

const PREFERENCE_EVENT = "agentflow-theme-change";
/** The choice made on this page when storage is blocked, so the switch still shows it. */
let unsavedChoice: ThemePreference | null = null;

function subscribePreference(onChange: () => void): () => void {
  // Another tab changing the theme fires `storage`; this tab fires its own event.
  window.addEventListener("storage", onChange);
  window.addEventListener(PREFERENCE_EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(PREFERENCE_EVENT, onChange);
  };
}

/**
 * The person's theme preference, kept in sync with the page: choosing one applies and remembers
 * it, and on System the page follows the OS while it is open. The initial theme is applied before
 * paint by THEME_INIT_SCRIPT, never here, so hydration cannot flash the wrong theme.
 */
export function useThemePreference(): [ThemePreference, (next: ThemePreference) => void] {
  const preference = useSyncExternalStore(
    subscribePreference,
    () => unsavedChoice ?? readThemePreference(),
    () => "system" as const,
  );

  useEffect(() => {
    if (preference !== "system") return;
    let media: MediaQueryList;
    try {
      media = window.matchMedia(DARK_QUERY);
    } catch {
      return;
    }
    const onChange = (event: { matches: boolean }) => {
      applyTheme(event.matches ? "dark" : "light");
    };
    media.addEventListener("change", onChange);
    return () => {
      media.removeEventListener("change", onChange);
    };
  }, [preference]);

  const choose = useCallback((next: ThemePreference) => {
    unsavedChoice = writeThemePreference(next) ? null : next;
    applyTheme(resolveTheme(next, osPrefersDark()));
    window.dispatchEvent(new Event(PREFERENCE_EVENT));
  }, []);

  return [preference, choose];
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => {
    observer.disconnect();
  };
}

const currentTheme = (): ResolvedTheme =>
  document.documentElement.classList.contains("dark") ? "dark" : "light";

/** The theme the page shows right now (for libraries that take a colour mode, e.g. React Flow). */
export function useResolvedTheme(): ResolvedTheme {
  return useSyncExternalStore(subscribe, currentTheme, () => "light");
}
