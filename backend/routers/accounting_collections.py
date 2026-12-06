"""Encaissements par responsable — /api/accounting/collections

Traçabilité de l'argent encaissé par CHAQUE personne qui reçoit des
paiements : combien d'élèves ont payé chez elle, et combien elle a encaissé
aujourd'hui, cette semaine, ce mois et cette année (ou sur une période
choisie), avec le détail ligne par ligne et un export Excel.

Source : paiements de scolarité (tuition_payments) + autres recettes
(revenues, hors annulées). Le « responsable » est la personne qui a saisi
l'encaissement (created_by) — pour une saisie caissier validée N+1, c'est
bien le caissier (le payload conserve son created_by). Les saisies encore en
attente de validation sont comptées à part (« en attente »).

Visibilité : admin / comptabilité / QHSE / comptable → tous les responsables ;
tout autre utilisateur (caissier…) → uniquement ses propres encaissements."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from supabase import Client

from deps import CurrentUser, get_current_user, get_db
from security import neutralize_formula

router = APIRouter(prefix="/accounting/collections", tags=["accounting"])

METHOD_LABELS = {
    None: "Non précisé", "": "Non précisé", "espèce": "Espèces", "espece": "Espèces", "especes": "Espèces",
    "cheque": "Chèque", "chèque": "Chèque", "virement": "Virement", "versement": "Versement",
    "carte": "Carte bancaire", "tpe": "TPE / Carte",
}


# Données qui ne sont PAS un encaissement réel par une personne :
#  - historique importé depuis le fichier de suivi Excel (note « Import … ») :
#    paiements réels, mais saisis par la personne qui a lancé l'import (pas
#    celle qui a encaissé) et datés au 1er du mois → montrés à part, non
#    attribués ;
#  - données de démonstration (titre « [DEMO] … ») → exclues.
IMPORT_NOTE_PREFIX = "import "
DEMO_PREFIX = "[demo]"


def _is_import(r: dict) -> bool:
    return (r.get("note") or "").strip().lower().startswith(IMPORT_NOTE_PREFIX)


def _sees_all(user: CurrentUser) -> bool:
    return user.can_view_accounting_all() or user.is_accountant()


def _require(user: CurrentUser) -> None:
    if not user.can_read_accounting():
        raise HTTPException(403, "Accès réservé à la Comptabilité.")


def _d(v) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _bounds(anchor: date) -> dict[str, tuple[date, date]]:
    week_start = anchor - timedelta(days=anchor.weekday())
    month_start = anchor.replace(day=1)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    return {
        "today": (anchor, anchor),
        "week": (week_start, week_start + timedelta(days=6)),
        "month": (month_start, next_month - timedelta(days=1)),
        "year": (anchor.replace(month=1, day=1), anchor.replace(month=12, day=31)),
    }


def _fetch(db: Client, start: date, end: date, only_user: Optional[str]) -> list[dict]:
    """Toutes les lignes d'encaissement de [start, end], normalisées."""
    lines: list[dict] = []
    q = db.from_("tuition_payments").select(
        "id, student_id, class_id, period_month, amount, method, paid_on, created_at, created_by, reference, receipt_reference, note"
    ).gte("paid_on", start.isoformat()).lte("paid_on", end.isoformat())
    if only_user:
        q = q.eq("created_by", only_user)
    for r in q.execute().data or []:
        if _is_import(r):
            continue
        lines.append({
            "source": "Scolarité", "id": r["id"], "date": _d(r.get("paid_on")) or _d(r.get("created_at")),
            "collector_id": r.get("created_by"), "student_id": r.get("student_id"), "class_id": r.get("class_id"),
            "amount": float(r.get("amount") or 0), "method": METHOD_LABELS.get(r.get("method"), r.get("method") or "Non précisé"),
            "label": f"Mensualité {str(r.get('period_month') or '')[:7]}", "reference": r.get("receipt_reference") or r.get("reference"),
            "created_at": r.get("created_at"),
        })
    try:
        q = db.from_("revenues").select(
            "id, revenue_number, title, amount, total_incl_vat, payment_method, status, revenue_date, created_by, created_at, student_id, class_id"
        ).gte("revenue_date", start.isoformat()).lte("revenue_date", end.isoformat())
        if only_user:
            q = q.eq("created_by", only_user)
        for r in q.execute().data or []:
            if (r.get("status") or "") in ("cancelled", "annule", "annulee"):
                continue
            if (r.get("title") or "").strip().lower().startswith(DEMO_PREFIX):
                continue
            lines.append({
                "source": "Autre recette", "id": r["id"], "date": _d(r.get("revenue_date")) or _d(r.get("created_at")),
                "collector_id": r.get("created_by"), "student_id": r.get("student_id"), "class_id": r.get("class_id"),
                "amount": float(r.get("total_incl_vat") or r.get("amount") or 0),
                "method": METHOD_LABELS.get(r.get("payment_method"), r.get("payment_method") or "Non précisé"),
                "label": r.get("title") or "Recette", "reference": r.get("revenue_number"), "created_at": r.get("created_at"),
            })
    except Exception:
        pass
    return [l for l in lines if l["date"]]


