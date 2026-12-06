"""RH → Demandes — /api/rh/requests

Boîte de réception des demandes de l'Espace employé (documents à produire,
autres besoins), traitée par l'admin et le QHSE ; plus la gestion du lien
compte utilisateur ↔ fiche employé (employees.user_id, L95)."""
import secrets
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from supabase import Client

from deps import CurrentUser, get_current_user, get_db
from routers.employee_files import BUCKET as EMPLOYEE_FILES_BUCKET
from routers.portal import BESOIN_CATEGORIES, DOCUMENT_CATEGORIES
from utils.audit import log_audit
from utils.notify import notify_users

router = APIRouter(prefix="/rh/requests", tags=["rh"])

STATUSES = {"pending", "in_progress", "done", "rejected"}
STATUS_LABELS = {"pending": "en attente", "in_progress": "en cours de traitement", "done": "traitée", "rejected": "refusée"}
MAX_FILE = 10 * 1024 * 1024
ALLOWED = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
           "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx"}


def _require(user: CurrentUser) -> None:
    if not user.is_rh_manager():
        raise HTTPException(403, "Réservé à l'administration et au QHSE.")


def _label(r: dict) -> str:
    cats = DOCUMENT_CATEGORIES if r.get("kind") == "document" else BESOIN_CATEGORIES
    return cats.get(r.get("category"), r.get("category") or "Demande")


