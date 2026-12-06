import uuid
from datetime import datetime, timezone
from typing import Annotated, Optional
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile, Form
from supabase import Client
from deps import get_current_user, get_db, CurrentUser
from models import MissionNoteCreate, MissionNoteUpdate, CashNotePay, ApprovalReject
from utils.audit import log_audit
from utils.notify import notify_users
from utils.pdf_generators import render_mission_note_pdf, MISSION_CATALOG
from utils.uploads import validate_and_read

router = APIRouter(prefix="/accounting/mission-notes", tags=["accounting"])

NC_VALUES = {"comptable"}  # « noir » (caisse sociale) retiré — toujours rattaché au journal comptable
# Modes de règlement à l'exécution du paiement (mêmes valeurs que les paiements d'achat,
# + « caisse_secondaire » = Caisse sociale, comme pour les notes de caisse). Les deux
# modes caisse restent rattachés au journal comptable (nc='comptable' toujours) — deux
# caisses physiques distinctes, pas une réintroduction du hors-comptes.
PAYMENT_METHODS = {"ov_permanent", "ov_ponctuel", "cheque", "caisse_sociale", "caisse_secondaire"}
# Caisse visée par l'avance, choisie dès la création (mêmes 2 clés que les
# modes caisse ci-dessus — pré-remplit le mode de règlement à l'exécution du
# paiement, qui reste modifiable si le contexte change).
CAISSE_VALUES = {"caisse_sociale", "caisse_secondaire"}
# Plafond réglementaire d'un règlement en Caisse comptable (mêmes 4 500 MAD
# que les notes de caisse) — ne s'applique pas aux modes bancaires.
CASH_REGISTER_MAX = 4500
# Statuts du circuit : saisie → approbation N+1 → exécution paiement.
STATUS_VALUES = {"pending", "approved", "rejected", "paid"}
# source_type de la ligne de journal de caisse générée par une note.
CASH_SOURCE = "mission_note"

# ── Pièce jointe au règlement (facture/reçu/autre + numéro) ─────────────────
BUCKET = "accounting"
SIGNED_URL_TTL = 60 * 60  # 1 heure
ATTACHMENT_KINDS = {"invoice", "receipt", "document"}
# Nombre maximal de colonnes-jour. Le modèle bébleo original en prévoyait 7
# (J1..J7) ; porté à 10 pour couvrir les missions un peu plus longues sans
# rendre les colonnes du PDF illisibles (au-delà, faire une 2e note).
MAX_DAYS = 10
# Clés d'article valides, dans l'ordre du modèle (dérivées du catalogue partagé).
MISSION_KEYS = [key for _, articles in MISSION_CATALOG for key, _ in articles]


def _require_read(user: CurrentUser) -> None:
    if user.is_validateur():
        return
    """Lecture des notes de frais : admin, comptable ou caissier."""
    if not user.can_read_accounting():
        raise HTTPException(403, "Accès comptabilité requis")


def _require_write(user: CurrentUser) -> None:
    """Saisie/modification : admin ou caissier (le comptable est en lecture seule)."""
    if not (user.can_access_accounting_full() or user.is_cashier()):
        raise HTTPException(403, "Saisie non autorisée")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_matrix(days, amounts) -> tuple[list[str], dict[str, list[float]], float]:
    """Normalise la matrice frais de mission :
      - `days`    : ≤ MAX_DAYS dates (chaînes 'AAAA-MM-JJ' ou '' pour une colonne sans date) ;
      - `amounts` : uniquement les clés d'article connues, chaque ligne alignée sur
                    la longueur de `days` (complétée/tronquée) ; les lignes tout à
                    zéro sont retirées pour garder le JSONB compact ;
      - `total`   : somme de toutes les cellules.
    """
    clean_days: list[str] = []
    for d in (days or [])[:MAX_DAYS]:
        clean_days.append(str(d).strip()[:10] if d else "")
    n = len(clean_days)

    clean_amounts: dict[str, list[float]] = {}
    total = 0.0
    src = amounts or {}
    for key in MISSION_KEYS:
        raw = src.get(key) or []
        row: list[float] = []
        for i in range(n):
            cell = raw[i] if i < len(raw) else None
            try:
                v = float(cell) if cell not in (None, "") else 0.0
            except Exception:
                v = 0.0
            v = round(v, 2)
            row.append(v)
            total += v
        if any(row):                       # ne stocke pas une ligne entièrement nulle
            clean_amounts[key] = row
    return clean_days, clean_amounts, round(total, 2)


