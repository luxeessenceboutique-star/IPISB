import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState, useRef } from "react";
import { Wordmark } from "@/components/Wordmark";
import emblem from "@/assets/ipisb-emblem.png";
import { Eye, EyeOff } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { useAuth } from "@/lib/auth";
import { useBreakpoint } from "@/lib/useBreakpoint";
import { toast } from "sonner";
import { ThemeSwitch } from "@/components/ThemeSwitch";

const PAL = {
  ink:     "var(--pal-ink)",
  ink2:    "var(--pal-ink2)",
  text:    "var(--pal-text)",
  muted:   "var(--pal-muted)",
  primary: "var(--pal-primary)",
  mid:     "var(--pal-mid)",
  soft:    "var(--pal-soft)",
  pale:    "var(--pal-pale)",
  cream:   "var(--pal-cream)",
  paper:   "var(--pal-paper)",
  line:    "var(--pal-line)",
};
const serif = '"Plus Jakarta Sans", system-ui, sans-serif';
const sans  = '"Plus Jakarta Sans", system-ui, sans-serif';
const mono  = '"JetBrains Mono", ui-monospace, monospace';

export const Route = createFileRoute("/auth")({
  validateSearch: (_s: Record<string, unknown>) => ({}),
  component: AuthPage,
});

function Field({ label, type = "text", placeholder, value, onChange, testId, trailing }: {
  label: string; type?: string; placeholder?: string; value: string; onChange?: (v: string) => void; testId?: string; trailing?: React.ReactNode;
}) {
  return (
    <div style={{ marginBottom: "clamp(10px, 1.8vh, 16px)", position: "relative" }}>
      <label style={{ fontFamily: sans, fontSize: 11, fontWeight: 600, color: PAL.muted, letterSpacing: ".1em", textTransform: "uppercase" as const }}>{label}</label>
      <input
        type={type}
        placeholder={placeholder}
        value={value}
        onChange={e => onChange?.(e.target.value)}
        required
        className="u-input"
        data-testid={testId}
        style={{ marginTop: 6, width: "100%", padding: trailing ? "clamp(9px, 1.3vh, 12px) 48px clamp(9px, 1.3vh, 12px) 16px" : "clamp(9px, 1.3vh, 12px) 16px", background: PAL.paper, border: `1px solid ${PAL.line}`, borderRadius: 10, fontFamily: sans, fontSize: 14, color: PAL.ink, outline: "none", boxSizing: "border-box" as const }}
      />
      {trailing ? <div style={{ position: "absolute", insetInlineEnd: 4, bottom: 2 }}>{trailing}</div> : null}
    </div>
  );
}

const LANG_LABELS: Record<string, string> = { fr: "FR", en: "EN", ar: "ع" };

// Registre des 7 services couverts par l'espace Admin — panneau gauche de
// connexion. Données structurées (libellé + repère), pas de simples chaînes
// i18n plates, donc gérées ici plutôt que noyées dans i18n.tsx.
const SERVICES: Record<string, { label: string; tag: string }[]> = {
  fr: [
    { label: "Comptabilité", tag: "Exercice 2026" },
    { label: "Communication", tag: "Diffusions" },
    { label: "Réunions & comités", tag: "Convocations" },
    { label: "Documents", tag: "Archives" },
    { label: "Ressources humaines", tag: "Personnel" },
    { label: "Utilisateurs & rôles", tag: "Habilitations" },
    { label: "Tableau de bord", tag: "Synthèse" },
  ],
  en: [
    { label: "Accounting", tag: "FY 2026" },
    { label: "Communication", tag: "Broadcasts" },
    { label: "Meetings & committees", tag: "Notices" },
    { label: "Documents", tag: "Archives" },
    { label: "Human resources", tag: "Staff" },
    { label: "Users & roles", tag: "Permissions" },
    { label: "Dashboard", tag: "Summary" },
  ],
  ar: [
    { label: "المحاسبة", tag: "السنة المالية 2026" },
    { label: "التواصل", tag: "المنشورات" },
    { label: "الاجتماعات واللجان", tag: "الاستدعاءات" },
    { label: "الوثائق", tag: "الأرشيف" },
    { label: "الموارد البشرية", tag: "المستخدمون" },
    { label: "المستخدمون والأدوار", tag: "الصلاحيات" },
    { label: "لوحة القيادة", tag: "التلخيص" },
  ],
};

