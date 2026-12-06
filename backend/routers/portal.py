"""Espace employé (libre-service RH) — /api/portal

Chaque utilisateur connecté ne voit et ne modifie QUE ce qui le concerne :
sa fiche employé, ses congés, ses documents, ses demandes et ses formations.
Tout ce qu'il soumet part en validation chez les gestionnaires RH
(admin + QHSE), qui sont notifiés.

Lien compte ↔ fiche : employees.user_id (L95), défini par l'admin / QHSE ;
à défaut, rapprochement par e-mail (puis lien mémorisé)."""
import logging
from datetime import date, datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from supabase import Client

from deps import CurrentUser, get_current_user, get_db
from routers.employee_files import BUCKET as EMPLOYEE_FILES_BUCKET
from routers.rh_leaves import VALID_LEAVE_TYPES, _default_balance
from utils.audit import log_audit
from utils.notify import notify_users, role_user_ids

log = logging.getLogger(__name__)
router = APIRouter(prefix="/portal", tags=["portal"])

RH_MANAGER_ROLES = ["admin", "validateur"]
SIGNED_URL_TTL = 60 * 10

# Demandes de documents et autres besoins (employee_requests.category).
DOCUMENT_CATEGORIES = {
    "attestation_travail": "Attestation de travail",
    "attestation_salaire": "Attestation de salaire",
    "bulletin_paie": "Bulletin de paie",
    "attestation_conge": "Attestation de congé",
    "certificat_travail": "Certificat de travail",
    "domiciliation_salaire": "Attestation de domiciliation de salaire",
    "autre_document": "Autre document",
}
BESOIN_CATEGORIES = {
    "materiel": "Matériel / équipement",
    "formation": "Formation",
    "mise_a_jour": "Mise à jour de mes informations",
    "avance_salaire": "Avance sur salaire",
    "autre": "Autre besoin",
}
# Coordonnées que l'employé peut corriger lui-même (le reste reste RH).
SELF_EDITABLE = ("phone", "address", "city")


def _hr_ids(db: Client, exclude: str | None = None) -> list[str]:
    return role_user_ids(db, RH_MANAGER_ROLES, {exclude} if exclude else None)


def find_employee_for(db: Client, user: CurrentUser) -> Optional[dict]:
    """Fiche employé de l'utilisateur : lien explicite, sinon même e-mail."""
    try:
        rows = db.from_("employees").select("*").eq("user_id", user.id).limit(1).execute().data or []
        if rows:
            return rows[0]
    except Exception:
        pass  # Migration L95 pas encore exécutée : pas de colonne user_id.
    if user.email:
        rows = db.from_("employees").select("*").ilike("email", user.email.strip()).limit(1).execute().data or []
        if rows:
            emp = rows[0]
            try:  # mémorise le lien trouvé par e-mail
                if not emp.get("user_id"):
                    db.from_("employees").update({"user_id": user.id}).eq("id", emp["id"]).execute()
            except Exception:
                pass
            return emp
    return None


def _require_employee(db: Client, user: CurrentUser) -> dict:
    emp = find_employee_for(db, user)
    if not emp:
        raise HTTPException(
            404,
            "Aucune fiche employé n'est liée à votre compte. Demandez à l'administration "
            "(RH → Demandes → Comptes liés) de la relier.",
        )
    return emp


def _public_employee(emp: dict) -> dict:
    """Ce que l'employé voit de sa propre fiche (pas le salaire, pas le RIB)."""
    keys = ("id", "full_name", "matricule", "email", "phone", "position", "department", "status",
            "hire_date", "contract_type", "contract_start", "contract_end", "address", "city",
            "manager", "photo_url", "probation_end_date", "probation_status")
    return {k: emp.get(k) for k in keys if k in emp}


# ── Ma fiche ─────────────────────────────────────────────────────────────────