def _enrich_authors(db: Client, rows: list[dict]) -> None:
    actor_ids = list({
        pid
        for r in rows
        for pid in (r.get("created_by"), r.get("approved_by"), r.get("paid_by"))
        if pid
    })
    names: dict[str, str] = {}
    if actor_ids:
        profs = db.from_("profiles").select("id, full_name, email").in_("id", actor_ids).execute().data or []
        names = {p["id"]: (p.get("full_name") or p.get("email") or "—") for p in profs}
    for r in rows:
        r["created_by_name"] = names.get(r.get("created_by"))
        r["approved_by_name"] = names.get(r.get("approved_by"))
        r["paid_by_name"] = names.get(r.get("paid_by"))


def _admin_ids(db: Client) -> list[str]:
    """Tous les comptes admin — destinataires des demandes d'approbation N+1."""
    # Admins + validateurs Comptabilité : tous ceux qui peuvent trancher.
    rows = db.from_("user_roles").select("user_id").in_("role", ["admin", "validateur"]).execute().data or []
    return list({r["user_id"] for r in rows if r.get("user_id")})


# ── Liaison au journal de caisse ─────────────────────────────────────────────
# Une note de frais de mission est un décaissement réel : on maintient une ligne
# 'sortie' au journal, clé sur (source_type='mission_note', source_id = id de la note).

def _cash_entry_fields(note: dict) -> dict:
    """Champs de la ligne de journal (sortie) dérivés d'une note de frais de mission.
    Le registre découle du MODE de règlement : chèque / OV → Journal des comptes,
    caisse comptable ou autre → Journal de caisse (cf. migration l36)."""
    from routers.accounting_cash_journal import resolve_channel

    presta = note.get("beneficiary_name") or None
    objet = (note.get("objet") or "").strip()
    action = f"Frais de mission — {presta}" if presta else "Frais de mission"
    if objet:
        action = f"{action} · {objet}"
    channel, mode = resolve_channel(note.get("payment_method"))
    return {
        # Comptabilisée à la date effective du décaissement (défaut : date de la note).
        "entry_date": note.get("payment_date") or note.get("note_date") or _today(),
        "type": "sortie",
        "action": action[:200],
        "prestataire": presta,
        "amount": float(note.get("total") or 0),
        "justificatif": note.get("reference"),
        "nc": "comptable",
        "channel": channel,
        "payment_mode": mode,
        "payment_ref": note.get("payment_reference"),
    }


def _sync_cash_entry(db: Client, note: dict, user_id: str) -> None:
    """Crée ou met à jour la ligne de journal de caisse liée à la note.
    Best-effort : une défaillance du journal ne doit pas bloquer la note."""
    try:
        fields = _cash_entry_fields(note)
        existing = (
            db.from_("cash_journal").select("id")
            .eq("source_type", CASH_SOURCE).eq("source_id", note["id"])
            .execute().data
        )
        if existing:
            db.from_("cash_journal").update(fields).eq("id", existing[0]["id"]).execute()
        else:
            db.from_("cash_journal").insert({
                **fields,
                "source_type": CASH_SOURCE,
                "source_id": note["id"],
                "created_by": user_id,
            }).execute()
    except Exception:
        pass


def _remove_cash_entry(db: Client, note_id: str) -> None:
    """Retire la ligne de journal de caisse liée à la note (à sa suppression)."""
    try:
        db.from_("cash_journal").delete().eq("source_type", CASH_SOURCE).eq("source_id", note_id).execute()
    except Exception:
        pass


@router.get("")
def list_notes(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    status: Optional[str] = None,
):
    """Historique des notes de frais de mission (plus récentes d'abord).
    `status` (optionnel) filtre le circuit : pending | approved | rejected | paid.
    L'onglet Paiements interroge `status=approved` (avances à régler)."""
    _require_read(user)
    query = db.from_("mission_notes").select("*")
    if status:
        if status not in STATUS_VALUES:
            raise HTTPException(400, "Statut invalide")
        query = query.eq("status", status)
    rows = (
        query
        .order("note_date", desc=True)
        .order("created_at", desc=True)
        .execute()
        .data or []
    )
    _enrich_authors(db, rows)
    total = sum(float(r.get("total") or 0) for r in rows)
    return {"items": rows, "count": len(rows), "total": round(total, 2)}


