/**
 * Comptabilité → Encaissements : traçabilité de l'argent encaissé par CHAQUE
 * responsable de paiement (combien, combien d'élèves) — aujourd'hui, cette
 * semaine, ce mois, cette année ou sur une période choisie — avec le détail
 * ligne par ligne et l'export Excel. L'admin voit tout le monde ; un
 * caissier ne voit que ses propres encaissements (filtré côté API).
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Download, Users, Wallet, Receipt, GraduationCap, Loader2, ChevronRight, Clock, ArrowLeft, Info } from "lucide-react";
import { api } from "@/lib/api";
import { EmptyHint } from "@/components/dashboard/ui";

type Stat = { amount: number; payments: number; students: number };
type Collector = { user_id: string; name: string; roles: string[]; today: Stat; week: Stat; month: Stat; year: Stat; range: Stat; pending: { count: number; amount: number }; last_at: string | null };
type Summary = {
  scope: "all" | "mine"; anchor: string; range: { from: string; to: string };
  periods: Record<"today" | "week" | "month" | "year", { from: string; to: string }>;
  totals: Record<"today" | "week" | "month" | "year" | "range", Stat>;
  collectors: Collector[]; daily: { date: string; amount: number; payments: number }[]; by_method: Record<string, number>;
  imported: Stat | null;
};
type Line = { id: string; date: string; source: string; label: string; student: string; class: string; amount: number; method: string; reference: string; collector_id: string; collector: string };
type Preset = "today" | "week" | "month" | "year" | "custom";

const ROLE: Record<string, string> = { admin: "Admin", comptabilite: "Comptabilité", cashier: "Caissier", validateur: "QHSE", accountant: "Comptable", professor: "Professeur", rh: "RH", assistant_rh: "Assistant RH" };
const mad = (n: number) => `${n.toLocaleString("fr-FR", { minimumFractionDigits: 0, maximumFractionDigits: 2 })} MAD`;
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fdate = (s: string, o: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" }) => new Date(`${s}T00:00:00`).toLocaleDateString("fr-FR", o);

function rangeOf(p: Preset, custom: { from: string; to: string }): { from: string; to: string } {
  const t = new Date();
  if (p === "custom") return custom;
  if (p === "today") return { from: iso(t), to: iso(t) };
  if (p === "week") { const m = new Date(t); m.setDate(t.getDate() - ((t.getDay() + 6) % 7)); const s = new Date(m); s.setDate(m.getDate() + 6); return { from: iso(m), to: iso(s) }; }
  if (p === "month") return { from: iso(new Date(t.getFullYear(), t.getMonth(), 1)), to: iso(new Date(t.getFullYear(), t.getMonth() + 1, 0)) };
  return { from: `${t.getFullYear()}-01-01`, to: `${t.getFullYear()}-12-31` };
}

export function AccountingCollections() {
  const [preset, setPreset] = useState<Preset>("month");
  const [custom, setCustom] = useState(() => rangeOf("month", { from: "", to: "" }));
  const range = useMemo(() => rangeOf(preset, custom), [preset, custom]);
  const [who, setWho] = useState<string | null>(null);   // responsable sélectionné (admin)
  const [data, setData] = useState<Summary | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);

  const qs = useCallback((extra: Record<string, string | null> = {}) => {
    const p = new URLSearchParams({ from: range.from, to: range.to });
    Object.entries(extra).forEach(([k, v]) => { if (v) p.set(k, v); });
    return p.toString();
  }, [range]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, l] = await Promise.all([
        api.get(`/api/accounting/collections/summary?${qs({ user_id: who })}`, { cache: false }),
        api.get(`/api/accounting/collections/payments?${qs({ user_id: who })}`, { cache: false }),
      ]);
      setData(s); setLines(l ?? []);
    } catch (e: any) { toast.error(e?.message ?? "Chargement impossible."); }
    finally { setLoading(false); }
  }, [qs, who]);
  useEffect(() => { load(); }, [load]);

  async function exportXlsx() {
    setExporting(true);
    try { await api.download(`/api/accounting/collections/export.xlsx?${qs({ user_id: who })}`, `Encaissements_${range.from}_${range.to}.xlsx`); }
    catch (e: any) { toast.error(e?.message ?? "Export impossible."); }
    finally { setExporting(false); }
  }

  const mine = data?.scope === "mine";
  const selected = who ? data?.collectors.find(c => c.user_id === who) : mine ? data?.collectors[0] : null;
  const T = data?.totals;
  const maxDay = Math.max(1, ...(data?.daily ?? []).map(d => d.amount));
  const showDays = (data?.daily ?? []).length <= 62;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {/* Barre d'outils : période + export */}
      <div className="dash-card es-card" style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 10, padding: 14 }}>
        {who && !mine && <button type="button" className="btn-c btn-c-ghost es-sm" onClick={() => setWho(null)}><ArrowLeft size={14} />Tous les responsables</button>}
        <div className="seg-rail" role="tablist" aria-label="Période" style={{ marginBottom: 0 }}>
          {([["today", "Aujourd'hui"], ["week", "Semaine"], ["month", "Mois"], ["year", "Année"], ["custom", "Période…"]] as [Preset, string][]).map(([k, l]) => (
            <button key={k} type="button" role="tab" aria-selected={preset === k} className={preset === k ? "seg-tab on" : "seg-tab"} onClick={() => setPreset(k)}>{l}</button>
          ))}
        </div>
        {preset === "custom" && (
          <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <input type="date" className="u-input col-date" value={custom.from} onChange={e => setCustom(c => ({ ...c, from: e.target.value }))} />
            <span style={{ color: "var(--pal-muted)" }}>→</span>
            <input type="date" className="u-input col-date" min={custom.from} value={custom.to} onChange={e => setCustom(c => ({ ...c, to: e.target.value }))} />
          </span>
        )}
        <span style={{ fontSize: 13, color: "var(--pal-muted)" }}>{fdate(range.from)} → {fdate(range.to)}</span>
        <button type="button" className="btn-c btn-c-primary" style={{ marginInlineStart: "auto" }} disabled={exporting} onClick={exportXlsx}>
          {exporting ? <Loader2 size={15} className="es-spin" /> : <Download size={15} />}Exporter Excel
        </button>
      </div>

      {loading && !data ? (
        <div className="dash-card" style={{ padding: 40, display: "grid", placeItems: "center" }}><Loader2 className="es-spin" size={22} /></div>
      ) : data && T && (
        <>
          {/* En-tête du responsable affiché */}
          {selected && (
            <div className="es-banner" style={{ alignItems: "center" }}>
              <Wallet size={17} />
              <div><b>{mine ? "Mes encaissements" : `Encaissements de ${selected.name}`}</b>
                {selected.roles.length ? ` · ${selected.roles.map(r => ROLE[r] ?? r).join(", ")}` : ""}
                {selected.last_at ? ` · dernier encaissement le ${fdate(selected.last_at)}` : ""}
                {selected.pending.count > 0 && <> · <span className="chip-c chip-c-amber">{selected.pending.count} saisie(s) en attente de validation · {mad(selected.pending.amount)}</span></>}</div>
            </div>
          )}

          {/* Indicateurs */}
          {(() => {
            const src = selected ?? null;
            const g = (k: "today" | "week" | "month" | "year") => (src ? src[k] : T[k]);
            const r = src ? src.range : T.range;
            return (
              <div className="col-kpis">
                <Kpi icon={<Wallet size={16} />} label="Période sélectionnée" value={mad(r.amount)} sub={`${r.payments} paiement(s) · ${r.students} élève(s)`} main />
                <Kpi icon={<Receipt size={16} />} label="Aujourd'hui" value={mad(g("today").amount)} sub={`${g("today").students} élève(s)`} />
                <Kpi icon={<Receipt size={16} />} label="Cette semaine" value={mad(g("week").amount)} sub={`${g("week").students} élève(s)`} />
                <Kpi icon={<Receipt size={16} />} label="Ce mois" value={mad(g("month").amount)} sub={`${g("month").students} élève(s)`} />
                <Kpi icon={<GraduationCap size={16} />} label={`Année ${data.anchor.slice(0, 4)}`} value={mad(g("year").amount)} sub={`${g("year").students} élève(s) · ${g("year").payments} paiement(s)`} />
              </div>
            );
          })()}

          {data.imported && data.imported.payments > 0 && !who && (
            <div className="es-banner">
              <Info size={17} />
              <div><b>Historique importé du fichier de suivi : {mad(data.imported.amount)}</b> · {data.imported.payments} paiement(s) · {data.imported.students} élève(s) sur la période.
                Ces paiements sont réels mais ont été saisis par import (pas encaissés par une personne identifiée) : ils ne sont <b>pas</b> comptés dans les encaissements par responsable ci-dessous.</div>
            </div>
          )}

          {/* Tableau des responsables (admin) */}
          {!mine && !who && (
            <div className="dash-card es-card">
              <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}><Users size={16} style={{ verticalAlign: -2 }} /> Par responsable</span>
                <span className="es-card-sub" style={{ margin: 0 }}>Tout le personnel ({data.collectors.length}) — cliquez sur une personne pour voir son détail.</span></div>
              {!data.collectors.length ? <EmptyHint icon={<Users size={24} />} text="Aucun encaissement enregistré." /> : (
                <div className="col-table-wrap">
                  <table className="col-table">
                    <thead><tr><th>Responsable</th><th>Aujourd'hui</th><th>Semaine</th><th>Mois</th><th>Année</th><th>Période</th><th>Élèves</th><th>Paiements</th><th>En attente</th><th /></tr></thead>
                    <tbody>
                      {data.collectors.map(c => (
                        <tr key={c.user_id ?? "none"} className={c.year.amount || c.range.amount || c.pending.count ? "" : "col-zero"} onClick={() => c.user_id && setWho(c.user_id)}>
                          <td><b>{c.name}</b><small>{c.roles.map(r => ROLE[r] ?? r).join(", ") || "—"}</small></td>
                          <td>{mad(c.today.amount)}</td><td>{mad(c.week.amount)}</td><td>{mad(c.month.amount)}</td><td>{mad(c.year.amount)}</td>
                          <td className="col-strong">{mad(c.range.amount)}</td><td>{c.range.students}</td><td>{c.range.payments}</td>
                          <td>{c.pending.count ? <span className="chip-c chip-c-amber">{c.pending.count}</span> : "—"}</td>
                          <td><ChevronRight size={15} /></td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot><tr><td>Total</td><td>{mad(T.today.amount)}</td><td>{mad(T.week.amount)}</td><td>{mad(T.month.amount)}</td><td>{mad(T.year.amount)}</td>
                      <td className="col-strong">{mad(T.range.amount)}</td><td>{T.range.students}</td><td>{T.range.payments}</td><td /><td /></tr></tfoot>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* Courbe par jour + modes de paiement */}
          <div className="es-grid es-grid-2">
            <div className="dash-card es-card">
              <span className="es-card-title">Encaissé par jour</span>
              {showDays ? (
                <div className="col-bars" role="img" aria-label="Montant encaissé par jour">
                  {data.daily.map(d => (
                    <span key={d.date} className="col-bar" title={`${fdate(d.date)} : ${mad(d.amount)} (${d.payments} paiement(s))`}>
                      <i style={{ height: `${Math.max(d.amount ? 4 : 0, (d.amount / maxDay) * 100)}%` }} />
                    </span>
                  ))}
                </div>
              ) : <span className="es-card-sub">Période longue : voir la feuille « Par jour » de l'export Excel.</span>}
              {showDays && <div className="col-axis"><span>{fdate(range.from, { day: "numeric", month: "short" })}</span><span>{fdate(range.to, { day: "numeric", month: "short" })}</span></div>}
            </div>
            <div className="dash-card es-card">
              <span className="es-card-title">Par mode de paiement</span>
              {!Object.keys(data.by_method).length ? <span className="es-card-sub">—</span> : Object.entries(data.by_method).map(([m, v]) => (
                <div key={m} className="col-meth"><span>{m}</span><span className="col-meth-bar"><i style={{ width: `${(v / Math.max(1, T.range.amount || v)) * 100}%` }} /></span><b>{mad(v)}</b></div>
              ))}
            </div>
          </div>

          {/* Détail */}
          <div className="dash-card es-card">
            <div className="es-card-head"><span className="es-card-title" style={{ margin: 0 }}>Détail des encaissements</span>
              <span className="es-card-sub" style={{ margin: 0 }}>{lines.length} ligne(s){loading ? " · actualisation…" : ""}</span></div>
            {!lines.length ? <EmptyHint icon={<Clock size={24} />} text="Aucun encaissement sur cette période." /> : (
              <div className="col-table-wrap" style={{ maxHeight: 520 }}>
                <table className="col-table col-table-detail">
                  <thead><tr><th>Date</th>{!mine && !who && <th>Responsable</th>}<th>Élève / payeur</th><th>Classe</th><th>Objet</th><th>Mode</th><th>Référence</th><th>Montant</th></tr></thead>
                  <tbody>{lines.slice(0, 500).map(l => (
                    <tr key={l.id}><td>{fdate(l.date)}</td>{!mine && !who && <td>{l.collector}</td>}<td><b>{l.student}</b></td><td>{l.class}</td>
                      <td>{l.label}<small>{l.source}</small></td><td>{l.method}</td><td className="col-mono">{l.reference || "—"}</td><td className="col-strong">{mad(l.amount)}</td></tr>
                  ))}</tbody>
                </table>
                {lines.length > 500 && <div className="es-card-sub" style={{ padding: 10 }}>500 premières lignes affichées — l'export Excel contient tout.</div>}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function Kpi({ icon, label, value, sub, main }: { icon: React.ReactNode; label: string; value: string; sub: string; main?: boolean }) {
  return (
    <div className={`dash-card col-kpi${main ? " is-main" : ""}`}>
      <span className="es-kicker">{icon}{label}</span>
      <span className="col-kpi-v">{value}</span>
      <span className="es-card-sub" style={{ marginTop: 2 }}>{sub}</span>
    </div>
  );
}
