from fastapi import APIRouter, Depends, HTTPException
from typing import Annotated
from supabase import Client
from deps import get_current_user, get_db, CurrentUser, ACCOUNTING_CHANNELS, ACCOUNTING_CHANNEL_ROLES, clear_auth_cache
from models import RoleAction, CreateUserRequest
from datetime import datetime, timezone

VALID_ROLES = {"admin", "professor", "rh", "assistant_rh", "comptabilite", "cashier", "accountant", "student", "validateur"}
STAFF_ROLES = VALID_ROLES - {"student"}

router = APIRouter(prefix="/users", tags=["users"])


@router.get("")
def list_users(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    scope: str | None = None,
):
    """`scope=staff` : uniquement le personnel — les comptes stagiaires sont
    gérés par la plateforme pédagogique et n'apparaissent pas dans la
    plateforme administrative. Sans `scope`, comportement inchangé."""
    if not user.is_admin() and not user.is_prof() and not user.is_cashier():
        raise HTTPException(403, "Admin or professor only")

    if user.is_admin() or user.is_cashier():
        # Admins et caissier voient tous les utilisateurs (le caissier inscrit/transfère)
        profiles = (
            db.from_("profiles")
            .select("id, email, full_name, created_at, created_by")
            .order("created_at", desc=True)
            .execute()
            .data or []
        )
    else:
        # Professors see only students they created
        profiles = (
            db.from_("profiles")
            .select("id, email, full_name, created_at, created_by")
            .eq("created_by", user.id)
            .order("created_at", desc=True)
            .execute()
            .data or []
        )

    all_roles = db.from_("user_roles").select("user_id, role").execute().data or []
    role_map: dict[str, list[str]] = {}
    for r in all_roles:
        role_map.setdefault(r["user_id"], []).append(r["role"])

    if scope == "staff":
        # Un compte qui n'a que le rôle stagiaire est exclu ; un compte sans
        # rôle (en attente d'attribution) reste visible pour l'administrateur.
        profiles = [
            p for p in profiles
            if not ("student" in role_map.get(p["id"], []) and not STAFF_ROLES.intersection(role_map.get(p["id"], [])))
        ]
        return [{**p, "roles": role_map.get(p["id"], []), "enrollment_number": None} for p in profiles]

    # N° d'inscription (ex. 001/IP/2026) — porté par class_students. Un élève peut
    # être inscrit dans plusieurs promos ; on retient le 1er numéro (ordre d'ajout).
    ids = [p["id"] for p in profiles]
    enroll_map: dict[str, str] = {}
    if ids:
        memberships = (
            db.from_("class_students")
            .select("student_id, enrollment_number, added_at")
            .in_("student_id", ids)
            .order("added_at")
            .execute()
            .data or []
        )
        for m in memberships:
            sid = m["student_id"]
            num = (m.get("enrollment_number") or "").strip()
            if num and sid not in enroll_map:
                enroll_map[sid] = num

    return [
        {**p, "roles": role_map.get(p["id"], []), "enrollment_number": enroll_map.get(p["id"])}
        for p in profiles
    ]


@router.post("/create")
def create_user(
    body: CreateUserRequest,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    if body.channel is not None:
        # Création par canal (V0/V1/V2) — réservée à l'administrateur (V2),
        # même règle que le canal d'une tâche Comptabilité (routers/tasks.py).
        if not user.is_admin():
            raise HTTPException(403, "Seul l'administrateur (V2) peut créer un compte par canal.")
        if body.channel not in ACCOUNTING_CHANNELS:
            raise HTTPException(400, f"channel doit être l'un de : {', '.join(ACCOUNTING_CHANNELS)}")
        assigned_roles = ACCOUNTING_CHANNEL_ROLES[body.channel]
    else:
        allowed = user.assignable_roles()
        if not allowed:
            raise HTTPException(403, "Students cannot create accounts")
        assigned_role = body.role or allowed[0]
        if assigned_role not in allowed:
            raise HTTPException(400, f"Role must be one of: {', '.join(allowed)}")
        assigned_roles = [assigned_role]

    # Create the auth user via admin API
    try:
        res = db.auth.admin.create_user({
            "email": body.email,
            "password": body.password,
            "email_confirm": True,
            "user_metadata": {"full_name": body.full_name},
        })
    except Exception as e:
        raise HTTPException(400, f"Failed to create auth user: {str(e)}")

    new_user = res.user
    if new_user is None:
        raise HTTPException(500, "User creation returned no user object")

    uid = str(new_user.id)

    # Force-confirm email regardless of project auth settings — without this,
    # "Confirm email" enabled on the Supabase project causes login to return
    # "Invalid login credentials" even for admin-created accounts.
    try:
        db.auth.admin.update_user_by_id(uid, {"email_confirm": True})
    except Exception:
        pass
    now = datetime.now(timezone.utc).isoformat()

    # Profile: update if trigger already created the row, otherwise insert.
    try:
        updated = db.from_("profiles").update({
            "full_name": body.full_name,
            "created_by": user.id,
        }).eq("id", uid).execute()
        if not updated.data:
            # Trigger hadn't fired yet — insert manually
            db.from_("profiles").insert({
                "id": uid,
                "email": body.email,
                "full_name": body.full_name,
                "created_at": now,
                "created_by": user.id,
            }).execute()
    except Exception as e:
        try:
            db.auth.admin.delete_user(uid)
        except Exception:
            pass
        raise HTTPException(500, f"Failed to create profile: {str(e)}")

    # Assign role(s) — upsert in case a trigger already inserted the default role
    try:
        db.from_("user_roles").upsert(
            [{"user_id": uid, "role": r} for r in assigned_roles],
            on_conflict="user_id,role",
        ).execute()
    except Exception as e:
        try:
            db.auth.admin.delete_user(uid)
        except Exception:
            pass
        raise HTTPException(500, f"Failed to assign role: {str(e)}")

    return {
        "id": uid,
        "email": body.email,
        "full_name": body.full_name,
        "role": assigned_roles[0],
        "roles": assigned_roles,
        "channel": body.channel,
        "temporary_password": body.password,
    }


@router.delete("/{user_id}")
def delete_user(
    user_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    if not user.is_admin():
        raise HTTPException(403, "Admin only")
    if user_id == user.id:
        raise HTTPException(400, "Cannot delete your own account")

    # Remove roles and profile first, then delete the auth user
    db.from_("user_roles").delete().eq("user_id", user_id).execute()
    db.from_("profiles").delete().eq("id", user_id).execute()
    clear_auth_cache()  # le compte supprimé ne doit plus passer via le cache
    try:
        db.auth.admin.delete_user(user_id)
    except Exception as e:
        raise HTTPException(500, f"Failed to delete auth user: {str(e)}")

    return {"ok": True}


@router.post("/{user_id}/roles")
def update_role(
    user_id: str,
    body: RoleAction,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    if not user.is_admin():
        raise HTTPException(403, "Admin only")
    if body.role not in VALID_ROLES:
        raise HTTPException(400, "Rôle inconnu")
    if body.action == "add":
        try:
            db.from_("user_roles").insert({"user_id": user_id, "role": body.role}).execute()
        except Exception as e:
            raise HTTPException(400, str(e))
    elif body.action == "remove":
        if user_id == user.id and body.role == "admin":
            raise HTTPException(400, "Cannot remove your own admin role")
        db.from_("user_roles").delete().eq("user_id", user_id).eq("role", body.role).execute()
    else:
        raise HTTPException(400, "Invalid action. Use 'add' or 'remove'")
    clear_auth_cache()  # nouveaux rôles effectifs immédiatement
    return {"ok": True}
