"""Import du fichier « Paiement IPISBJ 2026 12 06.xlsx » (année scolaire 2026/2027).

Règles validées avec l'administration (déc. 2026) :
  • Les montants sont importés TELS QU'ILS SONT dans le fichier : les versements = les
    cellules comptées par la formule « Total payé » de chaque ligne, mois par mois.
    Un montant négatif (remboursement) est déduit du versement précédent (on garde le net).
  • Un versement de 2-3 mois ou un trop-perçu se reporte automatiquement sur les mois
    suivants (calcul cumulé de la plateforme) ; le reste d'un mois entamé est « à compléter ».
  • « reliquat 2025-2026 » = dette de l'année passée : inscription séparée dans la promo
    « … — Reliquats 2025/2026 », payée EN PREMIER par les versements de l'élève.
  • P → actif · A → abandon · a → ancien (soldé) : promo de reliquats ou abandon si promo
    en cours · DB → Dar Bouazza (actif, mensualité 0, hors relances).
  • Cas social / gratuit : mensualité 0 (ou budget du fichier ÷ mois s'il a payé un peu).
  • Échéancier propre à l'élève : à partir de son mois d'inscription (inscrit en cours d'année).

    venv\\Scripts\\python.exe import_paiement_2026.py "C:/…/Paiement IPISBJ 2026 12 06.xlsx"          # essai
    venv\\Scripts\\python.exe import_paiement_2026.py "C:/…/Paiement IPISBJ 2026 12 06.xlsx" --apply  # écriture
"""
import argparse
import json
import re
import secrets
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

