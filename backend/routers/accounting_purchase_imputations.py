"""Référentiel Imputation / Code analytique des demandes d'achat (L93).

Lecture : tout utilisateur connecté. Ajout / suppression : admin uniquement.
"""
from fastapi import APIRouter, Depends, HTTPException
from typing import Annotated
from pydantic import BaseModel
from supabase import Client
from deps import get_current_user, get_db, CurrentUser
from utils.audit import log_audit

router = APIRouter(prefix="/accounting/purchase-imputations", tags=["accounting"])

# Repli si la migration L93 n'est pas encore passée.
_FALLBACK = [
    ("Digitalisation", "D0002"), ("Projet Dakhla", "P0006"), ("Projet Dar Bouazza", "P0002"),
    ("Projet El Jadida", "P0001"), ("Projet Errahma", "P0003"), ("Projet Had Soualem", "P0004"),
    ("Projet Sidi Bennour", "P0005"), ("Ecole des infirmiers", "E0001"), ("QHSE", "Q0001"),
    ("Système Qualité", "Q0002"), ("Communication", "C0001"), ("Direction IPISB", "D0001"),
]


class PurchaseImputationCreate(BaseModel):
    label: str
    code: str


def _require_admin(user: CurrentUser) -> None:
    if not user.is_admin():
        raise HTTPException(403, "Seul un administrateur peut gérer les imputations.")


@router.get("")
def list_imputations(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    try:
        rows = db.from_("purchase_imputations").select("id, label, code, sort_order").execute().data or []
    except Exception:
        return [{"id": c, "label": l, "code": c, "sort_order": i} for i, (l, c) in enumerate(_FALLBACK)]
    rows.sort(key=lambda r: (r.get("sort_order") or 0, (r.get("label") or "").lower()))
    return rows


@router.post("")
def create_imputation(
    body: PurchaseImputationCreate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    label = (body.label or "").strip()
    code = (body.code or "").strip().upper()
    if not label or not code:
        raise HTTPException(400, "L'imputation et le code analytique sont requis.")
    if len(label) > 80 or len(code) > 20:
        raise HTTPException(400, "Imputation (80 car.) ou code (20 car.) trop long.")
    try:
        existing = db.from_("purchase_imputations").select("label, code, sort_order").execute().data or []
    except Exception:
        raise HTTPException(400, "Migration L93 requise (table purchase_imputations).")
    if any((r.get("label") or "").strip().lower() == label.lower() for r in existing):
        raise HTTPException(409, f"L'imputation « {label} » existe déjà.")
    if any((r.get("code") or "").strip().upper() == code for r in existing):
        raise HTTPException(409, f"Le code analytique « {code} » est déjà utilisé.")
    next_sort = (max((r.get("sort_order") or 0) for r in existing) + 1) if existing else 1
    res = db.from_("purchase_imputations").insert({
        "label": label, "code": code, "sort_order": next_sort, "created_by": user.id,
    }).execute()
    row = res.data[0]
    log_audit(db, user.id, "purchase_imputation.create", "purchase_imputation", row["id"], {"label": label, "code": code})
    return row


@router.delete("/{imputation_id}")
def delete_imputation(
    imputation_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    try:
        rows = db.from_("purchase_imputations").select("id, label").eq("id", imputation_id).execute().data
    except Exception:
        raise HTTPException(400, "Migration L93 requise (table purchase_imputations).")
    if not rows:
        raise HTTPException(404, "Imputation introuvable.")
    db.from_("purchase_imputations").delete().eq("id", imputation_id).execute()
    log_audit(db, user.id, "purchase_imputation.delete", "purchase_imputation", imputation_id, {"label": rows[0]["label"]})
    return {"ok": True}