@router.get("/me")
def get_me(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = find_employee_for(db, user)
    return {"employee": _public_employee(emp) if emp else None,
            "document_categories": DOCUMENT_CATEGORIES, "besoin_categories": BESOIN_CATEGORIES}


class ContactUpdate(BaseModel):
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None


@router.patch("/me")
def update_my_contact(
    body: ContactUpdate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = _require_employee(db, user)
    data = {k: (v.strip() or None) for k, v in body.model_dump(exclude_unset=True).items()
            if k in SELF_EDITABLE and v is not None}
    if not data:
        raise HTTPException(400, "Aucune information à mettre à jour.")
    res = db.from_("employees").update(data).eq("id", emp["id"]).execute()
    log_audit(db, user.id, "portal.contact.update", "employee", emp["id"], data)
    try:
        notify_users(db, _hr_ids(db, user.id), title="Coordonnées mises à jour ✏️",
                     message=f"{emp['full_name']} a mis à jour ses coordonnées ({', '.join(data)}).",
                     type="info", link=f"/dashboard/rh/employees/{emp['id']}?tab=profil")
    except Exception:
        log.exception("notification coordonnées")
    return _public_employee(res.data[0] if res.data else {**emp, **data})


# ── Mes congés ───────────────────────────────────────────────────────────────

@router.get("/me/leaves")
def my_leaves(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = find_employee_for(db, user)
    if not emp:
        return []
    return db.from_("leave_requests").select("*").eq("employee_id", emp["id"]) \
        .order("created_at", desc=True).execute().data or []


@router.get("/me/balance")
def my_balance(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = find_employee_for(db, user)
    if not emp:
        return None
    y = datetime.now(timezone.utc).year
    rows = db.from_("leave_balances").select("*").eq("employee_id", emp["id"]).eq("year", y).execute().data
    return rows[0] if rows else _default_balance(db, emp["id"], y)


@router.get("/me/holidays")
def my_holidays(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    try:
        return db.from_("holidays").select("*").gte("date", date.today().isoformat()).order("date").limit(10).execute().data or []
    except Exception:
        return []


class LeaveAsk(BaseModel):
    type: str
    start_date: str
    end_date: str
    days: float
    reason: Optional[str] = None


@router.post("/me/leaves")
def ask_leave(
    body: LeaveAsk,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = _require_employee(db, user)
    if body.type not in VALID_LEAVE_TYPES or body.type == "unjustified_absence":
        raise HTTPException(400, "Type de congé invalide.")
    if body.days <= 0 or (body.days * 2) % 1 != 0:
        raise HTTPException(400, "Le nombre de jours doit être positif, par pas de 0,5 (ex. 0,5 ; 1 ; 1,5).")
    try:
        d1, d2 = date.fromisoformat(body.start_date[:10]), date.fromisoformat(body.end_date[:10])
    except ValueError:
        raise HTTPException(400, "Dates invalides.")
    if d2 < d1:
        raise HTTPException(400, "La date de fin doit suivre la date de début.")
    days = int(body.days) if body.days == int(body.days) else body.days
    row = {"employee_id": emp["id"], "type": body.type, "start_date": d1.isoformat(), "end_date": d2.isoformat(),
           "days": days, "reason": (body.reason or "").strip() or None, "status": "pending", "created_by": user.id}
    res = db.from_("leave_requests").insert(row).execute()
    if not res.data:
        raise HTTPException(400, "Impossible d'enregistrer la demande de congé.")
    leave = res.data[0]
    log_audit(db, user.id, "portal.leave.create", "leave_request", leave["id"], {"type": body.type})
    try:
        notify_users(db, _hr_ids(db, user.id), title="Demande de congé 🗓️",
                     message=f"{emp['full_name']} demande {days} j du {d1:%d/%m/%Y} au {d2:%d/%m/%Y}. Une décision est attendue.",
                     type="info", link=f"/dashboard/rh?tab=leaves&focus={leave['id']}")
    except Exception:
        log.exception("notification congé")
    return leave


@router.patch("/me/leaves/{leave_id}/cancel")
def cancel_my_leave(
    leave_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = _require_employee(db, user)
    rows = db.from_("leave_requests").select("id, status, employee_id").eq("id", leave_id).execute().data
    if not rows or rows[0]["employee_id"] != emp["id"]:
        raise HTTPException(404, "Demande introuvable.")
    if rows[0]["status"] != "pending":
        raise HTTPException(400, "Seule une demande encore en attente peut être annulée.")
    res = db.from_("leave_requests").update({"status": "cancelled"}).eq("id", leave_id).execute()
    log_audit(db, user.id, "portal.leave.cancel", "leave_request", leave_id)
    return res.data[0] if res.data else {"ok": True}


# ── Mes documents (dossier employé) ──────────────────────────────────────────

@router.get("/me/documents")
def my_documents(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = find_employee_for(db, user)
    if not emp:
        return []
    return db.from_("employee_files").select("id, type, filename, content_type, created_at") \
        .eq("employee_id", emp["id"]).order("created_at", desc=True).execute().data or []


def _signed(db: Client, path: str) -> str:
    signed = db.storage.from_(EMPLOYEE_FILES_BUCKET).create_signed_url(path, SIGNED_URL_TTL)
    return signed.get("signedURL") or signed.get("signed_url")


@router.get("/me/documents/{file_id}/download")
def download_my_document(
    file_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = _require_employee(db, user)
    rows = db.from_("employee_files").select("file_path").eq("id", file_id).eq("employee_id", emp["id"]).execute().data
    if not rows:
        raise HTTPException(404, "Document introuvable.")
    return {"signed_url": _signed(db, rows[0]["file_path"])}


# ── Mes demandes (documents à produire + autres besoins) ─────────────────────

class RequestAsk(BaseModel):
    kind: str          # 'document' | 'besoin'
    category: str
    details: Optional[str] = None


@router.get("/me/requests")
def my_requests(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    try:
        return db.from_("employee_requests").select("*").eq("user_id", user.id) \
            .order("created_at", desc=True).execute().data or []
    except Exception:
        return []  # Migration L95 pas encore exécutée.


@router.post("/me/requests")
def ask_request(
    body: RequestAsk,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    cats = DOCUMENT_CATEGORIES if body.kind == "document" else BESOIN_CATEGORIES if body.kind == "besoin" else None
    if cats is None or body.category not in cats:
        raise HTTPException(400, "Type de demande invalide.")
    details = (body.details or "").strip() or None
    if body.category in ("autre_document", "autre") and not details:
        raise HTTPException(400, "Précisez votre demande.")
    emp = find_employee_for(db, user)
    row = {"user_id": user.id, "employee_id": emp["id"] if emp else None, "kind": body.kind,
           "category": body.category, "details": details, "status": "pending"}
    try:
        res = db.from_("employee_requests").insert(row).execute()
    except Exception:
        raise HTTPException(400, "Migration L95 requise (table employee_requests).")
    req = res.data[0]
    who = (emp or {}).get("full_name") or user.email
    log_audit(db, user.id, "portal.request.create", "employee_request", req["id"], {"category": body.category})
    try:
        notify_users(db, _hr_ids(db, user.id),
                     title="Demande de document 📄" if body.kind == "document" else "Nouveau besoin employé 🙋",
                     message=f"{who} : {cats[body.category]}" + (f" — {details[:120]}" if details else ""),
                     type="info", link=f"/dashboard/rh?tab=requests&focus={req['id']}")
    except Exception:
        log.exception("notification demande")
    return req


@router.patch("/me/requests/{request_id}/cancel")
def cancel_my_request(
    request_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    rows = db.from_("employee_requests").select("id, user_id, status").eq("id", request_id).execute().data
    if not rows or rows[0]["user_id"] != user.id:
        raise HTTPException(404, "Demande introuvable.")
    if rows[0]["status"] != "pending":
        raise HTTPException(400, "Seule une demande encore en attente peut être annulée.")
    res = db.from_("employee_requests").update({"status": "cancelled"}).eq("id", request_id).execute()
    log_audit(db, user.id, "portal.request.cancel", "employee_request", request_id)
    return res.data[0] if res.data else {"ok": True}


@router.get("/me/requests/{request_id}/file")
def download_request_file(
    request_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    rows = db.from_("employee_requests").select("user_id, file_path").eq("id", request_id).execute().data
    if not rows or rows[0]["user_id"] != user.id or not rows[0].get("file_path"):
        raise HTTPException(404, "Document introuvable.")
    return {"signed_url": _signed(db, rows[0]["file_path"])}


# ── Mes formations ───────────────────────────────────────────────────────────

@router.get("/me/training")
def my_training(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    emp = find_employee_for(db, user)
    if not emp:
        return []
    try:
        return db.from_("employee_trainings").select(
            "*, training_catalog(id, title, category, duration_hours, provider)"
        ).eq("employee_id", emp["id"]).order("created_at", desc=True).execute().data or []
    except Exception:
        try:
            return db.from_("employee_trainings").select(
                "*, training_catalog(id, title, category, duration_hours)"
            ).eq("employee_id", emp["id"]).execute().data or []
        except Exception:
            return []
