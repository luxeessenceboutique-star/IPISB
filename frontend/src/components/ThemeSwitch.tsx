import { Sun, Moon } from "lucide-react";
import { useTheme } from "@/lib/theme";
import { useI18n } from "@/lib/i18n";

/** Bascule Mode clair / Mode sombre (mémorisée, synchronisée avec la barre latérale). */
export function ThemeSwitch({ compact = false }: { compact?: boolean }) {
  const { theme, setTheme } = useTheme();
  const { lang } = useI18n();
  const L = lang === "ar" ? { light: "الوضع الفاتح", dark: "الوضع الداكن" }
    : lang === "en" ? { light: "Light mode", dark: "Dark mode" }
    : { light: "Mode clair", dark: "Mode sombre" };
  return (
    <div role="radiogroup" aria-label={`${L.light} / ${L.dark}`} className={"theme-switch" + (compact ? " is-compact" : "")}>
      <button type="button" role="radio" aria-checked={theme === "light"} title={L.light}
        className={theme === "light" ? "on" : ""} onClick={() => setTheme("light")}>
        <Sun size={15} strokeWidth={1.9} />
      </button>
      <button type="button" role="radio" aria-checked={theme === "dark"} title={L.dark}
        className={theme === "dark" ? "on" : ""} onClick={() => setTheme("dark")}>
        <Moon size={15} strokeWidth={1.9} />
      </button>
    </div>
  );
}
