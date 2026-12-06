/**
 * Espace employé — libre-service RH, sur le modèle de l'« Espace
 * collaborateur » de Wedy : accueil (solde, demandes récentes, formation),
 * mes congés, mes documents, mes demandes (documents à produire + besoins),
 * mes formations et mon profil. Tout passe par /api/portal, qui ne renvoie
 * que les données de l'utilisateur connecté ; chaque demande part en
 * validation chez l'admin / le QHSE.
 */
import { useCallback, useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { toast } from "sonner";
import {
  House, CalendarDays, FileText, Inbox, GraduationCap, UserRound, CalendarPlus, FilePlus2,
  Download, X, Plus, Info, Loader2, Phone, MapPin, Building2, BriefcaseBusiness, BadgeCheck, Send,
} from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useUrlTab } from "@/lib/useUrlTab";
import { useDeepLinkFocus } from "@/lib/deep-link";
import { SegTabs, EmptyHint } from "@/components/dashboard/ui";

type Tab = "home" | "leaves" | "documents" | "requests" | "training" | "profile";
const TABS: { key: Tab; label: string; icon: typeof House }[] = [
  { key: "home", label: "Accueil", icon: House },
  { key: "leaves", label: "Mes congés", icon: CalendarDays },
  { key: "requests", label: "Mes demandes", icon: Inbox },
  { key: "documents", label: "Mes documents", icon: FileText },
  { key: "training", label: "Formation", icon: GraduationCap },
  { key: "profile", label: "Mon profil", icon: UserRound },
];

type Employee = {
  id: string; full_name: string; matricule?: string | null; email?: string | null; phone?: string | null;
  position?: string | null; department?: string | null; status?: string | null; hire_date?: string | null;
  contract_type?: string | null; contract_start?: string | null; contract_end?: string | null;
  address?: string | null; city?: string | null; manager?: string | null; photo_url?: string | null;
};
type Me = { employee: Employee | null; document_categories: Record<string, string>; besoin_categories: Record<string, string> };
type Leave = { id: string; type: string; start_date: string; end_date: string; days: number; status: string; reason?: string | null; comment?: string | null; created_at?: string };
type Balance = { annual_total?: number; annual_used?: number; sick_total?: number; sick_used?: number } | null;
type Req = { id: string; kind: "document" | "besoin"; category: string; details?: string | null; status: string; hr_note?: string | null; file_name?: string | null; file_path?: string | null; created_at: string; handled_at?: string | null };
type Doc = { id: string; type?: string | null; filename: string; created_at: string };
type Training = { id: string; status: string; start_date?: string | null; end_date?: string | null; training_catalog?: { title?: string; category?: string; duration_hours?: number; provider?: string } | null };
type Holiday = { date: string; name: string };

