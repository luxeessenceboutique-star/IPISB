import { useEffect } from "react";
import { useNavigate } from "@tanstack/react-router";

/**
 * Recopie l'onglet actif dans l'URL (?tab=…) sans ajouter d'entrée
 * d'historique : après une actualisation (F5), la page rouvre le même
 * onglet au lieu de revenir au premier.
 */
export function useUrlTab(tab: string | undefined) {
  const navigate = useNavigate();
  useEffect(() => {
    if (!tab || typeof window === "undefined") return;
    if (new URLSearchParams(window.location.search).get("tab") === tab) return;
    navigate({
      to: ".",
      search: (prev: Record<string, unknown>) => ({ ...prev, tab }),
      replace: true,
    } as never);
  }, [tab, navigate]);
}
