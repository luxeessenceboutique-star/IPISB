"""Référentiel des services utilisés dans les demandes d'achat (L91).

Lecture : tout utilisateur connecté. Ajout / suppression : admin uniquement.
"""
from fastapi import APIRouter, Depends, HTTPException
from typing import Annotated
from pydantic import BaseModel
from supabase import Client
from deps import get_current_user, get_db, CurrentUser
from utils.audit import log_audit

router = APIRouter(prefix="/accounting/purchase-services", tags=["accounting"])

# Repli si la migration L91 n'est pas encore passée.
_FALLBACK = ["Direction", "Scolarité", "Comptabilité", "Ressources humaines", "Informatique",
             "Économat / Logistique", "Pédagogie", "Communication", "Maintenance"]


class PurchaseServiceCreate(BaseModel):
    label: str


def _require_admin(user: CurrentUser) -> None:
    if not user.is_admin():
        raise HTTPException(403, "Seul un administrateur peut gérer les services.")


@router.get("")
async def list_services(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    try:
        rows = db.from_("purchase_services").select("id, label, sort_order").execute().data or []
    except Exception:
        return [{"id": label, "label": label, "sort_order": i} for i, label in enumerate(_FALLBACK)]
    rows.sort(key=lambda r: (r.get("sort_order") or 0, (r.get("label") or "").lower()))
    return rows


@router.post("")
async def create_service(
    body: PurchaseServiceCreate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    label = (body.label or "").strip()
    if not label:
        raise HTTPException(400, "Le nom du service est requis.")
    if len(label) > 80:
        raise HTTPException(400, "Nom de service trop long (80 caractères max).")
    try:
        existing = db.from_("purchase_services").select("label, sort_order").execute().data or []
    except Exception:
        raise HTTPException(400, "Migration L91 requise (table purchase_services).")
    if any((r.get("label") or "").strip().lower() == label.lower() for r in existing):
        raise HTTPException(409, f"Le service « {label} » existe déjà.")
    next_sort = (max((r.get("sort_order") or 0) for r in existing) + 1) if existing else 1
    res = db.from_("purchase_services").insert({
        "label": label, "sort_order": next_sort, "created_by": user.id,
    }).execute()
    row = res.data[0]
    log_audit(db, user.id, "purchase_service.create", "purchase_service", row["id"], {"label": label})
    return row


@router.delete("/{service_id}")
async def delete_service(
    service_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    try:
        rows = db.from_("purchase_services").select("id, label").eq("id", service_id).execute().data
    except Exception:
        raise HTTPException(400, "Migration L91 requise (table purchase_services).")
    if not rows:
        raise HTTPException(404, "Service introuvable.")
    db.from_("purchase_services").delete().eq("id", service_id).execute()
    log_audit(db, user.id, "purchase_service.delete", "purchase_service", service_id, {"label": rows[0]["label"]})
    return {"ok": True}
