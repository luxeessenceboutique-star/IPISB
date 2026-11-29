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
  function setTheme(t: Theme) {
    setThemeState(t);
    try { localStorage.setItem(KEY, t); } catch { /* stockage indisponible */ }
  }
  return { theme, setTheme, toggle: () => setTheme(theme === "dark" ? "light" : "dark") };
}

/** Le mode sombre ne concerne que l'espace connecté (/dashboard) : la page de
 *  connexion garde son design clair. */
export function useDashboardTheme() {
  useEffect(() => {
    applyTheme(readTheme());
    return () => {
      delete document.documentElement.dataset.theme;
      document.documentElement.style.colorScheme = "";
    };
  }, []);
}