def _imported(db: Client, start: date, end: date) -> dict:
    """Historique importé (non attribué à un responsable) sur la période."""
    try:
        rows = db.from_("tuition_payments").select("amount, student_id, note, paid_on")             .gte("paid_on", start.isoformat()).lte("paid_on", end.isoformat()).ilike("note", "import %").execute().data or []
    except Exception:
        rows = []
    return {"amount": round(sum(float(r.get("amount") or 0) for r in rows), 2), "payments": len(rows),
            "students": len({r["student_id"] for r in rows if r.get("student_id")})}


def _pending(db: Client, only_user: Optional[str]) -> dict[str, dict]:
    """Saisies d'encaissement en attente de validation N+1, par responsable."""
    out: dict[str, dict] = defaultdict(lambda: {"count": 0, "amount": 0.0})
    try:
        q = db.from_("pending_operations").select("created_by, amount, op_type").eq("status", "pending").eq("op_type", "tuition_payment")
        if only_user:
            q = q.eq("created_by", only_user)
        for r in q.execute().data or []:
            o = out[r.get("created_by")]
            o["count"] += 1
            o["amount"] += float(r.get("amount") or 0)
    except Exception:
        pass
    return out


def _stat(lines: list[dict]) -> dict:
    return {"amount": round(sum(l["amount"] for l in lines), 2), "payments": len(lines),
            "students": len({l["student_id"] for l in lines if l.get("student_id")})}


