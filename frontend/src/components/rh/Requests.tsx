/**
 * RH → Demandes : boîte de réception des demandes de l'Espace employé
 * (documents à produire, autres besoins), traitée par l'admin et le QHSE —
 * plus « Comptes liés » : relier chaque fiche employé au compte utilisateur
 * de la personne, pour qu'elle retrouve ses congés et documents.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { FileText, Send, Upload, Download, Check, X, Clock, Link2, Inbox, Loader2, Search } from "lucide-react";
import { api } from "@/lib/api";
import { useDeepLinkFocus } from "@/lib/deep-link";
import { EmptyHint } from "@/components/dashboard/ui";

type Req = {
  id: string; kind: "document" | "besoin"; category: string; label: string; details?: string | null; status: string;
  hr_note?: string | null; file_name?: string | null; file_path?: string | null; created_at: string;
  requester_name: string; department?: string | null; position?: string | null; handled_by_name?: string | null; handled_at?: string | null;
};
type Emp = { id: string; full_name: string; email?: string | null; department?: string | null; position?: string | null; status?: string | null; user_id?: string | null };
type Account = { id: string; full_name: string; email?: string | null; roles: string[] };

const STATUS: Record<string, { label: string; chip: string }> = {
  pending: { label: "En attente", chip: "chip-c chip-c-amber" },
  in_progress: { label: "En cours", chip: "chip-c chip-c-blue" },
  done: { label: "Traitée", chip: "chip-c chip-c-green" },
  rejected: { label: "Refusée", chip: "chip-c chip-c-red" },
  cancelled: { label: "Annulée par l'employé", chip: "chip-c" },
};
const FILTERS = [
  { key: "open", label: "À traiter" }, { key: "done", label: "Traitées" }, { key: "rejected", label: "Refusées" }, { key: "all", label: "Toutes" },
] as const;
const fmt = (d?: string | null) => (d ? new Date(d).toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" }) : "—");

export function RhRequests() {
  const [view, setView] = useState<"inbox" | "accounts">("inbox");
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="seg-rail" role="tablist" aria-label="Demandes" style={{ alignSelf: "flex-start", marginBottom: 0 }}>
        <button type="button" role="tab" aria-selected={view === "inbox"} className={view === "inbox" ? "seg-tab on" : "seg-tab"} onClick={() => setView("inbox")}><Inbox size={14} /> Demandes des employés</button>
        <button type="button" role="tab" aria-selected={view === "accounts"} className={view === "accounts" ? "seg-tab on" : "seg-tab"} onClick={() => setView("accounts")}><Link2 size={14} /> Comptes liés</button>
      </div>
      {view === "inbox" ? <Inbox_ /> : <Accounts />}
    </div>
  );
}

function Inbox_() {
  const [rows, setRows] = useState<Req[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["key"]>("open");
  const [busy, setBusy] = useState<string | null>(null);
  const [noteFor, setNoteFor] = useState<{ id: string; status: "rejected" | "done" | "in_progress" } | null>(null);
  const [note, setNote] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploadFor, setUploadFor] = useState<string | null>(null);
  const { focusId, clearFocus } = useDeepLinkFocus();

  const load = useCallback(async () => {
    try { setRows(await api.get("/api/rh/requests", { cache: false }) ?? []); }
    catch (e: any) { toast.error(e?.message ?? "Chargement impossible."); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!focusId || !rows.length) return;
    setFilter("all");
    setTimeout(() => {
      const el = document.getElementById(`hrreq-${focusId}`);
      if (el) { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.classList.add("es-flash"); }
      clearFocus();
    }, 50);
  }, [focusId, rows, clearFocus]);

  const visible = useMemo(() => rows.filter(r =>
    filter === "all" ? true : filter === "open" ? r.status === "pending" || r.status === "in_progress" : r.status === filter), [rows, filter]);
  const openCount = rows.filter(r => r.status === "pending" || r.status === "in_progress").length;

  async function decide(id: string, status: string, hr_note?: string) {
    setBusy(id);
    try { await api.patch(`/api/rh/requests/${id}`, { status, hr_note }); toast.success("Demande mise à jour — l'employé est notifié."); setNoteFor(null); setNote(""); load(); }
    catch (e: any) { toast.error(e?.message ?? "Mise à jour impossible."); }
    finally { setBusy(null); }
  }
  async function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]; e.target.value = "";
    if (!file || !uploadFor) return;
    setBusy(uploadFor);
    try {
      const fd = new FormData(); fd.append("file", file);
      await api.uploadFile(`/api/rh/requests/${uploadFor}/file`, fd);
      toast.success("Document joint — demande traitée, l'employé peut le télécharger."); load();
    } catch (err: any) { toast.error(err?.message ?? "Envoi impossible."); }
    finally { setBusy(null); setUploadFor(null); }
  }
  async function download(id: string) {
    try { const r = await api.get(`/api/rh/requests/${id}/file`, { cache: false }); if (r?.signed_url) window.open(r.signed_url, "_blank", "noopener"); }
    catch (e: any) { toast.error(e?.message ?? "Téléchargement impossible."); }
  }

  return (
    <div className="dash-card es-card">
      <input ref={fileRef} type="file" hidden accept=".pdf,.docx,.jpg,.jpeg,.png" onChange={onFile} />
      <div className="es-card-head">
        <span className="es-card-title" style={{ margin: 0 }}>Demandes des employés {openCount > 0 && <span className="chip-c chip-c-amber" style={{ marginInlineStart: 8 }}>{openCount} à traiter</span>}</span>
        <div className="seg-rail" role="tablist" style={{ marginBottom: 0 }}>
          {FILTERS.map(f => <button key={f.key} type="button" role="tab" aria-selected={filter === f.key} className={filter === f.key ? "seg-tab on" : "seg-tab"} onClick={() => setFilter(f.key)}>{f.label}</button>)}
        </div>
      </div>
      {loading ? <div style={{ padding: 30, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={20} /></div>
        : !visible.length ? <EmptyHint icon={<Inbox size={24} />} text={filter === "open" ? "Aucune demande en attente." : "Aucune demande."} />
        : (
          <div className="es-list">
            {visible.map(r => {
              const st = STATUS[r.status] ?? STATUS.pending;
              const open = r.status === "pending" || r.status === "in_progress";
              return (
                <div key={r.id} id={`hrreq-${r.id}`} className="es-row es-row-top">
                  <span className={`es-ico es-ico-${r.kind}`}>{r.kind === "document" ? <FileText size={15} /> : <Send size={15} />}</span>
                  <span className="es-row-main">
                    <b>{r.label} — {r.requester_name}</b>
                    <small>{[r.position, r.department].filter(Boolean).join(" · ") || (r.kind === "document" ? "Document" : "Besoin")} · le {fmt(r.created_at)}</small>
                    {r.details && <small style={{ color: "var(--pal-text)" }}>« {r.details} »</small>}
                    {r.hr_note && <small className="es-note">Réponse : {r.hr_note}{r.handled_by_name ? ` — ${r.handled_by_name}` : ""}</small>}
                    {noteFor?.id === r.id && (
                      <span style={{ display: "flex", gap: 6, marginTop: 8 }}>
                        <input autoFocus className="u-input" style={{ flex: 1, padding: "8px 10px", borderRadius: 9, border: "1px solid var(--pal-line)", background: "var(--pal-paper)", color: "var(--pal-ink)" }}
                          placeholder={noteFor.status === "rejected" ? "Motif du refus (obligatoire)" : "Message à l'employé (facultatif)"} value={note}
                          onChange={e => setNote(e.target.value)} onKeyDown={e => { if (e.key === "Enter") decide(r.id, noteFor.status, note); if (e.key === "Escape") setNoteFor(null); }} />
                        <button type="button" className={noteFor.status === "rejected" ? "btn-c btn-c-danger es-sm" : "btn-c btn-c-primary es-sm"} disabled={busy === r.id} onClick={() => decide(r.id, noteFor.status, note)}>Valider</button>
                        <button type="button" className="btn-c btn-c-ghost es-sm" onClick={() => setNoteFor(null)}>Annuler</button>
                      </span>
                    )}
                  </span>
                  <span className={st.chip} style={{ whiteSpace: "nowrap" }}>{st.label}</span>
                  {r.file_path && <button type="button" className="btn-c btn-c-ghost es-sm" onClick={() => download(r.id)} title="Voir le document joint"><Download size={14} /></button>}
                  {open && noteFor?.id !== r.id && (
                    <span style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                      {r.status === "pending" && <button type="button" className="btn-c btn-c-ghost es-sm" disabled={busy === r.id} onClick={() => decide(r.id, "in_progress")} title="Marquer en cours"><Clock size={14} /></button>}
                      {r.kind === "document" && <button type="button" className="btn-c btn-c-soft es-sm" disabled={busy === r.id} onClick={() => { setUploadFor(r.id); fileRef.current?.click(); }}><Upload size={14} />Joindre</button>}
                      <button type="button" className="btn-c btn-c-primary es-sm" disabled={busy === r.id} onClick={() => { setNoteFor({ id: r.id, status: "done" }); setNote(""); }}><Check size={14} />Traiter</button>
                      <button type="button" className="btn-c btn-c-danger es-sm" disabled={busy === r.id} onClick={() => { setNoteFor({ id: r.id, status: "rejected" }); setNote(""); }}><X size={14} />Refuser</button>
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
    </div>
  );
}

function Accounts() {
  const [emps, setEmps] = useState<Emp[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { const r = await api.get("/api/rh/requests/accounts", { cache: false }); setEmps(r.employees ?? []); setAccounts(r.accounts ?? []); }
    catch (e: any) { toast.error(e?.message ?? "Chargement impossible."); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const usedBy = useMemo(() => Object.fromEntries(emps.filter(e => e.user_id).map(e => [e.user_id!, e.full_name])), [emps]);
  const shown = emps.filter(e => !q || `${e.full_name} ${e.email ?? ""} ${e.department ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const linked = emps.filter(e => e.user_id).length;

  async function link(empId: string, user_id: string) {
    setBusy(empId);
    try { await api.put(`/api/rh/requests/accounts/${empId}`, { user_id: user_id || null }); toast.success(user_id ? "Compte lié." : "Lien retiré."); load(); }
    catch (e: any) { toast.error(e?.message ?? "Enregistrement impossible."); }
    finally { setBusy(null); }
  }

  return (
    <div className="dash-card es-card">
      <div className="es-card-head">
        <span className="es-card-title" style={{ margin: 0 }}>Comptes liés <span className="chip-c" style={{ marginInlineStart: 8 }}>{linked}/{emps.length} fiches liées</span></span>
        <span style={{ position: "relative" }}><Search size={14} style={{ position: "absolute", insetInlineStart: 10, top: 11, color: "var(--pal-muted)" }} />
          <input className="u-input" placeholder="Rechercher un employé" value={q} onChange={e => setQ(e.target.value)}
            style={{ padding: "8px 10px 8px 30px", borderRadius: 10, border: "1px solid var(--pal-line)", background: "var(--pal-paper)", color: "var(--pal-ink)", minWidth: 220 }} /></span>
      </div>
      <p className="es-card-sub" style={{ margin: "0 0 12px" }}>Reliez chaque fiche employé au compte de la personne : elle retrouvera alors ses congés, son solde, ses documents et ses formations dans son Espace employé.</p>
      {loading ? <div style={{ padding: 30, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={20} /></div>
        : !shown.length ? <EmptyHint icon={<Link2 size={24} />} text="Aucune fiche employé." />
        : (
          <div className="es-list">
            {shown.map(e => (
              <div key={e.id} className="es-row">
                <span className="es-ico es-ico-besoin"><Link2 size={15} /></span>
                <span className="es-row-main"><b>{e.full_name}</b><small>{[e.position, e.department, e.email].filter(Boolean).join(" · ") || "—"}</small></span>
                <select className="u-input" disabled={busy === e.id} value={e.user_id ?? ""} onChange={ev => link(e.id, ev.target.value)}
                  style={{ padding: "8px 10px", borderRadius: 10, border: "1px solid var(--pal-line)", background: "var(--pal-paper)", color: "var(--pal-ink)", maxWidth: 280 }}>
                  <option value="">— Aucun compte lié —</option>
                  {accounts.map(a => (
                    <option key={a.id} value={a.id} disabled={!!usedBy[a.id] && a.id !== e.user_id}>
                      {a.full_name}{a.email ? ` (${a.email})` : ""}{usedBy[a.id] && a.id !== e.user_id ? ` — lié à ${usedBy[a.id]}` : ""}
                    </option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        )}
    </div>
  );
}
