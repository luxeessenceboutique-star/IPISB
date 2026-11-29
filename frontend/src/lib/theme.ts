import { useEffect, useState } from "react";

/** Thème clair / sombre — mémorisé (localStorage) et appliqué sur <html data-theme>. */
export type Theme = "light" | "dark";
const KEY = "ipisb-theme";

export function readTheme(): Theme {
  try {
    const v = localStorage.getItem(KEY);
    return v === "dark" ? "dark" : "light";
  } catch { return "light"; }
}

export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
  document.documentElement.style.colorScheme = t;
}

export function useTheme() {
  const [theme, setThemeState] = useState<Theme>(() => (typeof window === "undefined" ? "light" : readTheme()));
  useEffect(() => { applyTheme(theme); }, [theme]);
  // Plusieurs boutons (en-tête, barre latérale) : ils restent synchronisés.
  useEffect(() => {
    const on = (e: Event) => setThemeState((e as CustomEvent<Theme>).detail);
    window.addEventListener("ipisb:theme", on);
    return () => window.removeEventListener("ipisb:theme", on);
  }, []);
  function setTheme(t: Theme) {
    setThemeState(t);
    try { localStorage.setItem(KEY, t); } catch { /* stockage indisponible */ }
    window.dispatchEvent(new CustomEvent<Theme>("ipisb:theme", { detail: t }));
  }
  return { theme, setTheme, toggle: () => setTheme(theme === "dark" ? "light" : "dark") };
}