function AuthPage() {
  const { lang, setLang, t } = useI18n();
  const { isMobile } = useBreakpoint();
  const { user, signIn } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [showPw, setShowPw] = useState(false);

  // Retour sur la page demandée avant la redirection vers la connexion.
  const wentAfterLogin = useRef(false);
  function goAfterLogin() {
    if (wentAfterLogin.current) return;
    wentAfterLogin.current = true;
    let target = "/dashboard";
    try {
      const saved = sessionStorage.getItem("ipisb-after-login");
      sessionStorage.removeItem("ipisb-after-login");
      if (saved && saved.startsWith("/dashboard")) target = saved;
    } catch { /* ignore */ }
    navigate({ href: target });
  }

  useEffect(() => { if (user) goAfterLogin(); }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await signIn(email, password);
      goAfterLogin();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("auth.error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div dir="ltr" style={{
      // Bureau : la page tient dans l'écran, sans défilement.
      ...(isMobile ? { minHeight: "100vh" } : { height: "100vh", overflow: "hidden" }), background: PAL.cream,
      display: "grid",
      gridTemplateColumns: isMobile ? "1fr" : "1fr 1fr",
    }}>

      {/* Left panel — hidden on mobile */}
      <div className="auth-side" style={{ background: PAL.ink, padding: "clamp(20px, 4.5vh, 48px) 52px", position: "relative", display: isMobile ? "none" : "flex", flexDirection: "column", justifyContent: "space-between", overflow: "hidden" }}>
        {/* Lueurs douces + trame de points (décor) */}
        <div aria-hidden className="auth-dots" />
        <div aria-hidden className="auth-glow-a" />
        <div aria-hidden className="auth-glow-b" />

        {/* Top row: wordmark + stamp badge */}
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", position: "relative", zIndex: 1 }}>
          <Wordmark size={40} dark />
          <div style={{
            transform: "rotate(5deg)", border: `1px dashed ${PAL.mid}`, borderRadius: 6,
            padding: "10px 16px", textAlign: "center" as const, minWidth: 116,
          }}>
            <div style={{ fontFamily: sans, fontSize: 8.5, fontWeight: 700, color: PAL.mid, letterSpacing: ".14em", textTransform: "uppercase" as const }}>
              {t("auth.stamp_label")}
            </div>
            <div style={{ fontFamily: serif, fontSize: 17, fontStyle: "italic", color: PAL.paper, lineHeight: 1.15 }}>
              {t("auth.stamp_word")}
            </div>
            <div style={{ fontFamily: mono, fontSize: 8, color: PAL.mid, marginTop: 3, letterSpacing: ".04em" }}>
              {t("auth.stamp_ref")}
            </div>
          </div>
        </div>

        {/* Middle: eyebrow + heading + body + service register */}
        <div style={{ position: "relative", zIndex: 1 }}>
          <div style={{ fontFamily: mono, fontSize: 11, color: PAL.mid, letterSpacing: ".14em", textTransform: "uppercase" as const, fontWeight: 600, marginBottom: "clamp(8px, 1.6vh, 16px)" }}>
            {t("auth.side_eyebrow")}
          </div>
          <h2 className="page-title" style={{ fontFamily: serif, fontSize: "clamp(28px, 4.2vh, 40px)", fontWeight: 800, color: PAL.paper, lineHeight: 1.08, letterSpacing: "-.03em", maxWidth: 460 }}>
            {t("auth.side_h2a")}{" "}
            <span style={{ color: PAL.soft }}>{t("auth.side_h2b")}</span>
          </h2>
          <p style={{ fontFamily: sans, fontSize: 13.5, color: "oklch(78% .03 180)", marginTop: "clamp(8px, 1.6vh, 16px)", maxWidth: 420, lineHeight: 1.6 }}>
            {t("auth.platform_sub")}
          </p>

          {/* Médaillon : emblème officiel, les 7 services en orbite */}
          <div aria-hidden className="auth-stage">
            <span className="auth-ring r2" />
            <span className="auth-ring r1" />
            <span className="auth-arc" />
            <span className="auth-halo" />
            <span className="auth-halo h2" />
            <span className="auth-medal"><img src={emblem} alt="" /></span>
            <span className="auth-orbit">
              {(SERVICES[lang] ?? SERVICES.fr).map((sv, i, all) => {
                const a = (360 / all.length) * i;
                return (
                  <span key={i} className="auth-slot" style={{ transform: `rotate(${a}deg) translateY(-210px) rotate(${-a}deg)` }}>
                    {/* Contre-rotation pilotée par le même angle (--orb) que l'orbite :
                        les étiquettes restent toujours droites. */}
                    <span className="auth-counter">
                      <span className="auth-svc"><b>{sv.label}</b><em>{sv.tag}</em></span>
                    </span>
                  </span>
                );
              })}
            </span>
          </div>
        </div>

        {/* Bottom row */}
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", position: "relative", zIndex: 1 }}>
          <div style={{ display: "flex", gap: 20, fontFamily: mono, fontSize: 11, color: PAL.mid, letterSpacing: ".08em", textTransform: "uppercase" as const }}>
            <span>El Jadida</span><span>·</span><span>Maroc · Morocco</span>
          </div>
          <div style={{ fontFamily: mono, fontSize: 11, color: PAL.mid, letterSpacing: ".05em", textTransform: "uppercase" as const }}>
            {t("auth.academic_year")}
          </div>
        </div>
      </div>

      {/* Right panel */}
      <div style={{ padding: isMobile ? "40px 24px" : "clamp(14px, 3vh, 60px) 56px", display: "flex", flexDirection: "column", justifyContent: "center", minHeight: 0, overflowY: "auto" }}>
        {/* Top-right lang switcher (visible on mobile / when dark panel is hidden) */}
        <div style={{ display: "flex", gap: 6, justifyContent: "flex-end", alignItems: "center", marginBottom: "clamp(8px, 2vh, 24px)" }}>
          <ThemeSwitch compact />
          <span aria-hidden style={{ width: 1, height: 20, background: PAL.line, margin: "0 4px" }} />
          {(["fr", "en", "ar"] as const).map(l => (
            <button key={l} type="button" onClick={() => setLang(l)} style={{
              fontFamily: sans, fontSize: 12, fontWeight: 700,
              padding: "5px 10px", borderRadius: 8, border: `1px solid ${PAL.line}`,
              background: lang === l ? PAL.ink : "transparent",
              color: lang === l ? PAL.paper : PAL.muted,
              cursor: "pointer", lineHeight: 1,
              transition: "background .2s, color .2s, border-color .2s",
            }}>
              {LANG_LABELS[l]}
            </button>
          ))}
        </div>
        <div className="anim-rise dash-card" style={{ maxWidth: 460, margin: "0 auto", width: "100%", padding: isMobile ? "28px 22px" : "clamp(18px, 3.4vh, 36px) 34px", boxShadow: "var(--shadow-pop)" }}>

          <div style={{ fontFamily: mono, fontSize: 11, color: PAL.primary, letterSpacing: ".14em", textTransform: "uppercase" as const, fontWeight: 600 }}>
            {t("auth.eyebrow")}
          </div>
          <span style={{ width: "clamp(40px, 5.6vh, 56px)", height: "clamp(40px, 5.6vh, 56px)", borderRadius: 14, display: "grid", placeItems: "center", background: PAL.pale, boxShadow: `inset 0 0 0 1px ${PAL.line}`, marginTop: "clamp(8px, 1.8vh, 18px)" }}>
            <img src={emblem} alt="" style={{ width: "70%", height: "auto" }} />
          </span>
          <h1 className="page-title" style={{ fontFamily: serif, fontSize: "clamp(26px, 4.2vh, 40px)", fontWeight: 800, color: PAL.ink, margin: "clamp(8px, 1.6vh, 16px) 0 clamp(12px, 2.6vh, 28px)", letterSpacing: "-.03em", lineHeight: 1.08 }}>
            {t("auth.login_ta")}{" "}
            <span style={{ color: PAL.primary }}>
              {t("auth.login_tb")}
            </span>
          </h1>

          <form onSubmit={handleSubmit}>
            <Field label={t("auth.email")} type="email" value={email} onChange={setEmail} placeholder="prenom.nom@ipisb.ma" testId="auth-email" />
            <Field label={t("auth.password")} type={showPw ? "text" : "password"} value={password} onChange={setPassword} placeholder="••••••••" testId="auth-password"
              trailing={
                <button type="button" onClick={() => setShowPw(v => !v)} aria-label={showPw ? "Masquer le mot de passe" : "Afficher le mot de passe"} aria-pressed={showPw}
                  className="u-ghost" style={{ width: 40, height: 40, borderRadius: 8, border: 0, background: "transparent", color: PAL.muted, cursor: "pointer", display: "grid", placeItems: "center" }}>
                  {showPw ? <EyeOff size={17} strokeWidth={1.8} /> : <Eye size={17} strokeWidth={1.8} />}
                </button>
              } />

            <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", marginTop: 8 }}>
              <a href="#" style={{ fontFamily: sans, fontSize: 12, color: PAL.primary, fontWeight: 600 }}>{t("auth.forgot")}</a>
            </div>

            <button type="submit" disabled={busy} data-testid="auth-submit" className="btn-c btn-c-green" style={{
              fontSize: 14.5, padding: "clamp(11px, 1.6vh, 15px) 0", borderRadius: 10, cursor: busy ? "wait" : "pointer",
              width: "100%", marginTop: "clamp(12px, 2.2vh, 24px)", opacity: busy ? 0.85 : 1,
            }}>
              {busy ? <span className="auth-spin" aria-hidden /> : null}
              {t("auth.btn_login")}
            </button>
          </form>

          <div style={{ display: "flex", alignItems: "center", gap: 16, margin: "clamp(12px, 2.4vh, 28px) 0", fontFamily: sans, fontSize: 11, color: PAL.muted, textTransform: "uppercase" as const, letterSpacing: ".14em" }}>
            <div style={{ flex: 1, height: 1, background: PAL.line }}></div>
            {t("auth.or")}
            <div style={{ flex: 1, height: 1, background: PAL.line }}></div>
          </div>

          <button className="u-ghost" style={{ background: "transparent", color: PAL.ink, border: `1px solid ${PAL.line}`, fontFamily: sans, fontSize: 14, fontWeight: 600, padding: "clamp(10px, 1.4vh, 13px) 0", borderRadius: 10, cursor: "pointer", width: "100%" }}>
            {t("auth.sso")}
          </button>

          <p style={{ fontFamily: mono, fontSize: 10.5, color: PAL.muted, letterSpacing: ".06em", textTransform: "uppercase" as const, textAlign: "center" as const, marginTop: "clamp(10px, 2.2vh, 28px)" }}>
            {t("auth.footer_note")}
          </p>

        </div>
      </div>
    </div>
  );
}