const LEAVE_TYPES: Record<string, string> = {
  recovery: "Récupération / Compensatoire", sick: "Maladie", unpaid: "Congé sans solde",
  permission: "Permission / Absence autorisée", other: "Autre", unjustified_absence: "Absence injustifiée",
};
const STATUS: Record<string, { label: string; chip: string }> = {
  pending: { label: "En attente", chip: "chip-c chip-c-amber" },
  in_progress: { label: "En cours", chip: "chip-c chip-c-blue" },
  approved: { label: "Approuvée", chip: "chip-c chip-c-green" },
  done: { label: "Traitée", chip: "chip-c chip-c-green" },
  completed: { label: "Terminée", chip: "chip-c chip-c-green" },
  planned: { label: "Planifiée", chip: "chip-c chip-c-blue" },
  rejected: { label: "Refusée", chip: "chip-c chip-c-red" },
  cancelled: { label: "Annulée", chip: "chip-c" },
};
const fmtDate = (d?: string | null, opts: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" }) =>
  d ? new Date(`${d.slice(0, 10)}T00:00:00`).toLocaleDateString("fr-FR", opts) : "—";
const label: CSSProperties = { display: "block", fontSize: 11, fontWeight: 700, letterSpacing: ".08em", textTransform: "uppercase", color: "var(--pal-muted)", marginBottom: 6 };
const field: CSSProperties = { width: "100%", padding: "10px 12px", borderRadius: 10, border: "1px solid var(--pal-line)", background: "var(--pal-paper)", color: "var(--pal-ink)", font: "inherit", fontSize: 14, boxSizing: "border-box" };

function StatusChip({ s }: { s: string }) {
  const st = STATUS[s] ?? STATUS.pending;
  return <span className={st.chip} style={{ whiteSpace: "nowrap" }}>{st.label}</span>;
}

/** Jours ouvrés (lun.–sam., hors dimanche) entre deux dates incluses. */
function workingDays(a: string, b: string): number {
  if (!a || !b) return 0;
  const d1 = new Date(`${a}T00:00:00`), d2 = new Date(`${b}T00:00:00`);
  if (d2 < d1) return 0;
  let n = 0;
  for (const d = new Date(d1); d <= d2; d.setDate(d.getDate() + 1)) if (d.getDay() !== 0) n++;
  return n;
}

async function openSigned(path: string) {
  try {
    const r = await api.get(path, { cache: false });
    if (r?.signed_url) window.open(r.signed_url, "_blank", "noopener");
  } catch (e: any) { toast.error(e?.message ?? "Téléchargement impossible."); }
}

export function EmployeeSpace({ initialTab }: { initialTab?: string }) {
  const { user } = useAuth();
  const [tab, setTab] = useState<Tab>(() => (TABS.some(t => t.key === initialTab) ? (initialTab as Tab) : "home"));
  useUrlTab(tab);
  useEffect(() => { if (initialTab && TABS.some(t => t.key === initialTab)) setTab(initialTab as Tab); }, [initialTab]);

  const [me, setMe] = useState<Me | null>(null);
  const [leaves, setLeaves] = useState<Leave[]>([]);
  const [balance, setBalance] = useState<Balance>(null);
  const [reqs, setReqs] = useState<Req[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [training, setTraining] = useState<Training[]>([]);
  const [holidays, setHolidays] = useState<Holiday[]>([]);
  const [loading, setLoading] = useState(true);
  const [askLeave, setAskLeave] = useState(false);
  const [askReq, setAskReq] = useState<null | "document" | "besoin">(null);

  const load = useCallback(async () => {
    const opt = { cache: false };
    const safe = <T,>(p: Promise<T>, d: T) => p.catch(() => d);
    const [m, l, b, r, d, t, h] = await Promise.all([
      safe(api.get("/api/portal/me", opt), null),
      safe(api.get("/api/portal/me/leaves", opt), []),
      safe(api.get("/api/portal/me/balance", opt), null),
      safe(api.get("/api/portal/me/requests", opt), []),
      safe(api.get("/api/portal/me/documents", opt), []),
      safe(api.get("/api/portal/me/training", opt), []),
      safe(api.get("/api/portal/me/holidays", opt), []),
    ]);
    setMe(m); setLeaves(l ?? []); setBalance(b); setReqs(r ?? []); setDocs(d ?? []); setTraining(t ?? []); setHolidays(h ?? []);
    setLoading(false);
  }, []);
  useEffect(() => { load(); }, [load]);

  const emp = me?.employee ?? null;
  const first = (emp?.full_name || (user?.user_metadata?.full_name as string | undefined) || user?.email || "").split(" ")[0];
  const reqLabel = useCallback((r: Req) =>
    (r.kind === "document" ? me?.document_categories : me?.besoin_categories)?.[r.category] ?? r.category, [me]);

  return (
    <div className="es-wrap">
      <Hero first={first} emp={emp} onLeave={() => (emp ? setAskLeave(true) : toast.error("Votre fiche employé n'est pas encore liée à votre compte."))}
        onDoc={() => setAskReq("document")} onBesoin={() => setAskReq("besoin")} />

      {!loading && !emp && (
        <div className="es-banner anim-rise">
          <Info size={17} />
          <div><b>Votre compte n'est pas encore relié à une fiche employé.</b> Vos demandes de documents et besoins
            fonctionnent déjà ; pour les congés, le solde et vos documents RH, demandez à l'administration de lier
            votre compte (RH → Demandes → Comptes liés).</div>
        </div>
      )}

      <SegTabs items={TABS} value={tab} onChange={k => setTab(k)} label="Espace employé" />

      <div className="anim-fade" key={tab}>
        {loading ? (
          <div className="dash-card" style={{ padding: 40, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={22} /></div>
        ) : tab === "home" ? (
          <HomeTab emp={emp} balance={balance} leaves={leaves} reqs={reqs} training={training} holidays={holidays} reqLabel={reqLabel} go={setTab} />
        ) : tab === "leaves" ? (
          <LeavesTab emp={emp} balance={balance} leaves={leaves} onAsk={() => setAskLeave(true)} reload={load} />
        ) : tab === "requests" ? (
          <RequestsTab reqs={reqs} reqLabel={reqLabel} onAsk={setAskReq} reload={load} />
        ) : tab === "documents" ? (
          <DocumentsTab docs={docs} reqs={reqs.filter(r => r.kind === "document" && r.file_path)} reqLabel={reqLabel} onAsk={() => setAskReq("document")} />
        ) : tab === "training" ? (
          <TrainingTab training={training} onAsk={() => setAskReq("besoin")} />
        ) : (
          <ProfileTab emp={emp} onSaved={load} />
        )}
      </div>

      {askLeave && emp && <LeaveModal onClose={() => setAskLeave(false)} onDone={() => { setAskLeave(false); load(); setTab("leaves"); }} />}
      {askReq && me && (
        <RequestModal kind={askReq} cats={askReq === "document" ? me.document_categories : me.besoin_categories}
          onClose={() => setAskReq(null)} onDone={() => { setAskReq(null); load(); setTab("requests"); }} />
      )}
    </div>
  );
}

// ── Bandeau d'accueil ─────────────────────────────────────────────────────────

function Hero({ first, emp, onLeave, onDoc, onBesoin }: { first: string; emp: Employee | null; onLeave: () => void; onDoc: () => void; onBesoin: () => void }) {
  const today = new Date().toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric" }).toUpperCase();
  return (
    <section className="es-hero anim-rise">
      <div aria-hidden className="es-hero-glow" />
      <div className="es-hero-row">
        <div style={{ minWidth: 0 }}>
          <div className="es-hero-date">{today}{emp?.position ? ` · ${emp.position.toUpperCase()}` : ""}</div>
          <h1 className="es-hero-title">Bonjour, <em>{first || "à vous"}</em>.</h1>
          <p className="es-hero-sub">Votre espace RH : congés, documents, demandes et formations — au même endroit.</p>
        </div>
        <div className="es-hero-actions">
          <button type="button" className="es-btn es-btn-main" onClick={onLeave}><CalendarPlus size={16} />Demander un congé</button>
          <button type="button" className="es-btn" onClick={onDoc}><FilePlus2 size={16} />Demander un document</button>
          <button type="button" className="es-btn" onClick={onBesoin}><Send size={16} />Exprimer un besoin</button>
        </div>
      </div>
    </section>
  );
}

// ── Accueil ──────────────────────────────────────────────────────────────────

function BalanceRing({ balance }: { balance: Balance }) {
  const total = balance?.annual_total ?? 0, used = balance?.annual_used ?? 0;
  const avail = balance ? Math.max(0, total - used) : null;
  const frac = total ? Math.min(1, (avail ?? 0) / total) : 0;
  const R = 2 * Math.PI * 40;
  return (
    <span className="es-ring">
      <svg viewBox="0 0 96 96"><circle cx="48" cy="48" r="40" className="es-ring-trk" />
        <circle cx="48" cy="48" r="40" className="es-ring-val" style={{ strokeDasharray: `${(R * frac).toFixed(1)} ${R.toFixed(1)}` }} /></svg>
      <span className="es-ring-in"><b>{avail === null ? "—" : String(avail).replace(".", ",")}</b><small>jours</small></span>
    </span>
  );
}

function HomeTab({ emp, balance, leaves, reqs, training, holidays, reqLabel, go }: {
  emp: Employee | null; balance: Balance; leaves: Leave[]; reqs: Req[]; training: Training[]; holidays: Holiday[];
  reqLabel: (r: Req) => string; go: (t: Tab) => void;
}) {
  const recent = useMemo(() => [
    ...reqs.map(r => ({ id: "r" + r.id, kind: r.kind, title: reqLabel(r), status: r.status, at: r.created_at })),
    ...leaves.map(l => ({ id: "l" + l.id, kind: "leave" as const, title: `${LEAVE_TYPES[l.type] ?? "Congé"} · ${fmtDate(l.start_date, { day: "numeric", month: "short" })} → ${fmtDate(l.end_date, { day: "numeric", month: "short" })}`, status: l.status, at: l.created_at ?? l.start_date })),
  ].sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")).slice(0, 4), [reqs, leaves, reqLabel]);
  const pending = leaves.filter(l => l.status === "pending").length + reqs.filter(r => r.status === "pending" || r.status === "in_progress").length;
  const current = training.find(t => t.status === "in_progress") ?? training.find(t => t.status === "planned");
  const contractEnd = emp?.contract_end ? new Date(`${emp.contract_end.slice(0, 10)}T00:00:00`) : null;
  const daysLeft = contractEnd ? Math.round((contractEnd.getTime() - Date.now()) / 864e5) : null;
  const next = holidays[0];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {daysLeft !== null && daysLeft >= 0 && daysLeft <= 45 && (
        <div className="es-banner es-banner-warn anim-rise"><Info size={17} />
          <div><b>Votre {emp?.contract_type || "contrat"} se termine le {fmtDate(emp?.contract_end)}</b> (dans {daysLeft} j). Rapprochez-vous de l'administration.</div></div>
      )}
      <div className="es-grid">
        <button type="button" className="dash-card es-card es-card-link anim-rise" onClick={() => go("leaves")} style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <BalanceRing balance={balance} />
          <span style={{ textAlign: "start" }}>
            <span className="es-kicker">Solde de congés</span>
            <span className="es-card-title">Disponible maintenant</span>
            <span className="es-card-sub">{balance ? `${String(balance.annual_used ?? 0).replace(".", ",")} j pris sur ${String(balance.annual_total ?? 0).replace(".", ",")} j acquis` : emp ? "—" : "Fiche employé non liée"}</span>
          </span>
        </button>

        <div className="dash-card es-card anim-rise" style={{ animationDelay: ".05s" }}>
          <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Mes demandes récentes</span>
            <button type="button" className="es-link" onClick={() => go("requests")}>Tout voir</button></div>
          <div className="es-list">
            {!recent.length && <div className="es-empty">Aucune demande pour l'instant.</div>}
            {recent.map(r => (
              <div key={r.id} className="es-row">
                <span className={`es-ico es-ico-${r.kind}`}>{r.kind === "leave" ? <CalendarDays size={15} /> : r.kind === "document" ? <FileText size={15} /> : <Send size={15} />}</span>
                <span className="es-row-main"><b>{r.title}</b><small>{fmtDate(r.at)}</small></span>
                <StatusChip s={r.status} />
              </div>
            ))}
          </div>
          {pending > 0 && <div className="es-card-sub" style={{ marginTop: 10 }}>{pending} demande{pending > 1 ? "s" : ""} en attente de traitement.</div>}
        </div>

        <button type="button" className="es-card es-card-violet anim-rise" style={{ animationDelay: ".1s" }} onClick={() => go("training")}>
          <span className="es-kicker" style={{ color: "inherit", opacity: .85 }}><GraduationCap size={14} /> {current?.status === "in_progress" ? "Formation en cours" : "Prochaine formation"}</span>
          <span className="es-card-title" style={{ color: "inherit", fontSize: 19 }}>{current?.training_catalog?.title || "Aucune formation planifiée"}</span>
          <span style={{ fontSize: 13, opacity: .85 }}>{current ? [current.training_catalog?.provider, current.training_catalog?.duration_hours ? `${current.training_catalog.duration_hours} h` : "", current.start_date ? fmtDate(current.start_date) : ""].filter(Boolean).join(" · ") : "Besoin d'une formation ? Exprimez-le dans « Mes demandes »."}</span>
        </button>

        <div className="dash-card es-card anim-rise" style={{ animationDelay: ".15s" }}>
          <span className="es-kicker">Prochain jour férié</span>
          <span className="es-card-title">{next ? next.name : "—"}</span>
          <span className="es-card-sub">{next ? fmtDate(next.date, { weekday: "long", day: "numeric", month: "long" }) : "Aucun jour férié enregistré."}</span>
          {emp && (
            <div className="es-mini">
              <span><Building2 size={13} />{emp.department || "—"}</span>
              <span><BriefcaseBusiness size={13} />{emp.position || "—"}</span>
              {emp.manager && <span><UserRound size={13} />Responsable : {emp.manager}</span>}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Mes congés ───────────────────────────────────────────────────────────────

function LeavesTab({ emp, balance, leaves, onAsk, reload }: { emp: Employee | null; balance: Balance; leaves: Leave[]; onAsk: () => void; reload: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  async function cancel(l: Leave) {
    if (!confirm("Annuler cette demande de congé ?")) return;
    setBusy(l.id);
    try { await api.patch(`/api/portal/me/leaves/${l.id}/cancel`); toast.success("Demande annulée."); reload(); }
    catch (e: any) { toast.error(e?.message ?? "Annulation impossible."); }
    finally { setBusy(null); }
  }
  if (!emp) return <div className="dash-card"><EmptyHint icon={<CalendarDays size={26} />} text="Les congés seront disponibles dès que votre compte sera relié à votre fiche employé." /></div>;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="es-grid es-grid-3">
        <div className="dash-card es-card" style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <BalanceRing balance={balance} />
          <span><span className="es-kicker">Congé annuel</span><span className="es-card-title">Disponible</span>
            <span className="es-card-sub">{String(balance?.annual_total ?? 0).replace(".", ",")} j acquis · {String(balance?.annual_used ?? 0).replace(".", ",")} j pris</span></span>
        </div>
        <div className="dash-card es-card"><span className="es-kicker">Maladie</span><span className="es-big">{String(Math.max(0, (balance?.sick_total ?? 0) - (balance?.sick_used ?? 0))).replace(".", ",")} <small>j restants</small></span></div>
        <div className="dash-card es-card"><span className="es-kicker">En attente</span><span className="es-big">{leaves.filter(l => l.status === "pending").length} <small>demande(s)</small></span></div>
      </div>
      <div className="dash-card es-card">
        <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Historique de mes demandes</span>
          <button type="button" className="btn-c btn-c-primary" onClick={onAsk}><Plus size={15} />Nouvelle demande</button></div>
        {!leaves.length ? <EmptyHint icon={<CalendarDays size={24} />} text="Aucune demande de congé." /> : (
          <div className="es-list">
            {leaves.map(l => (
              <div key={l.id} className="es-row">
                <span className="es-ico es-ico-leave"><CalendarDays size={15} /></span>
                <span className="es-row-main"><b>{LEAVE_TYPES[l.type] ?? l.type} · {String(l.days).replace(".", ",")} j</b>
                  <small>Du {fmtDate(l.start_date)} au {fmtDate(l.end_date)}{l.reason ? ` — ${l.reason}` : ""}{l.comment ? ` · RH : ${l.comment}` : ""}</small></span>
                <StatusChip s={l.status} />
                {l.status === "pending" && (
                  <button type="button" className="btn-c btn-c-ghost es-sm" disabled={busy === l.id} onClick={() => cancel(l)}>Annuler</button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function LeaveModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const today = new Date().toISOString().slice(0, 10);
  const [f, setF] = useState({ type: "other", start_date: today, end_date: today, days: 1, reason: "" });
  const [touchedDays, setTouchedDays] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!touchedDays) setF(x => ({ ...x, days: workingDays(x.start_date, x.end_date) })); }, [f.start_date, f.end_date, touchedDays]);
  async function submit() {
    if (f.end_date < f.start_date) { toast.error("La date de fin doit suivre la date de début."); return; }
    if (!(f.days > 0)) { toast.error("Indiquez le nombre de jours."); return; }
    setBusy(true);
    try { await api.post("/api/portal/me/leaves", f); toast.success("Demande de congé envoyée — l'administration est notifiée."); onDone(); }
    catch (e: any) { toast.error(e?.message ?? "Envoi impossible."); }
    finally { setBusy(false); }
  }
  return (
    <Modal title="Demander un congé" onClose={onClose}>
      <label style={label}>Type</label>
      <select className="u-input" style={field} value={f.type} onChange={e => setF({ ...f, type: e.target.value })}>
        {Object.entries(LEAVE_TYPES).filter(([k]) => k !== "unjustified_absence").map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginTop: 12 }}>
        <div><label style={label}>Du</label><input type="date" className="u-input" style={field} value={f.start_date} onChange={e => setF({ ...f, start_date: e.target.value, end_date: e.target.value > f.end_date ? e.target.value : f.end_date })} /></div>
        <div><label style={label}>Au</label><input type="date" className="u-input" style={field} min={f.start_date} value={f.end_date} onChange={e => setF({ ...f, end_date: e.target.value })} /></div>
      </div>
      <label style={{ ...label, marginTop: 12 }}>Nombre de jours (par pas de 0,5)</label>
      <input type="number" min={0.5} step={0.5} className="u-input" style={field} value={f.days} onChange={e => { setTouchedDays(true); setF({ ...f, days: Number(e.target.value) }); }} />
      <label style={{ ...label, marginTop: 12 }}>Motif (facultatif)</label>
      <textarea className="u-input" style={{ ...field, minHeight: 80, resize: "vertical" }} value={f.reason} onChange={e => setF({ ...f, reason: e.target.value })} />
      <ModalActions busy={busy} onClose={onClose} onSubmit={submit} submitLabel="Envoyer la demande" />
    </Modal>
  );
}

// ── Mes demandes (documents + besoins) ───────────────────────────────────────

function RequestsTab({ reqs, reqLabel, onAsk, reload }: { reqs: Req[]; reqLabel: (r: Req) => string; onAsk: (k: "document" | "besoin") => void; reload: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const { focusId, clearFocus } = useDeepLinkFocus();
  useEffect(() => {
    if (!focusId) return;
    const el = document.getElementById(`req-${focusId}`);
    if (el) { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.classList.add("es-flash"); clearFocus(); }
  }, [focusId, reqs, clearFocus]);
  async function cancel(r: Req) {
    if (!confirm("Annuler cette demande ?")) return;
    setBusy(r.id);
    try { await api.patch(`/api/portal/me/requests/${r.id}/cancel`); toast.success("Demande annulée."); reload(); }
    catch (e: any) { toast.error(e?.message ?? "Annulation impossible."); }
    finally { setBusy(null); }
  }
  return (
    <div className="dash-card es-card">
      <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Mes demandes à l'administration</span>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn-c btn-c-soft" onClick={() => onAsk("document")}><FilePlus2 size={15} />Document</button>
          <button type="button" className="btn-c btn-c-primary" onClick={() => onAsk("besoin")}><Plus size={15} />Besoin</button>
        </div></div>
      {!reqs.length ? <EmptyHint icon={<Inbox size={24} />} text="Aucune demande. Demandez une attestation, un bulletin, du matériel, une formation…" /> : (
        <div className="es-list">
          {reqs.map(r => (
            <div key={r.id} id={`req-${r.id}`} className="es-row es-row-top">
              <span className={`es-ico es-ico-${r.kind}`}>{r.kind === "document" ? <FileText size={15} /> : <Send size={15} />}</span>
              <span className="es-row-main"><b>{reqLabel(r)}</b>
                <small>{r.kind === "document" ? "Document" : "Besoin"} · envoyée le {fmtDate(r.created_at)}{r.details ? ` — ${r.details}` : ""}</small>
                {r.hr_note && <small className="es-note">Réponse : {r.hr_note}</small>}</span>
              <StatusChip s={r.status} />
              {r.file_path && <button type="button" className="btn-c btn-c-soft es-sm" onClick={() => openSigned(`/api/portal/me/requests/${r.id}/file`)}><Download size={14} />Télécharger</button>}
              {r.status === "pending" && <button type="button" className="btn-c btn-c-ghost es-sm" disabled={busy === r.id} onClick={() => cancel(r)}>Annuler</button>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function RequestModal({ kind, cats, onClose, onDone }: { kind: "document" | "besoin"; cats: Record<string, string>; onClose: () => void; onDone: () => void }) {
  const keys = Object.keys(cats);
  const [category, setCategory] = useState(keys[0] ?? "");
  const [details, setDetails] = useState("");
  const [busy, setBusy] = useState(false);
  const needsDetails = category === "autre_document" || category === "autre";
  async function submit() {
    if (needsDetails && !details.trim()) { toast.error("Précisez votre demande."); return; }
    setBusy(true);
    try { await api.post("/api/portal/me/requests", { kind, category, details }); toast.success("Demande envoyée — l'administration est notifiée."); onDone(); }
    catch (e: any) { toast.error(e?.message ?? "Envoi impossible."); }
    finally { setBusy(false); }
  }
  return (
    <Modal title={kind === "document" ? "Demander un document" : "Exprimer un besoin"} onClose={onClose}>
      <label style={label}>{kind === "document" ? "Document souhaité" : "Type de besoin"}</label>
      <select className="u-input" style={field} value={category} onChange={e => setCategory(e.target.value)}>
        {keys.map(k => <option key={k} value={k}>{cats[k]}</option>)}
      </select>
      <label style={{ ...label, marginTop: 12 }}>{needsDetails ? "Précisions (obligatoire)" : "Précisions (facultatif)"}</label>
      <textarea className="u-input" style={{ ...field, minHeight: 100, resize: "vertical" }} value={details}
        placeholder={kind === "document" ? "Ex. pour un dossier bancaire, période concernée…" : "Ex. un ordinateur portable, une formation Excel…"}
        onChange={e => setDetails(e.target.value)} />
      <ModalActions busy={busy} onClose={onClose} onSubmit={submit} submitLabel="Envoyer" />
    </Modal>
  );
}

// ── Mes documents ────────────────────────────────────────────────────────────

function DocumentsTab({ docs, reqs, reqLabel, onAsk }: { docs: Doc[]; reqs: Req[]; reqLabel: (r: Req) => string; onAsk: () => void }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="dash-card es-card">
        <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Documents fournis par l'administration</span>
          <button type="button" className="btn-c btn-c-primary" onClick={onAsk}><FilePlus2 size={15} />Demander un document</button></div>
        {!reqs.length ? <EmptyHint icon={<BadgeCheck size={24} />} text="Les attestations et bulletins que vous demandez apparaîtront ici une fois prêts." /> : (
          <div className="es-list">{reqs.map(r => (
            <div key={r.id} className="es-row">
              <span className="es-ico es-ico-document"><BadgeCheck size={15} /></span>
              <span className="es-row-main"><b>{reqLabel(r)}</b><small>{r.file_name} · prêt le {fmtDate(r.handled_at ?? r.created_at)}</small></span>
              <button type="button" className="btn-c btn-c-soft es-sm" onClick={() => openSigned(`/api/portal/me/requests/${r.id}/file`)}><Download size={14} />Télécharger</button>
            </div>))}</div>
        )}
      </div>
      <div className="dash-card es-card">
        <span className="es-card-title">Mon dossier employé</span>
        {!docs.length ? <EmptyHint icon={<FileText size={24} />} text="Aucun document dans votre dossier." /> : (
          <div className="es-list">{docs.map(d => (
            <div key={d.id} className="es-row">
              <span className="es-ico es-ico-document"><FileText size={15} /></span>
              <span className="es-row-main"><b>{d.filename}</b><small>{d.type ? `${d.type} · ` : ""}ajouté le {fmtDate(d.created_at)}</small></span>
              <button type="button" className="btn-c btn-c-soft es-sm" onClick={() => openSigned(`/api/portal/me/documents/${d.id}/download`)}><Download size={14} />Ouvrir</button>
            </div>))}</div>
        )}
      </div>
    </div>
  );
}

// ── Formation ────────────────────────────────────────────────────────────────

function TrainingTab({ training, onAsk }: { training: Training[]; onAsk: () => void }) {
  return (
    <div className="dash-card es-card">
      <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Mes formations</span>
        <button type="button" className="btn-c btn-c-soft" onClick={onAsk}><Plus size={15} />Demander une formation</button></div>
      {!training.length ? <EmptyHint icon={<GraduationCap size={24} />} text="Aucune formation assignée pour l'instant." /> : (
        <div className="es-list">{training.map(t => (
          <div key={t.id} className="es-row">
            <span className="es-ico es-ico-training"><GraduationCap size={15} /></span>
            <span className="es-row-main"><b>{t.training_catalog?.title ?? "Formation"}</b>
              <small>{[t.training_catalog?.category, t.training_catalog?.duration_hours ? `${t.training_catalog.duration_hours} h` : "", t.start_date ? `du ${fmtDate(t.start_date)}` : "", t.end_date ? `au ${fmtDate(t.end_date)}` : ""].filter(Boolean).join(" · ")}</small></span>
            <StatusChip s={t.status} />
          </div>))}</div>
      )}
    </div>
  );
}

// ── Mon profil ───────────────────────────────────────────────────────────────

function ProfileTab({ emp, onSaved }: { emp: Employee | null; onSaved: () => void }) {
  const [f, setF] = useState({ phone: emp?.phone ?? "", address: emp?.address ?? "", city: emp?.city ?? "" });
  const [busy, setBusy] = useState(false);
  if (!emp) return <div className="dash-card"><EmptyHint icon={<UserRound size={26} />} text="Votre fiche employé n'est pas encore liée à votre compte." /></div>;
  async function save() {
    setBusy(true);
    try { await api.patch("/api/portal/me", f); toast.success("Coordonnées mises à jour — l'administration est informée."); onSaved(); }
    catch (e: any) { toast.error(e?.message ?? "Enregistrement impossible."); }
    finally { setBusy(false); }
  }
  const rows: [string, ReactNode][] = [
    ["Matricule", emp.matricule], ["Poste", emp.position], ["Département", emp.department], ["Responsable", emp.manager],
    ["Date d'embauche", fmtDate(emp.hire_date)], ["Contrat", emp.contract_type],
    ["Début de contrat", fmtDate(emp.contract_start)], ["Fin de contrat", emp.contract_end ? fmtDate(emp.contract_end) : "—"], ["E-mail", emp.email],
  ];
  return (
    <div className="es-grid es-grid-2">
      <div className="dash-card es-card">
        <span className="es-card-title">{emp.full_name}</span>
        <span className="es-card-sub" style={{ marginBottom: 12 }}>Informations tenues par l'administration — signalez une erreur via « Mes demandes ».</span>
        <dl className="es-dl">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v || "—"}</dd></div>)}</dl>
      </div>
      <div className="dash-card es-card">
        <span className="es-card-title">Mes coordonnées</span>
        <span className="es-card-sub" style={{ marginBottom: 12 }}>Vous pouvez les mettre à jour vous-même.</span>
        <label style={label}><Phone size={12} style={{ verticalAlign: -1 }} /> Téléphone</label>
        <input className="u-input" style={field} value={f.phone} onChange={e => setF({ ...f, phone: e.target.value })} />
        <label style={{ ...label, marginTop: 12 }}><MapPin size={12} style={{ verticalAlign: -1 }} /> Adresse</label>
        <input className="u-input" style={field} value={f.address} onChange={e => setF({ ...f, address: e.target.value })} />
        <label style={{ ...label, marginTop: 12 }}>Ville</label>
        <input className="u-input" style={field} value={f.city} onChange={e => setF({ ...f, city: e.target.value })} />
        <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 16 }}>
          <button type="button" className="btn-c btn-c-primary" disabled={busy} onClick={save}>{busy ? <Loader2 size={15} className="es-spin" /> : null}Enregistrer</button>
        </div>
      </div>
    </div>
  );
}

// ── Fenêtre modale ───────────────────────────────────────────────────────────

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="es-overlay anim-fade" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="dash-card es-modal anim-pop" role="dialog" aria-modal="true" aria-label={title}>
        <div className="es-card-head"><span className="es-card-title" style={{ margin: 0, fontSize: 20 }}>{title}</span>
          <button type="button" className="es-x" onClick={onClose} aria-label="Fermer"><X size={18} /></button></div>
        {children}
      </div>
    </div>
  );
}

function ModalActions({ busy, onClose, onSubmit, submitLabel }: { busy: boolean; onClose: () => void; onSubmit: () => void; submitLabel: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 18 }}>
      <button type="button" className="btn-c btn-c-ghost" onClick={onClose}>Annuler</button>
      <button type="button" className="btn-c btn-c-primary" disabled={busy} onClick={onSubmit}>{busy ? <Loader2 size={15} className="es-spin" /> : <Send size={15} />}{submitLabel}</button>
    </div>
  );
}