IMPORT_NOTE = "Import paiement IPISBJ 2026-12-06"
EMAIL_DOMAIN = "ipisb.local"
# Colonnes L..X → mois d'imputation
COL_MONTH = {12: date(2026, 8, 1)}          # L = « Avant Sept » (nouveaux)
for i in range(12):                          # M = Sept 2026 … X = Août 2027
    m = 9 + i
    COL_MONTH[13 + i] = date(2026 + (m - 1) // 12, (m - 1) % 12 + 1, 1)

SPEC = {"Inf PV": ("Infirmier polyvalent", "70353338-a12c-454e-bf99-dcb18fa636d8"),
        "Inf Ax": ("Infirmier auxiliaire", "b4fbef81-339b-4a92-8893-3814bbb541ed"),
        "AS": ("Aide-soignant", "7c283fc2-fac4-40c5-bdbd-124f752de362")}
# (filière, promo) → (libellé de promo, début échéancier, nb mensualités, date de début)
CLASSES = {
    ("Inf PV", 2024): ("Infirmier polyvalent — 3ème année 2026/2027", date(2026, 9, 1), 11, date(2024, 9, 1)),
    ("Inf PV", 2025): ("Infirmier polyvalent — 2ème année 2026/2027", date(2026, 9, 1), 11, date(2025, 9, 1)),
    ("Inf PV", 2026): ("Infirmier polyvalent — 1ère année 2026/2027", date(2026, 8, 1), 12, date(2026, 9, 1)),
    ("Inf Ax", 2025): ("Infirmier auxiliaire — 2ème année 2026/2027", date(2026, 9, 1), 11, date(2025, 9, 1)),
    ("Inf Ax", 2026): ("Infirmier auxiliaire — 1ère année 2026/2027", date(2026, 8, 1), 12, date(2026, 9, 1)),
    ("AS", 2026): ("Aide-soignant — 2026/2027", date(2026, 8, 1), 12, date(2026, 9, 1)),
}
RELIQUAT = {f: (f"{SPEC[f][0]} — Reliquats 2025/2026", date(2026, 9, 1), 1, date(2025, 9, 1)) for f in SPEC}
# Promos terminées : la ligne entière est un solde de l'année passée → promo de reliquats
FINISHED = {("Inf Ax", 2024), ("AS", 2025)}


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def student_count(start: date, count: int, enr: date | None) -> int:
    if not enr:
        return count
    e = enr.replace(day=1)
    if e <= start:
        return count
    return max(1, count - months_between(start, e))


def num(v):
    return float(v) if isinstance(v, (int, float)) else None


def paid_cells(formula, row: int) -> list[int]:
    """Colonnes (index 1-based) de la LIGNE qui entrent dans la formule « Total payé »."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return []
    cols = set()
    for a, ar, b, br in re.findall(r"\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?", formula):
        ci, ri = openpyxl.utils.column_index_from_string(a), int(ar)
        if b:
            cj, rj = openpyxl.utils.column_index_from_string(b), int(br)
            if ri <= row <= rj:
                cols.update(range(ci, cj + 1))
        elif ri == row:
            cols.add(ci)
    return sorted(c for c in cols if c in COL_MONTH)


def parse(path: str) -> tuple[list[dict], list[str]]:
    wv = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    wf = openpyxl.load_workbook(path, data_only=False).worksheets[0]
    rows, warnings = [], []
    for r in range(2, wv.max_row + 1):
        name = wv.cell(r, 4).value
        if not name:
            continue
        name = re.sub(r"\s+", " ", str(name)).strip()
        code = str(wv.cell(r, 1).value or "").strip()
        fil, promo = str(wv.cell(r, 2).value).strip(), int(wv.cell(r, 3).value)
        enr = wv.cell(r, 6).value
        enr = enr.date() if isinstance(enr, datetime) else None
        comment = (wv.cell(r, 7).value or "").strip() or None
        mens_raw = wv.cell(r, 8).value
        budget = num(wv.cell(r, 9).value) or 0.0
        total_xl = num(wv.cell(r, 10).value) or 0.0
        reste_xl = num(wv.cell(r, 11).value) or 0.0
        cols = paid_cells(wf.cell(r, 10).value, r)
        pays = []                      # [(mois, montant)] dans l'ordre chronologique
        for c in cols:
            v = num(wv.cell(r, c).value) or 0.0
            if v > 0:
                pays.append([COL_MONTH[c], v])
            elif v < 0:                # remboursement : déduit des versements précédents
                left = -v
                for p in reversed(pays):
                    take = min(p[1], left)
                    p[1] -= take
                    left -= take
                    if left <= 0:
                        break
        pays = [(m, round(a, 2)) for m, a in pays if a > 0.004]
        paid = round(sum(a for _, a in pays), 2)
        if abs(paid - total_xl) > 0.5:
            warnings.append(f"ligne {r} {name} : « Total payé » du fichier = {total_xl:g} mais ses cellules donnent {paid:g} (formule {wf.cell(r, 10).value}) → on garde {paid:g}")
        green_unpaid = [c for c in range(12, 25) if c not in cols and (num(wv.cell(r, c).value) or 0) > 0
                        and (wf.cell(r, c).fill.fgColor.rgb in ("FF92D050", "FF3DF368", "FF00B050"))]
        if green_unpaid and code.lower() == "a":
            warnings.append(f"ligne {r} {name} : cellule verte non comptée dans « Total payé » ({', '.join(openpyxl.utils.get_column_letter(c) + '=' + str(wv.cell(r, c).value) for c in green_unpaid)}) → non importée")
        m = re.search(r"reliquat\s*2025-2026\s*:\s*([\d\s]+)", comment or "", re.I)
        reliquat = float(m.group(1).replace(" ", "")) if m else 0.0
        rows.append(dict(row=r, code=code, filiere=fil, promo=promo, name=name, matricule=str(wv.cell(r, 5).value or "").strip(),
                         enr=enr, comment=comment, mens_raw=mens_raw, budget=budget, total_xl=total_xl,
                         reste_xl=reste_xl, pays=pays, paid=paid, reliquat=reliquat))
    return rows, warnings


def plan(rows: list[dict]) -> list[dict]:
    """Transforme chaque ligne en 1 ou 2 inscriptions (promo + éventuelle promo de reliquats)."""
    out = []
    for x in rows:
        code, key = x["code"], (x["filiere"], x["promo"])
        mens = num(x["mens_raw"])
        note_bits = [f"Fichier 06/12/2026 : statut {code}", f"budget {x['budget']:g}", f"payé {x['total_xl']:g}", f"reste {x['reste_xl']:g}",
                     f"mensualité contractuelle {x['mens_raw']}"]
        if x["comment"]:
            note_bits.insert(0, x["comment"])
        if code == "DB":
            note_bits.insert(0, "DAR BOUAZZA — voir comptabilité DB")
        comment = " · ".join(note_bits)

        if key in FINISHED:                                  # toute la ligne = solde d'avant
            cname, start, count, sdate = RELIQUAT[x["filiere"]]
            fee = x["budget"] if code != "a" else x["paid"]
            out.append(dict(src=x, cls=(cname, start, count, sdate), fee=round(fee, 2), status="abandon" if code == "A" else "actif",
                            enr=x["enr"], pays=x["pays"], comment=comment, kind="reliquat-promo"))
            continue

        cname, start, count, sdate = CLASSES[key]
        n = student_count(start, count, x["enr"])
        pays = list(x["pays"])
        if x["reliquat"] > 0 and code == "P":                # dette 2025-2026 réglée EN PREMIER
            need, rel_pays, rest = x["reliquat"], [], []
            for mth, amt in pays:
                take = min(need, amt)
                if take > 0:
                    rel_pays.append((mth, round(take, 2)))
                    need -= take
                if amt - take > 0.004:
                    rest.append((mth, round(amt - take, 2)))
            pays = rest
            rc = RELIQUAT[x["filiere"]]
            out.append(dict(src=x, cls=rc, fee=x["reliquat"], status="actif", enr=None, pays=rel_pays,
                            comment=f"Reliquat 2025-2026 : {x['reliquat']:g} MAD (payé en premier) · ligne {x['row']} du fichier", kind="reliquat"))
        paid_here = round(sum(a for _, a in pays), 2)

        if code in ("a", "A"):
            status = "abandon"
            fee = round(x["budget"] / n, 2) if n else 0.0
        elif code == "DB":
            status, fee = "actif", 0.0
        else:
            status = "actif"
            if mens is None:                                 # paiement annuel
                fee = round((x["budget"] - x["reliquat"]) / n, 2)
            elif mens == 0:                                  # cas social
                fee = 0.0
            elif x["budget"] < 0.5 * mens * n:               # cas social qui a payé un peu
                fee = round(x["budget"] / n, 2)
            else:
                fee = mens
        out.append(dict(src=x, cls=(cname, start, count, sdate), fee=fee, status=status, enr=x["enr"], pays=pays,
                        comment=comment, kind="main", paid_here=paid_here))
    return out


def simulate(e: dict, today: date) -> dict:
    cname, start, count, _ = e["cls"]
    enr = e["enr"]
    s_start = start
    if enr and enr.replace(day=1) > start:
        s_start = enr.replace(day=1)
    n = student_count(start, count, enr)
    budget = round(e["fee"] * n, 2)
    paid = round(sum(a for _, a in e["pays"]), 2)
    elapsed = sum(1 for i in range(n) if date(s_start.year + (s_start.month - 1 + i) // 12, (s_start.month - 1 + i) % 12 + 1, 1) <= today.replace(day=1))
    late = 0.0 if e["status"] == "abandon" else round(max(0.0, e["fee"] * elapsed - paid), 2)
    return dict(budget=budget, paid=paid, reste=round(budget - paid, 2), late=late, n=n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--report", default=None)
    args = ap.parse_args()
    rows, warnings = parse(args.file)
    entries = plan(rows)
    today = date.today()

    print(("== APPLICATION ==" if args.apply else "== ESSAI À BLANC ==") + f"  {len(rows)} lignes → {len(entries)} inscriptions")
    tot_xl = sum(x["total_xl"] for x in rows)
    tot_imp = sum(sum(a for _, a in e["pays"]) for e in entries)
    print(f"Total payé fichier : {tot_xl:,.0f} · total importé : {tot_imp:,.0f}")
    by_cls = {}
    report = []
    for e in entries:
        s = simulate(e, today)
        by_cls.setdefault(e["cls"][0], []).append(e)
        x = e["src"]
        report.append(dict(ligne=x["row"], nom=x["name"], code=x["code"], promo=e["cls"][0], type=e["kind"], statut=e["status"],
                           mensualite=e["fee"], nb_mois=s["n"], budget=s["budget"], paye=s["paid"], reste=s["reste"],
                           retard=s["late"], reste_fichier=x["reste_xl"] if e["kind"] != "reliquat" else None,
                           versements=[(m.isoformat()[:7], a) for m, a in e["pays"]]))
    for c, es in sorted(by_cls.items()):
        print(f"  {c} : {len(es)} inscrits")
    print("\nAvertissements :")
    for w in warnings:
        print("  •", w)
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print("rapport →", args.report)
    if not args.apply:
        print("\nEssai à blanc terminé (rien n'a été écrit).")
        return

    from deps import get_db
    db = get_db()
    admin_id = (db.from_("user_roles").select("user_id").eq("role", "admin").execute().data or [{}])[0].get("user_id")
    backup = json.load(open(Path(__file__).resolve().parent.parent / "backups" / "paiements_scolarite_20261207_094543.json", encoding="utf-8"))
    by_matricule = {m["enrollment_number"]: m["student_id"] for m in backup["class_students"] if m.get("enrollment_number")}
    profiles = db.from_("profiles").select("id,email,full_name").execute().data or []
    by_email = {p["email"]: p["id"] for p in profiles if p.get("email")}
    by_name = {slug(p.get("full_name") or ""): p["id"] for p in profiles if p.get("full_name")}
    # Même personne réinscrite sous un autre matricule : un seul compte
    same_person = {}
    for x in rows:
        mm = re.search(r"Réinscrite en 2026-2027 comme (\S+)", x["comment"] or "")
        if mm:
            same_person[x["matricule"]] = slug(x["name"])

    classes = {}
    for e in entries:
        cname, start, count, sdate = e["cls"]
        if cname in classes:
            continue
        ex = db.from_("classes").select("id").eq("name", cname).execute().data
        if ex:
            classes[cname] = ex[0]["id"]
        else:
            fil = next(f for f, (lbl, _) in SPEC.items() if cname.startswith(lbl))
            classes[cname] = db.from_("classes").insert({
                "name": cname, "specialty_id": SPEC[fil][1], "start_date": sdate.isoformat(),
                "payment_start_month": start.isoformat(), "installments_count": count, "created_by": admin_id,
            }).execute().data[0]["id"]
            print("+ promo", cname)

    stats = dict(accounts_reused=0, accounts_new=0, enrollments=0, payments=0)
    sid_cache = {}
    for e in entries:
        x = e["src"]
        key = x["matricule"]
        sid = sid_cache.get(key) or by_matricule.get(key) or by_name.get(slug(x["name"])) or by_email.get(f"{slug(x['name'])}@{EMAIL_DOMAIN}")
        if sid:
            stats["accounts_reused"] += 1
        else:
            email = f"{slug(x['name'])}@{EMAIL_DOMAIN}"
            res = db.auth.admin.create_user({"email": email, "password": secrets.token_urlsafe(24), "email_confirm": True,
                                             "user_metadata": {"full_name": x["name"].title()}})
            sid = str(res.user.id)
            upd = db.from_("profiles").update({"full_name": x["name"].title(), "created_by": admin_id}).eq("id", sid).execute()
            if not upd.data:
                db.from_("profiles").insert({"id": sid, "email": email, "full_name": x["name"].title(), "created_by": admin_id}).execute()
            db.from_("user_roles").upsert([{"user_id": sid, "role": "student"}], on_conflict="user_id,role").execute()
            by_name[slug(x["name"])] = sid
            stats["accounts_new"] += 1
        sid_cache[key] = sid
        cid = classes[e["cls"][0]]
        payload = {"monthly_fee": e["fee"], "advance": 0, "annual_budget": 0,
                   "enrollment_number": x["matricule"] if e["kind"] != "reliquat" else f"{x['matricule']} (reliquat)",
                   "enrollment_date": e["enr"].isoformat() if e["enr"] else None,
                   "enrollment_status": e["status"], "payment_comment": e["comment"]}
        if db.from_("class_students").select("student_id").eq("class_id", cid).eq("student_id", sid).execute().data:
            db.from_("class_students").update(payload).eq("class_id", cid).eq("student_id", sid).execute()
        else:
            db.from_("class_students").insert({"class_id": cid, "student_id": sid, **payload}).execute()
        stats["enrollments"] += 1
        db.from_("tuition_payments").delete().eq("class_id", cid).eq("student_id", sid).eq("note", IMPORT_NOTE).execute()
        for mth, amt in e["pays"]:
            paid_on = mth
            if mth == date(2026, 8, 1) and e["enr"] and date(2026, 5, 1) <= e["enr"] <= date(2026, 8, 31):
                paid_on = e["enr"]
            db.from_("tuition_payments").insert({"class_id": cid, "student_id": sid, "period_month": mth.isoformat(),
                                                 "amount": amt, "paid_on": paid_on.isoformat(), "note": IMPORT_NOTE,
                                                 "created_by": admin_id}).execute()
            stats["payments"] += 1
    print("\nRésumé :", stats)


if __name__ == "__main__":
    main()
