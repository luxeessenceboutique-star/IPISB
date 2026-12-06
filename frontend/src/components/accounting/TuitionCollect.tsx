/**
 * Paiements scolarité — vue « encaissement » pour tous ceux qui ne sont ni
 * admin ni QHSE : on n'y voit PAS le suivi complet (promos, matrice, export),
 * seulement de quoi encaisser :
 *   1. chercher un élève (nom ou n° d'inscription) → sa fiche « à payer »
 *      (mensualité, payé, reste, retard, état de chaque mois) → saisir le
 *      versement (mois, montant, mode, date, n° de reçu) ;
 *   2. la liste des élèves qui n'ont pas réglé (en retard / mois en cours),
 *      avec un bouton « Encaisser » qui ouvre directement leur fiche.
 * Le caissier voit sa saisie partir en validation N+1 (comme avant).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Search, Wallet, AlertTriangle, Loader2, X, Check, Receipt, Clock } from "lucide-react";
import { api } from "@/lib/api";
import { EmptyHint } from "@/components/dashboard/ui";

type Hit = { class_id: string; class_name: string; student_id: string; full_name: string; enrollment_number?: string | null; enrollment_status: string };
type Late = { class_id: string; class_name: string; student_id: string; full_name: string; reste: number; late_amount: number; monthly_fee?: number; alert?: string };
type Month = { key: string; label: string; paid: number; remaining: number; state: "paid" | "partial" | "late" | "due" | "future" };
type Due = {
  class_id: string; class_name: string; student_id: string; full_name: string; enrollment_number?: string | null; enrollment_status: string;
  monthly_fee: number; total_paye: number; reste: number; late_amount: number; alert: string; months: Month[]; next_month: string | null;
};

const METHODS = ["espèce", "chèque", "virement", "autre"];
const r2 = (n: number) => String(Math.round((n || 0) * 100) / 100);
const mad = (n: number) => `${(n || 0).toLocaleString("fr-FR", { maximumFractionDigits: 2 })} MAD`;
const todayISO = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const MONTH_CHIP: Record<Month["state"], { chip: string; label: string }> = {
  paid: { chip: "chip-c chip-c-green", label: "Payé" }, partial: { chip: "chip-c chip-c-amber", label: "Partiel" },
  late: { chip: "chip-c chip-c-red", label: "En retard" }, due: { chip: "chip-c chip-c-amber", label: "À régler" }, future: { chip: "chip-c", label: "À venir" },
};

export function TuitionCollect({ canEnter = true }: { canEnter?: boolean }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [searching, setSearching] = useState(false);
  const [late, setLate] = useState<Late[]>([]);
  const [lateTotal, setLateTotal] = useState(0);
  const [loadingLate, setLoadingLate] = useState(true);
  const [lateFilter, setLateFilter] = useState("");
  const [open, setOpen] = useState<{ class_id: string; student_id: string } | null>(null);
  const timer = useRef<number | null>(null);

  const loadLate = useCallback(async () => {
    try {
      const r = await api.get("/api/accounting/tuition/alerts?include_current=true", { cache: false });
      setLate(r?.items ?? []); setLateTotal(r?.montant_total ?? 0);
    } catch (e: any) { toast.error(e?.message ?? "Chargement des retards impossible."); }
    finally { setLoadingLate(false); }
  }, []);
  useEffect(() => { loadLate(); }, [loadLate]);

  useEffect(() => {
    if (timer.current) window.clearTimeout(timer.current);
    const term = q.trim();
    if (term.length < 2) { setHits([]); return; }
    timer.current = window.setTimeout(async () => {
      setSearching(true);
      try { const r = await api.get(`/api/accounting/tuition/search?q=${encodeURIComponent(term)}`, { cache: false }); setHits(r?.items ?? []); }
      catch { setHits([]); }
      finally { setSearching(false); }
    }, 250);
  }, [q]);

  const lateShown = useMemo(() => {
    const f = lateFilter.trim().toLowerCase();
    return f ? late.filter(l => `${l.full_name} ${l.class_name}`.toLowerCase().includes(f)) : late;
  }, [late, lateFilter]);
  const retards = late.filter(l => l.alert !== "rappel").length;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {/* 1. Rechercher un élève */}
      <div className="dash-card es-card">
        <span className="es-card-title"><Wallet size={16} style={{ verticalAlign: -2 }} /> {canEnter ? "Encaisser un paiement" : "Rechercher un élève"}</span>
        <span className="es-card-sub" style={{ marginBottom: 12 }}>Tapez le nom de l'élève ou son numéro d'inscription.</span>
        <div style={{ position: "relative" }}>
          <Search size={16} style={{ position: "absolute", insetInlineStart: 12, top: 13, color: "var(--pal-muted)" }} />
          <input className="u-input tc-search" autoFocus placeholder="Ex. El Asfari, 2025-AS-014…" value={q} onChange={e => setQ(e.target.value)} />
          {searching && <Loader2 size={16} className="es-spin" style={{ position: "absolute", insetInlineEnd: 12, top: 13, color: "var(--pal-muted)" }} />}
        </div>
        {q.trim().length >= 2 && !searching && !hits.length && <div className="es-empty" style={{ marginTop: 10 }}>Aucun élève trouvé.</div>}
        {hits.length > 0 && (
          <div className="es-list" style={{ marginTop: 10 }}>
            {hits.map(h => (
              <button key={`${h.class_id}-${h.student_id}`} type="button" className="es-row tc-hit" onClick={() => setOpen({ class_id: h.class_id, student_id: h.student_id })}>
                <span className="es-ico es-ico-document"><Receipt size={15} /></span>
                <span className="es-row-main"><b>{h.full_name}</b><small>{h.class_name}{h.enrollment_number ? ` · N° ${h.enrollment_number}` : ""}{h.enrollment_status !== "actif" ? ` · ${h.enrollment_status}` : ""}</small></span>
                <span className="btn-c btn-c-primary es-sm">{canEnter ? "Encaisser" : "Voir"}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* 2. Élèves qui n'ont pas réglé */}
      <div className="dash-card es-card">
        <div className="es-card-head">
          <span className="es-card-title" style={{ margin: 0 }}><AlertTriangle size={16} style={{ verticalAlign: -2, color: "var(--pal-danger)" }} /> Élèves à relancer
            {!loadingLate && <span className="chip-c chip-c-red" style={{ marginInlineStart: 8 }}>{retards} en retard</span>}
            {!loadingLate && late.length - retards > 0 && <span className="chip-c chip-c-amber" style={{ marginInlineStart: 6 }}>{late.length - retards} mois en cours</span>}</span>
          <input className="u-input tc-filter" placeholder="Filtrer (nom, promo)" value={lateFilter} onChange={e => setLateFilter(e.target.value)} />
        </div>
        {!loadingLate && late.length > 0 && <span className="es-card-sub" style={{ marginTop: -6, marginBottom: 10 }}>Montant total non réglé : <b style={{ color: "var(--pal-ink)" }}>{mad(lateTotal)}</b> (retards).</span>}
        {loadingLate ? <div style={{ padding: 30, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={20} /></div>
          : !lateShown.length ? <EmptyHint icon={<Check size={24} />} text={late.length ? "Aucun élève ne correspond." : "Tous les élèves sont à jour 🎉"} />
          : (
            <div className="col-table-wrap" style={{ maxHeight: 560 }}>
              <table className="col-table col-table-detail">
                <thead><tr><th>Élève</th><th>Promo</th><th>Situation</th><th>Non réglé</th><th>Mensualité</th><th>Reste (formation)</th><th /></tr></thead>
                <tbody>{lateShown.map(l => (
                  <tr key={`${l.class_id}-${l.student_id}`}>
                    <td><b>{l.full_name}</b></td><td>{l.class_name}</td>
                    <td>{l.alert === "rappel" ? <span className="chip-c chip-c-amber">Mois en cours</span> : <span className="chip-c chip-c-red">En retard</span>}</td>
                    <td className="col-strong">{mad(l.late_amount)}</td><td>{l.monthly_fee ? mad(l.monthly_fee) : "—"}</td><td>{mad(l.reste)}</td>
                    <td><button type="button" className="btn-c btn-c-primary es-sm" onClick={() => setOpen({ class_id: l.class_id, student_id: l.student_id })}>{canEnter ? "Encaisser" : "Voir"}</button></td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
      </div>

      {open && <CollectModal {...open} canEnter={canEnter} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); loadLate(); }} />}
    </div>
  );
}

function CollectModal({ class_id, student_id, canEnter, onClose, onSaved }: { class_id: string; student_id: string; canEnter: boolean; onClose: () => void; onSaved: () => void }) {
  const [due, setDue] = useState<Due | null>(null);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState({ period_month: "", amount: "", method: "espèce", paid_on: todayISO(), receipt_reference: "", comment: "" });

  useEffect(() => {
    api.get(`/api/accounting/tuition/due?class_id=${class_id}&student_id=${student_id}`, { cache: false })
      .then((d: Due) => {
        setDue(d);
        const m = d.months.find(x => x.key === d.next_month);
        setF(x => ({ ...x, period_month: d.next_month ?? d.months[d.months.length - 1]?.key ?? "", amount: r2(m ? m.remaining || d.monthly_fee : d.monthly_fee) }));
      })
      .catch((e: any) => { toast.error(e?.message ?? "Fiche indisponible."); onClose(); });
  }, [class_id, student_id, onClose]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  function pickMonth(key: string) {
    const m = due?.months.find(x => x.key === key);
    setF(x => ({ ...x, period_month: key, amount: m ? r2(m.remaining || due?.monthly_fee || 0) : x.amount }));
  }

  async function submit() {
    const amount = parseFloat(f.amount.replace(",", "."));
    if (!f.period_month) { toast.error("Choisissez le mois payé."); return; }
    if (isNaN(amount) || amount <= 0) { toast.error("Montant invalide."); return; }
    if (!f.paid_on) { toast.error("Saisissez la date du paiement."); return; }
    setBusy(true);
    try {
      const res = await api.post("/api/accounting/tuition/payment", {
        class_id, student_id, period_month: `${f.period_month}-01`, amount, method: f.method,
        paid_on: f.paid_on, receipt_reference: f.receipt_reference || null, comment: f.comment || null,
      });
      if (res?.pending) toast.success("Paiement envoyé pour validation N+1 ✅");
      else {
        toast.success("Paiement enregistré — facture générée.");
        if (res?.id) api.download(`/api/accounting/tuition/payment/${res.id}/facture`, `Facture_${res.reference ?? res.id}.pdf`).catch(() => {});
      }
      onSaved();
    } catch (e: any) { toast.error(e?.message ?? "Enregistrement impossible."); }
    finally { setBusy(false); }
  }

  const lab: React.CSSProperties = { display: "block", fontSize: 11, fontWeight: 700, letterSpacing: ".08em", textTransform: "uppercase", color: "var(--pal-muted)", margin: "12px 0 6px" };
  return (
    <div className="es-overlay anim-fade" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="dash-card es-modal anim-pop" role="dialog" aria-modal="true" style={{ width: "min(640px, 100%)" }}>
        <div className="es-card-head"><span className="es-card-title" style={{ margin: 0, fontSize: 20 }}>{due ? due.full_name : "Chargement…"}</span>
          <button type="button" className="es-x" onClick={onClose} aria-label="Fermer"><X size={18} /></button></div>
        {!due ? <div style={{ padding: 30, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={20} /></div> : (
          <>
            <span className="es-card-sub" style={{ marginTop: -8 }}>{due.class_name}{due.enrollment_number ? ` · N° ${due.enrollment_number}` : ""}</span>
            <div className="tc-facts">
              <span><small>Mensualité</small><b>{mad(due.monthly_fee)}</b></span>
              <span><small>Payé</small><b>{mad(due.total_paye)}</b></span>
              <span className={due.late_amount > 0 ? "is-late" : ""}><small>Non réglé à ce jour</small><b>{mad(due.late_amount)}</b></span>
              <span><small>Reste (formation)</small><b>{mad(due.reste)}</b></span>
            </div>
            <span style={lab}>Mois de l'échéancier</span>
            <div className="tc-months">
              {due.months.map(m => (
                <button key={m.key} type="button" disabled={!canEnter} className={`tc-month is-${m.state}${f.period_month === m.key ? " on" : ""}`} onClick={() => pickMonth(m.key)}
                  title={`${m.label} — payé ${mad(m.paid)}${m.remaining ? `, reste ${mad(m.remaining)}` : ""}`}>
                  <b>{m.label}</b><span className={MONTH_CHIP[m.state].chip}>{MONTH_CHIP[m.state].label}</span>
                </button>
              ))}
            </div>
            {canEnter ? (
              <>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
                  <div><span style={lab}>Montant (MAD)</span><input className="u-input tc-field" inputMode="decimal" value={f.amount} onChange={e => setF({ ...f, amount: e.target.value })} /></div>
                  <div><span style={lab}>Mode</span><select className="u-input tc-field" value={f.method} onChange={e => setF({ ...f, method: e.target.value })}>
                    {METHODS.map(m => <option key={m} value={m}>{m.charAt(0).toUpperCase() + m.slice(1)}</option>)}</select></div>
                  <div><span style={lab}>Date du paiement</span><input type="date" className="u-input tc-field" max={todayISO()} value={f.paid_on} onChange={e => setF({ ...f, paid_on: e.target.value })} /></div>
                  <div><span style={lab}>N° de reçu (facultatif)</span><input className="u-input tc-field" value={f.receipt_reference} onChange={e => setF({ ...f, receipt_reference: e.target.value })} /></div>
                </div>
                <span style={lab}>Commentaire (facultatif)</span>
                <input className="u-input tc-field" value={f.comment} onChange={e => setF({ ...f, comment: e.target.value })} />
                <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 18 }}>
                  <button type="button" className="btn-c btn-c-ghost" onClick={onClose}>Annuler</button>
                  <button type="button" className="btn-c btn-c-primary" disabled={busy} onClick={submit}>{busy ? <Loader2 size={15} className="es-spin" /> : <Check size={15} />}Enregistrer le paiement</button>
                </div>
              </>
            ) : <div className="es-banner" style={{ marginTop: 14 }}><Clock size={16} /><div>Consultation seule — la saisie des paiements est réservée à la caisse et à la comptabilité.</div></div>}
          </>
        )}
      </div>
    </div>
  );
}