def _names(db: Client, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    rows = db.from_("profiles").select("id, full_name, email").in_("id", list(ids)).execute().data or []
    return {p["id"]: (p.get("full_name") or p.get("email") or "—").strip() for p in rows}


def _class_names(db: Client, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {c["id"]: c.get("name") or "—" for c in db.from_("classes").select("id, name").in_("id", list(ids)).execute().data or []}


def _resolve(user: CurrentUser, user_id: Optional[str], date_from: Optional[str], date_to: Optional[str], anchor: Optional[str]):
    _require(user)
    only = user_id if _sees_all(user) else user.id   # sinon : uniquement soi-même
    a = _d(anchor) or datetime.now(timezone.utc).date()
    f = _d(date_from) or a.replace(day=1)
    t = _d(date_to) or a
    if t < f:
        raise HTTPException(400, "La date de fin doit suivre la date de début.")
    if (t - f).days > 3700:
        raise HTTPException(400, "Période trop longue (10 ans max).")
    return only, a, f, t


@router.get("/summary")
def summary(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    user_id: Optional[str] = None,
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    anchor: Optional[str] = None,
):
    only, a, f, t = _resolve(user, user_id, date_from, date_to, anchor)
    b = _bounds(a)
    span_start, span_end = min(f, b["year"][0], b["week"][0]), max(t, b["year"][1], b["week"][1])
    lines = _fetch(db, span_start, span_end, only)
    pend = _pending(db, only)

    def within(l, lo, hi):
        return lo <= l["date"] <= hi

    by_col: dict[str, list[dict]] = defaultdict(list)
    for l in lines:
        by_col[l["collector_id"]].append(l)
    for uid in pend:
        by_col.setdefault(uid, [])
    if only:
        by_col.setdefault(only, [])
    else:
        # Vue « tous » : chaque membre du personnel apparaît, même à 0 MAD,
        # pour voir d'un coup d'œil qui a encaissé et qui n'a rien encaissé.
        for r in db.from_("user_roles").select("user_id, role").neq("role", "student").execute().data or []:
            if r.get("user_id"):
                by_col.setdefault(r["user_id"], [])
    names = _names(db, set(by_col))
    roles_rows = db.from_("user_roles").select("user_id, role").in_("user_id", [u for u in by_col if u]).execute().data or [] if by_col else []
    roles: dict[str, list] = defaultdict(list)
    for r in roles_rows:
        if r["role"] != "student":
            roles[r["user_id"]].append(r["role"])

    collectors = []
    for uid, ls in by_col.items():
        row = {"user_id": uid, "name": names.get(uid, "Inconnu" if uid else "Non attribué"), "roles": sorted(roles.get(uid, []))}
        for k, (lo, hi) in b.items():
            row[k] = _stat([l for l in ls if within(l, lo, hi)])
        rng = [l for l in ls if within(l, f, t)]
        row["range"] = _stat(rng)
        row["pending"] = {"count": pend[uid]["count"], "amount": round(pend[uid]["amount"], 2)} if uid in pend else {"count": 0, "amount": 0}
        row["last_at"] = max((l["date"].isoformat() for l in ls), default=None)
        collectors.append(row)
    collectors.sort(key=lambda r: (-r["range"]["amount"], -r["year"]["amount"], r["name"]))

    rng_lines = [l for l in lines if within(l, f, t)]
    daily: dict[str, dict] = {}
    d = f
    while d <= t and len(daily) < 400:
        daily[d.isoformat()] = {"date": d.isoformat(), "amount": 0.0, "payments": 0}
        d += timedelta(days=1)
    for l in rng_lines:
        x = daily.get(l["date"].isoformat())
        if x:
            x["amount"] = round(x["amount"] + l["amount"], 2)
            x["payments"] += 1
    by_method: dict[str, float] = defaultdict(float)
    for l in rng_lines:
        by_method[l["method"]] += l["amount"]

    return {
        "scope": "all" if _sees_all(user) else "mine",
        "anchor": a.isoformat(), "range": {"from": f.isoformat(), "to": t.isoformat()},
        "periods": {k: {"from": lo.isoformat(), "to": hi.isoformat()} for k, (lo, hi) in b.items()},
        "totals": {**{k: _stat([l for l in lines if within(l, lo, hi)]) for k, (lo, hi) in b.items()}, "range": _stat(rng_lines)},
        "collectors": collectors,
        "daily": list(daily.values()),
        "by_method": {k: round(v, 2) for k, v in sorted(by_method.items(), key=lambda kv: -kv[1])},
        # Historique importé du fichier de suivi : réel mais sans responsable connu.
        "imported": _imported(db, f, t) if not only else None,
    }


def _detail(db: Client, lines: list[dict]) -> list[dict]:
    names = _names(db, {l["collector_id"] for l in lines} | {l["student_id"] for l in lines})
    classes = _class_names(db, {l["class_id"] for l in lines})
    out = []
    for l in sorted(lines, key=lambda l: (l["date"], l.get("created_at") or ""), reverse=True):
        out.append({
            "id": l["id"], "date": l["date"].isoformat(), "source": l["source"], "label": l["label"],
            "student": names.get(l["student_id"], "—") if l.get("student_id") else "—",
            "class": classes.get(l["class_id"], "—") if l.get("class_id") else "—",
            "amount": l["amount"], "method": l["method"], "reference": l.get("reference") or "",
            "collector_id": l["collector_id"], "collector": names.get(l["collector_id"], "—"),
        })
    return out


@router.get("/payments")
def payments(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    user_id: Optional[str] = None,
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
):
    only, _a, f, t = _resolve(user, user_id, date_from, date_to, None)
    return _detail(db, _fetch(db, f, t, only))


# ── Export Excel ─────────────────────────────────────────────────────────────

_THIN = Side(style="thin", color="BFC9CA")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_MONEY = '#,##0.00" MAD"'
_BANNER, _HEAD, _HEAD_FONT, _TOTAL = "1E8449", "ABEBC6", "145A32", "E8F6EF"


def _sheet(ws, title: str, subtitle: str, headers: list[tuple[str, int, str]], rows: list[list], total: Optional[list] = None):
    """headers : (libellé, largeur, type ∈ text|money|int|date)."""
    n = len(headers)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=n)
    c = ws.cell(row=1, column=1, value=title)
    c.font = Font(size=14, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=_BANNER)
    c.alignment = Alignment(horizontal="center", vertical="center"); ws.row_dimensions[1].height = 28
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=n)
    s = ws.cell(row=2, column=1, value=subtitle)
    s.font = Font(italic=True, color="5D6D7E"); s.alignment = Alignment(horizontal="center")
    for i, (lab, width, _t) in enumerate(headers, start=1):
        h = ws.cell(row=3, column=i, value=lab)
        h.font = Font(bold=True, color=_HEAD_FONT); h.fill = PatternFill("solid", fgColor=_HEAD)
        h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); h.border = _BORDER
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[3].height = 30
    r = 4
    for row in rows + ([total] if total else []):
        is_total = total is not None and row is total
        for i, val in enumerate(row, start=1):
            typ = headers[i - 1][2]
            cell = ws.cell(row=r, column=i, value=neutralize_formula(val) if isinstance(val, str) else val)
            cell.border = _BORDER
            if typ == "money":
                cell.number_format = _MONEY; cell.alignment = Alignment(horizontal="right")
            elif typ in ("int", "date"):
                cell.alignment = Alignment(horizontal="center")
                if typ == "date" and isinstance(val, date):
                    cell.number_format = "DD/MM/YYYY"
            if is_total:
                cell.font = Font(bold=True); cell.fill = PatternFill("solid", fgColor=_TOTAL)
        r += 1
    ws.freeze_panes = "A4"
    if rows:
        ws.auto_filter.ref = f"A3:{get_column_letter(n)}{3 + len(rows)}"


