import { useState, type CSSProperties } from "react";
import { useRouter, useRouterState } from "@tanstack/react-router";
import { ChevronLeft, Search, Bell } from "lucide-react";
import { ThemeSwitch } from "@/components/ThemeSwitch";
import { Breadcrumbs } from "@/components/dashboard/Breadcrumbs";
import { CommandPalette } from "@/components/dashboard/CommandPalette";
import { useI18n } from "@/lib/i18n";

const PAL = {
  ink:      "var(--pal-ink)",
  muted:    "var(--pal-muted)",
  cream:    "var(--pal-cream)",
  paper:    "var(--pal-paper)",
  danger:   "oklch(64% 0.18 25)",
  pale:     "var(--pal-pale)",
  primaryDeep: "var(--pal-primary-deep)",
  line:     "var(--pal-line)",
  lineSoft: "var(--pal-line-soft)",
};

export function DashboardHeader({ unread }: { unread: number }) {
  const router = useRouter();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const { t } = useI18n();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const isHome = pathname === "/dashboard" || pathname === "/dashboard/";

  return (
    <>
      <header style={{
        position: "sticky", top: 0, zIndex: 20,
        display: "flex", alignItems: "center", gap: 12,
        padding: "14px clamp(16px, 3vw, 32px)",
        background: `color-mix(in oklab, ${PAL.paper} 78%, transparent)`,
        backdropFilter: "blur(14px) saturate(1.2)", WebkitBackdropFilter: "blur(14px) saturate(1.2)",
        borderBottom: `1px solid ${PAL.lineSoft}`,
      }}>
        <button
          type="button"
          onClick={() => router.history.back()}
          title="Retour"
          className="u-ghost"
          disabled={isHome}
          style={{
            flexShrink: 0, width: 36, height: 36, borderRadius: 11,
            border: `1px solid ${PAL.line}`, background: PAL.paper, cursor: isHome ? "default" : "pointer",
            display: "grid", placeItems: "center", color: PAL.ink,
            opacity: isHome ? .35 : 1, transition: "opacity .2s",
          }}
        ><ChevronLeft size={17} strokeWidth={1.8} /></button>

        <Breadcrumbs />

        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          className="u-ghost"
          style={{
            flexShrink: 0, display: "flex", alignItems: "center", gap: 9,
            padding: "9px 11px 9px 13px", borderRadius: 11,
            border: `1px solid ${PAL.line}`, background: PAL.paper, cursor: "pointer",
            fontSize: 13, color: PAL.muted, fontFamily: "inherit",
          }}
        >
          <Search size={15} strokeWidth={1.8} />
          <span className="hidden sm:inline">{t("dash.search")}</span>
          <span style={{ fontSize: 10.5, fontWeight: 800, padding: "2px 6px", borderRadius: 6, background: PAL.pale, color: PAL.primaryDeep }}>⌘ K</span>
        </button>

        <ThemeSwitch />

        <button
          type="button"
          onClick={() => window.dispatchEvent(new Event("ipisb:open-copilot"))}
          className="u-ghost hidden md:flex"
          style={{
            flexShrink: 0, alignItems: "center", gap: 9, height: 36, padding: "0 13px 0 5px", borderRadius: 11,
            border: `1px solid ${PAL.line}`, background: PAL.paper, cursor: "pointer",
            fontSize: 13, fontWeight: 700, color: PAL.ink, fontFamily: "inherit",
          }}
        >
          <span aria-hidden className="pc-orb" style={{ ["--orb" as string]: "26px" } as CSSProperties}>
            <i className="o-glow" /><i className="o-ring" /><i className="o-core" />
          </span>
          Copilote
        </button>

        <button
          type="button"
          onClick={() => router.navigate({ to: "/dashboard/notifications" })}
          title="Notifications"
          className="u-ghost"
          style={{
            position: "relative", flexShrink: 0, width: 36, height: 36, borderRadius: 11,
            border: `1px solid ${PAL.line}`, background: PAL.paper, cursor: "pointer",
            display: "grid", placeItems: "center", color: PAL.ink,
          }}
        >
          <Bell size={16} strokeWidth={1.8} />
          {unread > 0 && (
            <span style={{
              position: "absolute", top: -4, insetInlineEnd: -4,
              minWidth: 17, height: 17, padding: "0 4px", borderRadius: 999,
              background: PAL.danger, color: PAL.paper, fontSize: 9.5, fontWeight: 800,
              display: "grid", placeItems: "center", border: `2px solid ${PAL.cream}`,
            }}>{unread > 99 ? "99+" : unread}</span>
          )}
        </button>
      </header>

      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </>
  );
}