@router.post("")
def create_note(
    body: MissionNoteCreate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Crée une note de frais de mission (admin ou caissier)."""
    _require_write(user)
    if not (body.beneficiary_name or "").strip():
        raise HTTPException(400, "Le nom du bénéficiaire est obligatoire.")
    if body.caisse not in CAISSE_VALUES:
        raise HTTPException(400, "Caisse invalide (caisse_sociale | caisse_secondaire).")
    days, amounts, total = _clean_matrix(body.days, body.amounts)
    row = {
        "note_date": body.note_date or _today(),
        "beneficiary_name": body.beneficiary_name.strip(),
        "beneficiary_cin": (body.beneficiary_cin or "").strip() or None,
        "accompanied_by": (body.accompanied_by or "").strip() or None,
        "objet": (body.objet or "").strip() or None,
        "mission_from": body.mission_from or None,
        "mission_to": body.mission_to or None,
        "accorded_by": (body.accorded_by or "").strip() or None,
        "days": days,
        "amounts": amounts,
        "total": total,
        "nc": "comptable",
        "caisse": body.caisse,
        "comment": (body.comment or "").strip() or None,
        "created_by": user.id,
    }
    try:
        res = db.from_("mission_notes").insert(row).execute()
    except Exception as e:
        # Migration l51 (colonne caisse) pas encore exécutée côté Supabase :
        # on retombe sur la création sans caisse plutôt que de bloquer tout
        # enregistrement d'une note de frais de mission.
        msg = str(e)
        if "caisse" in msg and ("does not exist" in msg or "Could not find" in msg or "schema cache" in msg):
            row.pop("caisse", None)
            res = db.from_("mission_notes").insert(row).execute()
        else:
            raise
    note = res.data[0] if res.data else row
    # Circuit : la note naît « en attente » d'approbation N+1. AUCUNE ligne de journal
    # n'est créée ici — la comptabilisation n'a lieu qu'à l'exécution du paiement (/pay).
    amount_str = f"{total:,.2f} MAD".replace(",", " ").replace(".", ",")
    admins = [a for a in _admin_ids(db) if a != user.id]  # pas l'auteur lui-même
    notify_users(
        db, admins,
        title="Frais de mission à approuver 🧳",
        message=f"{note.get('reference') or 'Note'} — {row['beneficiary_name']} · {amount_str} en attente de validation N+1.",
        type="info",
        link=f"/dashboard/accounting?tab=validations&focus={note.get('id')}",
    )
    log_audit(db, user.id, "mission_note.create", "mission_note", note.get("id"),
              {"reference": note.get("reference"), "total": total, "status": "pending"})
    return note


@router.patch("/{note_id}")
def update_note(
    note_id: str,
    body: MissionNoteUpdate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Modifie une note de frais de mission (admin ou caissier), tant qu'elle est en attente."""
    _require_write(user)
    rows = db.from_("mission_notes").select("id, status, days, amounts").eq("id", note_id).execute().data
    if not rows:
        raise HTTPException(404, "Note introuvable")
    if rows[0].get("status") not in (None, "pending"):
        raise HTTPException(400, "Note déjà traitée (approuvée / rejetée / payée) : modification impossible.")

    data = body.model_dump(exclude_unset=True)
    updates: dict = {}
    for k in ("note_date", "mission_from", "mission_to"):
        if k in data:
            updates[k] = data[k] or None
    for k in ("beneficiary_cin", "accompanied_by", "objet", "accorded_by", "comment"):
        if k in data:
            updates[k] = (data[k] or "").strip() or None
    if "beneficiary_name" in data:
        name = (data["beneficiary_name"] or "").strip()
        if not name:
            raise HTTPException(400, "Le nom du bénéficiaire est obligatoire.")
        updates["beneficiary_name"] = name
    if "nc" in data:
        updates["nc"] = "comptable"
    if "caisse" in data:
        if data["caisse"] not in CAISSE_VALUES:
            raise HTTPException(400, "Caisse invalide (caisse_sociale | caisse_secondaire).")
        updates["caisse"] = data["caisse"]
    if "days" in data or "amounts" in data:
        # Recalcul complet de la matrice : on repart des valeurs fournies, ou des
        # valeurs stockées pour la partie non transmise.
        days_src = data["days"] if "days" in data else rows[0].get("days")
        amounts_src = data["amounts"] if "amounts" in data else rows[0].get("amounts")
        days, amounts, total = _clean_matrix(days_src, amounts_src)
        updates["days"] = days
        updates["amounts"] = amounts
        updates["total"] = total

    if not updates:
        return db.from_("mission_notes").select("*").eq("id", note_id).execute().data[0]

    updates["updated_at"] = _now()
    res = db.from_("mission_notes").update(updates).eq("id", note_id).execute()
    note = res.data[0] if res.data else None
    # Pas de ligne de journal tant que la note n'est pas payée : rien à répercuter ici.
    log_audit(db, user.id, "mission_note.update", "mission_note", note_id, {"fields": list(updates.keys())})
    return note or {"id": note_id, **updates}


@router.delete("/{note_id}")
def delete_note(
    note_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Supprime une note de frais de mission. Le caissier ne peut supprimer qu'une
    note en attente ou rejetée ; l'admin peut supprimer une note payée (la ligne de
    journal de caisse liée est alors retirée)."""
    _require_write(user)
    rows = db.from_("mission_notes").select("id, status").eq("id", note_id).execute().data
    if not rows:
        raise HTTPException(404, "Note introuvable")
    status = rows[0].get("status") or "pending"
    if status in ("approved", "paid") and not user.can_access_accounting_full():
        raise HTTPException(403, "Seul un administrateur peut supprimer une note approuvée ou payée.")
    db.from_("mission_notes").delete().eq("id", note_id).execute()
    _remove_cash_entry(db, note_id)
    # Idem pour la pièce au registre des règlements (note réglée par chèque / virement).
    from routers.accounting_cheques import unregister_source
    unregister_source(db, source_type=CASH_SOURCE, source_id=note_id, user_id=user.id)
    log_audit(db, user.id, "mission_note.delete", "mission_note", note_id, {"status": status})
    return {"ok": True}


# ── Circuit d'approbation N+1 + exécution du paiement ────────────────────────

def _load_note(db: Client, note_id: str) -> dict:
    rows = db.from_("mission_notes").select("*").eq("id", note_id).execute().data
    if not rows:
        raise HTTPException(404, "Note introuvable")
    return rows[0]


@router.post("/{note_id}/approve")
def approve_note(
    note_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Approbation N+1 (admin) : la note passe « approuvée », prête à être payée
    dans l'onglet Paiements. Aucune comptabilisation encore (au paiement)."""
    if not user.can_validate_accounting():
        raise HTTPException(403, "Approbation réservée à l'administration (N+1).")
    note = _load_note(db, note_id)
    if (note.get("status") or "pending") != "pending":
        raise HTTPException(400, f"Note déjà {note.get('status')}.")
    updates = {
        "status": "approved",
        "approved_by": user.id,
        "approved_at": _now(),
        "rejection_reason": None,
        "updated_at": _now(),
    }
    res = db.from_("mission_notes").update(updates).eq("id", note_id).execute()
    if note.get("created_by"):
        notify_users(
            db, [note["created_by"]],
            title="Frais de mission approuvés ✅",
            message=f"{note.get('reference') or 'Votre note de frais'} a été validée. Elle peut être réglée.",
            type="success",
            link=f"/dashboard/accounting?tab=mission_notes&focus={note_id}",
        )
    log_audit(db, user.id, "mission_note.approve", "mission_note", note_id, {"reference": note.get("reference")})
    return res.data[0] if res.data else {"id": note_id, **updates}


@router.post("/{note_id}/reject")
def reject_note(
    note_id: str,
    body: ApprovalReject,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Rejet N+1 (admin) avec motif obligatoire ; notifie l'initiateur."""
    if not user.can_validate_accounting():
        raise HTTPException(403, "Rejet réservé à l'administration (N+1).")
    comment = (body.comment or "").strip()
    if not comment:
        raise HTTPException(400, "Le motif du rejet est obligatoire.")
    note = _load_note(db, note_id)
    if (note.get("status") or "pending") != "pending":
        raise HTTPException(400, f"Note déjà {note.get('status')}.")
    updates = {
        "status": "rejected",
        "rejection_reason": comment,
        "approved_by": user.id,
        "approved_at": _now(),
        "updated_at": _now(),
    }
    res = db.from_("mission_notes").update(updates).eq("id", note_id).execute()
    if note.get("created_by"):
        notify_users(
            db, [note["created_by"]],
            title="Frais de mission rejetés ⛔",
            message=f"{note.get('reference') or 'Votre note de frais'} a été rejetée. Motif : {comment}",
            type="error",
            link=f"/dashboard/accounting?tab=mission_notes&focus={note_id}",
        )
    log_audit(db, user.id, "mission_note.reject", "mission_note", note_id, {"comment": comment})
    return res.data[0] if res.data else {"id": note_id, **updates}


@router.post("/{note_id}/pay")
def pay_note(
    note_id: str,
    body: CashNotePay,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Exécution du paiement (admin) d'une avance APPROUVÉE : enregistre le
    décaissement et le COMPTABILISE (ligne 'sortie' au journal de caisse)."""
    if not user.can_access_accounting_full():
        raise HTTPException(403, "L'exécution du paiement est réservée à l'administration.")
    if body.payment_method not in PAYMENT_METHODS:
        raise HTTPException(400, "Mode de règlement invalide.")
    note = _load_note(db, note_id)
    if body.payment_method in CAISSE_VALUES and float(note.get("total") or 0) > CASH_REGISTER_MAX:
        raise HTTPException(400, f"Un règlement en caisse ne peut pas dépasser {CASH_REGISTER_MAX} MAD.")
    status = note.get("status") or "pending"
    if status == "paid":
        raise HTTPException(400, "Note déjà payée.")
    if status != "approved":
        raise HTTPException(400, "La note doit être approuvée (N+1) avant paiement.")
    updates = {
        "status": "paid",
        "paid_by": user.id,
        "payment_method": body.payment_method,
        "payment_reference": (body.payment_reference or "").strip() or None,
        "payment_date": body.payment_date or _today(),
    }

    # Règlement par DÉCAISSEMENT BANCAIRE (chèque, versement, virement, OV) →
    # seconde validation N+1 (migrations l37, l38) : la note reste 'approved' et
    # n'est ni décaissée ni comptabilisée avant approbation.
    from routers.accounting_cheques import validation_mode, defer_bank_payment
    mode = validation_mode(body.payment_method)
    if mode:
        return defer_bank_payment(
            db,
            user=user,
            kind="mission_note",
            mode=mode,
            data={"note_id": note_id, "updates": updates},
            amount=float(note.get("total") or 0),
            counterparty=note.get("beneficiary_name"),
            label=f"Frais de mission {note.get('reference') or ''}".strip(),
            cheque_number=body.payment_reference,
            issue_date=updates["payment_date"],
        )

    return commit_note_payment(db, note_id, updates, user.id)


def commit_note_payment(db: Client, note_id: str, updates: dict, user_id: str) -> dict:
    """Décaisse et comptabilise effectivement la note de frais.

    Chemin UNIQUE de comptabilisation — appelé directement hors décaissement bancaire, et rejoué
    à l'identique par la validation N+1 des décaissements bancaires (cf.
    routers/accounting_cheques.execute_pending_payment). L'horodatage est posé
    ici : le paiement est effectif à la validation, pas à la soumission."""
    note = _load_note(db, note_id)
    updates = {**updates, "paid_at": _now(), "updated_at": _now()}
    res = db.from_("mission_notes").update(updates).eq("id", note_id).execute()
    paid = res.data[0] if res.data else {**note, **updates}
    # Comptabilisation : décaissement réel → ligne 'sortie' au journal de caisse.
    _sync_cash_entry(db, paid, user_id)
    if note.get("created_by") and note["created_by"] != user_id:
        notify_users(
            db, [note["created_by"]],
            title="Frais de mission payés 💸",
            message=f"{note.get('reference') or 'Votre note de frais'} a été réglée et comptabilisée.",
            type="success",
            link=f"/dashboard/accounting?tab=mission_notes&focus={note_id}",
        )
    log_audit(db, user_id, "mission_note.pay", "mission_note", note_id,
              {"reference": note.get("reference"), "method": updates.get("payment_method"),
               "total": note.get("total")})
    return paid


@router.get("/{note_id}/pdf")
def export_note_pdf(
    note_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Génère le PDF de la note de frais de mission (modèle bébleo)."""
    _require_read(user)
    rows = db.from_("mission_notes").select("*").eq("id", note_id).execute().data
    if not rows:
        raise HTTPException(404, "Note introuvable")
    note = rows[0]
    pdf_bytes = render_mission_note_pdf(note)
    filename = f"Note_frais_mission_{note.get('reference') or str(note.get('id'))[:8]}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ── Pièces justificatives (scan) de l'avance ─────────────────────────────────
@router.get("/{note_id}/attachments")
def list_note_attachments(
    note_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)
    rows = (
        db.from_("accounting_attachments")
        .select("id, kind, reference_number, file_name, file_type, file_size, created_at")
        .eq("entity_type", CASH_SOURCE).eq("entity_id", note_id)
        .order("created_at", desc=True).execute().data or []
    )
    return rows


@router.post("/{note_id}/attachments")
async def upload_note_attachment(
    note_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    file: UploadFile,
    kind: Annotated[str, Form()] = "receipt",
    reference_number: Annotated[Optional[str], Form()] = None,
):
    _require_write(user)
    if kind not in ATTACHMENT_KINDS:
        raise HTTPException(400, f"Invalid kind. Use one of: {', '.join(ATTACHMENT_KINDS)}")
    _load_note(db, note_id)

    data, ext = await validate_and_read(file)
    file_path = f"{CASH_SOURCE}/{note_id}/{uuid.uuid4().hex}.{ext}"
    try:
        db.storage.from_(BUCKET).upload(file_path, data, {"content-type": file.content_type})
    except Exception as e:
        raise HTTPException(500, f"Failed to store file: {str(e)}")

    res = db.from_("accounting_attachments").insert({
        "entity_type": CASH_SOURCE,
        "entity_id": note_id,
        "kind": kind,
        "reference_number": (reference_number or "").strip() or None,
        "file_path": file_path,
        "file_name": file.filename or "document",
        "file_type": file.content_type,
        "file_size": len(data),
        "uploaded_by": user.id,
    }).execute()
    new_attachment = res.data[0]
    log_audit(db, user.id, "mission_note.attachment.upload", "mission_note", note_id,
              {"kind": kind, "file_name": file.filename, "reference_number": reference_number})
    from routers.accounting_cash_journal import sync_source_piece
    sync_source_piece(db, source_type=CASH_SOURCE, source_id=note_id, update_nc=False)
    return new_attachment


@router.get("/attachments/{attachment_id}/download")
def download_note_attachment(
    attachment_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)
    rows = (
        db.from_("accounting_attachments").select("*")
        .eq("id", attachment_id).eq("entity_type", CASH_SOURCE)
        .execute().data
    )
    if not rows:
        raise HTTPException(404, "Not found")
    signed = db.storage.from_(BUCKET).create_signed_url(rows[0]["file_path"], SIGNED_URL_TTL)
    return {"signed_url": signed.get("signedURL") or signed.get("signed_url"), "file_name": rows[0]["file_name"]}


@router.delete("/attachments/{attachment_id}")
def delete_note_attachment(
    attachment_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_write(user)
    rows = (
        db.from_("accounting_attachments").select("*")
        .eq("id", attachment_id).eq("entity_type", CASH_SOURCE)
        .execute().data
    )
    if not rows:
        raise HTTPException(404, "Not found")
    try:
        db.storage.from_(BUCKET).remove([rows[0]["file_path"]])
    except Exception:
        pass
    db.from_("accounting_attachments").delete().eq("id", attachment_id).execute()
    log_audit(db, user.id, "mission_note.attachment.delete", "mission_note", rows[0]["entity_id"])
    from routers.accounting_cash_journal import sync_source_piece
    sync_source_piece(db, source_type=CASH_SOURCE, source_id=rows[0]["entity_id"], update_nc=False)
    return {"ok": True}