@router.get("/export.xlsx")
def export_xlsx(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    user_id: Optional[str] = None,
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    anchor: Optional[str] = None,
):
    """Classeur détaillé : Résumé par responsable, Détail de chaque
    encaissement, Par jour (responsable × jour), Par mois, Modes de paiement."""
    s = summary(user, db, user_id, date_from, date_to, anchor)
    only, a, f, t = _resolve(user, user_id, date_from, date_to, anchor)
    detail = _detail(db, _fetch(db, f, t, only))
    period = f"du {f:%d/%m/%Y} au {t:%d/%m/%Y}"
    who = s["collectors"][0]["name"] if only and s["collectors"] else "tous les responsables"
    wb = Workbook()

    # 1) Résumé par responsable
    ws = wb.active; ws.title = "Résumé"
    P = s["periods"]
    hdr = [("Responsable", 26, "text"), ("Rôle(s)", 18, "text"),
           (f"Aujourd'hui ({_d(P['today']['from']):%d/%m})", 16, "money"), ("Élèves (jour)", 10, "int"),
           (f"Semaine ({_d(P['week']['from']):%d/%m}–{_d(P['week']['to']):%d/%m})", 18, "money"), ("Élèves (sem.)", 10, "int"),
           (f"Mois ({_d(P['month']['from']):%m/%Y})", 16, "money"), ("Élèves (mois)", 10, "int"),
           (f"Année {a.year}", 16, "money"), ("Élèves (année)", 10, "int"),
           (f"Période {f:%d/%m/%y}–{t:%d/%m/%y}", 18, "money"), ("Paiements (période)", 12, "int"), ("Élèves (période)", 11, "int"),
           ("En attente de validation", 16, "money"), ("Dernier encaissement", 14, "date")]
    rows = [[c["name"], ", ".join(c["roles"]) or "—",
             c["today"]["amount"], c["today"]["students"], c["week"]["amount"], c["week"]["students"],
             c["month"]["amount"], c["month"]["students"], c["year"]["amount"], c["year"]["students"],
             c["range"]["amount"], c["range"]["payments"], c["range"]["students"],
             c["pending"]["amount"], _d(c["last_at"])] for c in s["collectors"]]
    T = s["totals"]
    total = ["TOTAL", "", T["today"]["amount"], T["today"]["students"], T["week"]["amount"], T["week"]["students"],
             T["month"]["amount"], T["month"]["students"], T["year"]["amount"], T["year"]["students"],
             T["range"]["amount"], T["range"]["payments"], T["range"]["students"],
             round(sum(c["pending"]["amount"] for c in s["collectors"]), 2), None]
    _sheet(ws, "ENCAISSEMENTS PAR RESPONSABLE — IPISB", f"{who} · référence le {a:%d/%m/%Y} · période {period}", hdr, rows, total)

    # 2) Détail de chaque encaissement (période)
    ws = wb.create_sheet("Détail")
    hdr = [("Date", 12, "date"), ("Responsable", 24, "text"), ("Élève / payeur", 26, "text"), ("Classe", 24, "text"),
           ("Objet", 26, "text"), ("Source", 13, "text"), ("Mode", 14, "text"), ("Référence", 16, "text"), ("Montant", 15, "money")]
    rows = [[_d(x["date"]), x["collector"], x["student"], x["class"], x["label"], x["source"], x["method"], x["reference"], x["amount"]] for x in detail]
    _sheet(ws, "DÉTAIL DES ENCAISSEMENTS", f"{who} · {period} · {len(rows)} ligne(s)", hdr, rows,
           ["TOTAL", "", "", "", "", "", "", "", round(sum(x["amount"] for x in detail), 2)])

    # 3) Par jour : responsable × jour
    ws = wb.create_sheet("Par jour")
    cols = sorted({x["collector"] for x in detail})
    per: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for x in detail:
        per[x["date"]][x["collector"]] += x["amount"]
    days = [d["date"] for d in s["daily"] if d["amount"]]
    hdr = [("Jour", 14, "date")] + [(c, 18, "money") for c in cols] + [("Total du jour", 16, "money"), ("Paiements", 11, "int")]
    cnt = {d["date"]: d["payments"] for d in s["daily"]}
    rows = [[_d(dy)] + [round(per[dy].get(c, 0), 2) for c in cols] + [round(sum(per[dy].values()), 2), cnt.get(dy, 0)] for dy in days]
    _sheet(ws, "ENCAISSEMENTS PAR JOUR", f"{period} — jours avec encaissement", hdr, rows,
           ["TOTAL"] + [round(sum(per[dy].get(c, 0) for dy in days), 2) for c in cols] + [round(sum(sum(per[dy].values()) for dy in days), 2), sum(cnt.get(dy, 0) for dy in days)])

    # 4) Par mois
    ws = wb.create_sheet("Par mois")
    pm: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for x in detail:
        pm[x["date"][:7]][x["collector"]] += x["amount"]
    months = sorted(pm)
    hdr = [("Mois", 12, "text")] + [(c, 18, "money") for c in cols] + [("Total du mois", 16, "money")]
    rows = [[m[5:7] + "/" + m[:4]] + [round(pm[m].get(c, 0), 2) for c in cols] + [round(sum(pm[m].values()), 2)] for m in months]
    _sheet(ws, "ENCAISSEMENTS PAR MOIS", period, hdr, rows,
           ["TOTAL"] + [round(sum(pm[m].get(c, 0) for m in months), 2) for c in cols] + [round(sum(sum(pm[m].values()) for m in months), 2)])

    # 5) Modes de paiement
    ws = wb.create_sheet("Modes de paiement")
    bm: dict[tuple, list] = defaultdict(lambda: [0.0, 0])
    for x in detail:
        k = (x["collector"], x["method"]); bm[k][0] += x["amount"]; bm[k][1] += 1
    rows = [[k[0], k[1], round(v[0], 2), v[1]] for k, v in sorted(bm.items())]
    _sheet(ws, "RÉPARTITION PAR MODE DE PAIEMENT", period, [("Responsable", 26, "text"), ("Mode", 16, "text"), ("Montant", 16, "money"), ("Paiements", 11, "int")], rows,
           ["TOTAL", "", round(sum(v[0] for v in bm.values()), 2), sum(v[1] for v in bm.values())])

    buf = BytesIO(); wb.save(buf)
    suffix = "" if not only else "_" + "".join(ch for ch in who if ch.isalnum())[:20]
    fname = f"Encaissements{suffix}_{f:%Y%m%d}-{t:%Y%m%d}.xlsx"
    return Response(content=buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})