def _names(db: Client, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.from_("profiles").select("id, full_name, email").in_("id", list(ids)).execute().data or []
    return {p["id"]: p.get("full_name") or p.get("email") or "—" for p in rows}


@router.get("")
def list_requests(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    status: Optional[str] = None,
):
    _require(user)
    try:
        q = db.from_("employee_requests").select("*").order("created_at", desc=True).limit(500)
        if status:
            q = q.eq("status", status)
        rows = q.execute().data or []
    except Exception:
        raise HTTPException(400, "Migration L95 requise (table employee_requests).")
    names = _names(db, {r["user_id"] for r in rows} | {r["handled_by"] for r in rows if r.get("handled_by")})
    emp_ids = list({r["employee_id"] for r in rows if r.get("employee_id")})
    emps = {}
    if emp_ids:
        emps = {e["id"]: e for e in db.from_("employees").select("id, full_name, department, position").in_("id", emp_ids).execute().data or []}
    for r in rows:
        e = emps.get(r.get("employee_id")) or {}
        r["requester_name"] = e.get("full_name") or names.get(r["user_id"], "—")
        r["department"] = e.get("department")
        r["position"] = e.get("position")
        r["label"] = _label(r)
        r["handled_by_name"] = names.get(r.get("handled_by")) if r.get("handled_by") else None
    return rows


class RequestDecision(BaseModel):
    status: str
    hr_note: Optional[str] = None


@router.patch("/{request_id}")
def update_request(
    request_id: str,
    body: RequestDecision,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require(user)
    if body.status not in STATUSES:
        raise HTTPException(400, "Statut invalide.")
    if body.status == "rejected" and not (body.hr_note or "").strip():
        raise HTTPException(400, "Indiquez le motif du refus.")
    rows = db.from_("employee_requests").select("*").eq("id", request_id).execute().data
    if not rows:
        raise HTTPException(404, "Demande introuvable.")
    req = rows[0]
    if req["status"] == "cancelled":
        raise HTTPException(400, "Cette demande a été annulée par l'employé.")
    upd = {"status": body.status, "hr_note": (body.hr_note or "").strip() or None,
           "handled_by": user.id, "handled_at": datetime.now(timezone.utc).isoformat()}
    res = db.from_("employee_requests").update(upd).eq("id", request_id).execute()
    log_audit(db, user.id, f"employee_request.{body.status}", "employee_request", request_id)
    if req["user_id"] != user.id and body.status != req["status"]:
        notify_users(
            db, [req["user_id"]],
            title=f"Votre demande est {STATUS_LABELS[body.status]}"
                  + {"done": " ✅", "rejected": " ❌", "in_progress": " ⏳"}.get(body.status, ""),
            message=_label(req) + (f" — {upd['hr_note']}" if upd["hr_note"] else ""),
            type="success" if body.status == "done" else "error" if body.status == "rejected" else "info",
            link=f"/dashboard/espace-employe?tab=requests&focus={request_id}",
        )
    return res.data[0] if res.data else {**req, **upd}


@router.post("/{request_id}/file")
async def upload_request_file(
    request_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    file: UploadFile = File(...),
):
    """Joint le document produit (attestation, bulletin…) et clôt la demande."""
    _require(user)
    rows = db.from_("employee_requests").select("*").eq("id", request_id).execute().data
    if not rows:
        raise HTTPException(404, "Demande introuvable.")
    req = rows[0]
    ext = ALLOWED.get(file.content_type or "")
    if not ext:
        raise HTTPException(400, "Format accepté : PDF, Word, JPG ou PNG.")
    content = await file.read()
    if len(content) > MAX_FILE:
        raise HTTPException(400, "Fichier trop volumineux (10 Mo max).")
    path = f"requests/{req['user_id']}/{request_id}-{secrets.token_hex(4)}.{ext}"
    db.storage.from_(EMPLOYEE_FILES_BUCKET).upload(path, content, {"content-type": file.content_type})
    if req.get("file_path"):
        try:
            db.storage.from_(EMPLOYEE_FILES_BUCKET).remove([req["file_path"]])
        except Exception:
            pass
    upd = {"file_path": path, "file_name": file.filename or f"document.{ext}", "status": "done",
           "handled_by": user.id, "handled_at": datetime.now(timezone.utc).isoformat()}
    res = db.from_("employee_requests").update(upd).eq("id", request_id).execute()
    log_audit(db, user.id, "employee_request.file", "employee_request", request_id)
    if req["user_id"] != user.id:
        notify_users(db, [req["user_id"]], title="Votre document est prêt 📄",
                     message=f"{_label(req)} — téléchargeable dans votre Espace employé.", type="success",
                     link=f"/dashboard/espace-employe?tab=requests&focus={request_id}")
    return res.data[0] if res.data else {**req, **upd}


@router.get("/{request_id}/file")
def download_request_file(
    request_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require(user)
    rows = db.from_("employee_requests").select("file_path").eq("id", request_id).execute().data
    if not rows or not rows[0].get("file_path"):
        raise HTTPException(404, "Aucun document joint.")
    signed = db.storage.from_(EMPLOYEE_FILES_BUCKET).create_signed_url(rows[0]["file_path"], 600)
    return {"signed_url": signed.get("signedURL") or signed.get("signed_url")}


# ── Comptes liés : compte utilisateur ↔ fiche employé ────────────────────────

@router.get("/accounts")
def list_account_links(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Fiches employés (avec leur compte lié) + comptes du personnel."""
    _require(user)
    try:
        emps = db.from_("employees").select("id, full_name, email, department, position, status, user_id") \
            .order("full_name").execute().data or []
    except Exception:
        raise HTTPException(400, "Migration L95 requise (colonne employees.user_id).")
    role_rows = db.from_("user_roles").select("user_id, role").execute().data or []
    staff: dict[str, set] = {}
    for r in role_rows:
        staff.setdefault(r["user_id"], set()).add(r["role"])
    staff_ids = [u for u, rs in staff.items() if rs - {"student"}]
    profiles = db.from_("profiles").select("id, full_name, email").in_("id", staff_ids).execute().data or [] if staff_ids else []
    accounts = sorted(({"id": p["id"], "full_name": p.get("full_name") or p.get("email"), "email": p.get("email"),
                        "roles": sorted(staff[p["id"]] - {"student"})} for p in profiles),
                      key=lambda a: (a["full_name"] or "").lower())
    return {"employees": emps, "accounts": accounts}


class AccountLink(BaseModel):
    user_id: Optional[str] = None


@router.put("/accounts/{employee_id}")
def link_account(
    employee_id: str,
    body: AccountLink,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require(user)
    if body.user_id:
        taken = db.from_("employees").select("id, full_name").eq("user_id", body.user_id).neq("id", employee_id).execute().data
        if taken:
            raise HTTPException(409, f"Ce compte est déjà lié à la fiche « {taken[0]['full_name']} ».")
    res = db.from_("employees").update({"user_id": body.user_id}).eq("id", employee_id).execute()
    if not res.data:
        raise HTTPException(404, "Fiche employé introuvable.")
    log_audit(db, user.id, "employee.account_link", "employee", employee_id, {"user_id": body.user_id})
    return res.data[0]
