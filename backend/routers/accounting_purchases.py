import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, Form, Response
from typing import Annotated, Optional
from supabase import Client
from deps import get_current_user, get_db, CurrentUser
from models import PurchaseUpdate
from utils.audit import log_audit
from utils.uploads import validate_and_read
from utils.pdf_generators import render_purchase_order_pdf

router = APIRouter(prefix="/accounting/purchases", tags=["accounting"])

BUCKET = "accounting"
SIGNED_URL_TTL = 60 * 60  # 1 hour
ATTACHMENT_KINDS = {"quotation", "invoice", "receipt", "document"}


def _require_read(user: CurrentUser) -> None:
    """Lecture : plein accès Comptabilité ou validateur (pour pouvoir trancher)."""
    if not user.can_view_accounting_all():
        raise HTTPException(403, "Admin only")


def _require_validate(user: CurrentUser) -> None:
    if not user.can_validate_accounting():
        raise HTTPException(403, "Validation réservée à l'administration / au validateur.")


def _require_admin(user: CurrentUser) -> None:
    if not user.can_access_accounting_full():
        raise HTTPException(403, "Admin only")


# ------------------------------------------------------------------
# Livraisons : une commande est suivie jusqu'à sa réception effective.
# Le statut n'est pas stocké — il se déduit des réceptions enregistrées
# (table purchase_receptions), pour rester juste même après une correction
# ou une suppression de réception.
# ------------------------------------------------------------------
DELIVERY_STATUSES = {"pending", "partial", "received"}
DELIVERY_LABELS = {
    "pending": "En attente de livraison",
    "partial": "Livraison partielle",
    "received": "Livré",
}


def _delivery_status(ordered: float, received: float) -> str:
    if received <= 0:
        return "pending"
    if received + 1e-9 < ordered:
        return "partial"
    return "received"


def _reception_counts_as_received(r: dict) -> bool:
    """Une réception compte-t-elle comme reçue (statut de livraison, reste à
    livrer, entrée en stock) ?

    - « Retourné » ne compte JAMAIS : la marchandise est repartie chez le
      fournisseur, quel que soit son validation_status (y compris les lignes
      créées avant L60, rétro-basculées en 'auto' — le bug visible était
      justement une livraison « Retourné » affichée comme « Livré »).
    - Une anomalie (non conforme) encore « en attente » ou « rejetée » ne
      compte pas non plus — seule une anomalie validée (acceptée) ou une
      réception conforme (validation_status='auto') compte."""
    if r.get("quality_status") == "retourne":
        return False
    return r.get("validation_status") not in ("pending", "rejected")


def _receptions_by_purchase(db: Client, purchase_ids: list[str]) -> dict:
    """Cumul des réceptions par commande, en une seule requête."""
    if not purchase_ids:
        return {}
    try:
        rows = (
            db.from_("purchase_receptions")
            .select("purchase_id, received_quantity, quality_status, received_at, validation_status")
            .in_("purchase_id", purchase_ids)
            .execute()
            .data or []
        )
    except Exception:
        # Migration L60 non passée — pas de colonne validation_status, on
        # retombe sur le comportement historique (tout compte comme reçu).
        rows = (
            db.from_("purchase_receptions")
            .select("purchase_id, received_quantity, quality_status, received_at")
            .in_("purchase_id", purchase_ids)
            .execute()
            .data or []
        )
    agg: dict = {}
    for r in rows:
        pid = r.get("purchase_id")
        if not pid:
            continue
        a = agg.setdefault(pid, {
            "received_quantity": 0.0,
            "receptions_count": 0,
            "last_reception_at": None,
            "has_quality_issue": False,
        })
        if _reception_counts_as_received(r):
            a["received_quantity"] += float(r.get("received_quantity") or 0)
        a["receptions_count"] += 1
        at = r.get("received_at")
        if at and (a["last_reception_at"] is None or at > a["last_reception_at"]):
            a["last_reception_at"] = at
        if (r.get("quality_status") or "conforme") != "conforme":
            a["has_quality_issue"] = True
    return agg


@router.get("")
def list_purchases(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    q: Optional[str] = None,
    purchase_number: Optional[str] = None,
    category_id: Optional[str] = None,
    supplier_id: Optional[str] = None,
    payment_status: Optional[str] = None,
    delivery_status: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    sort_by: str = "purchase_date",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 25,
):
    _require_read(user)

    allowed_sort = {"purchase_date", "total_incl_vat", "title", "created_at"}
    if sort_by not in allowed_sort:
        sort_by = "purchase_date"
    page = max(1, page)
    page_size = max(1, min(100, page_size))

    def apply_filters(query):
        if q:
            query = query.ilike("title", f"%{q}%")
        if purchase_number:
            query = query.ilike("purchase_number", f"%{purchase_number}%")
        if category_id:
            query = query.eq("category_id", category_id)
        if supplier_id:
            query = query.eq("supplier_id", supplier_id)
        if payment_status:
            query = query.eq("payment_status", payment_status)
        if date_from:
            query = query.gte("purchase_date", date_from)
        if date_to:
            query = query.lte("purchase_date", date_to)
        if min_amount is not None:
            query = query.gte("total_incl_vat", min_amount)
        if max_amount is not None:
            query = query.lte("total_incl_vat", max_amount)
        return query

    query = apply_filters(db.from_("purchases").select(
        "*, accounting_categories(name), suppliers(company_name)", count="exact"
    ))

    # Le statut de livraison est calculé : on ne peut pas le filtrer en SQL.
    # On résout d'abord le périmètre (id + quantité commandée), puis on restreint
    # la requête paginée aux commandes retenues — sinon le total serait faux.
    if delivery_status:
        if delivery_status not in DELIVERY_STATUSES:
            raise HTTPException(400, "Invalid delivery_status")
        scope = apply_filters(db.from_("purchases").select("id, quantity")).execute().data or []
        agg_all = _receptions_by_purchase(db, [r["id"] for r in scope])
        keep = [
            r["id"] for r in scope
            if _delivery_status(
                float(r.get("quantity") or 0),
                (agg_all.get(r["id"]) or {}).get("received_quantity", 0.0),
            ) == delivery_status
        ]
        if not keep:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        query = query.in_("id", keep)

    start = (page - 1) * page_size
    res = query.order(sort_by, desc=(sort_dir == "desc")).range(start, start + page_size - 1).execute()
    items = res.data or []
    agg = _receptions_by_purchase(db, [p["id"] for p in items])

    out = []
    for p in items:
        a = agg.get(p["id"]) or {}
        received = float(a.get("received_quantity") or 0)
        status = _delivery_status(float(p.get("quantity") or 0), received)
        out.append({
            **{k: v for k, v in p.items() if k not in ("accounting_categories", "suppliers")},
            "category_name": (p.get("accounting_categories") or {}).get("name"),
            "supplier_name": (p.get("suppliers") or {}).get("company_name"),
            "received_quantity": received,
            "receptions_count": a.get("receptions_count") or 0,
            "last_reception_at": a.get("last_reception_at"),
            "has_quality_issue": bool(a.get("has_quality_issue")),
            "delivery_status": status,
            "delivery_status_label": DELIVERY_LABELS[status],
        })

    return {
        "items": out,
        "total": res.count or 0,
        "page": page,
        "page_size": page_size,
    }


@router.get("/{purchase_id}")
def get_purchase(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)
    rows = (
        db.from_("purchases")
        .select("*, accounting_categories(name), suppliers(company_name)")
        .eq("id", purchase_id)
        .execute()
        .data
    )
    if not rows:
        raise HTTPException(404, "Not found")
    p = rows[0]
    attachments = (
        db.from_("accounting_attachments")
        .select("id, kind, file_name, file_type, file_size, created_at")
        .eq("entity_type", "purchase")
        .eq("entity_id", purchase_id)
        .order("created_at", desc=True)
        .execute()
        .data or []
    )
    a = _receptions_by_purchase(db, [purchase_id]).get(purchase_id) or {}
    received = float(a.get("received_quantity") or 0)
    status = _delivery_status(float(p.get("quantity") or 0), received)
    return {
        **{k: v for k, v in p.items() if k not in ("accounting_categories", "suppliers")},
        "category_name": (p.get("accounting_categories") or {}).get("name"),
        "supplier_name": (p.get("suppliers") or {}).get("company_name"),
        "attachments": attachments,
        "received_quantity": received,
        "receptions_count": a.get("receptions_count") or 0,
        "last_reception_at": a.get("last_reception_at"),
        "has_quality_issue": bool(a.get("has_quality_issue")),
        "delivery_status": status,
        "delivery_status_label": DELIVERY_LABELS[status],
    }


@router.patch("/{purchase_id}")
def update_purchase(
    purchase_id: str,
    body: PurchaseUpdate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    existing = db.from_("purchases").select("valide_comptable_at, valide_responsable_at").eq("id", purchase_id).execute().data
    if not existing:
        raise HTTPException(404, "Not found")
    if (existing[0].get("valide_comptable_at") or existing[0].get("valide_responsable_at")) and not user.is_admin():
        raise HTTPException(403, "Cette commande a déjà été validée — seul un administrateur peut la modifier.")
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if not updates:
        raise HTTPException(400, "No fields to update")
    if "payment_status" in updates and updates["payment_status"] not in ("pending", "partially_paid", "paid"):
        raise HTTPException(400, "Invalid payment_status")

    res = db.from_("purchases").update(updates).eq("id", purchase_id).execute()
    if not res.data:
        raise HTTPException(404, "Not found")
    log_audit(db, user.id, "purchase.update", "purchase", purchase_id, updates)
    return res.data[0]


@router.delete("/{purchase_id}")
def delete_purchase(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    existing = db.from_("purchases").select("valide_comptable_at, valide_responsable_at").eq("id", purchase_id).execute().data
    if not existing:
        raise HTTPException(404, "Not found")
    if (existing[0].get("valide_comptable_at") or existing[0].get("valide_responsable_at")) and not user.is_admin():
        raise HTTPException(403, "Cette commande a déjà été validée — seul un administrateur peut la supprimer.")
    attachments = (
        db.from_("accounting_attachments")
        .select("file_path")
        .eq("entity_type", "purchase")
        .eq("entity_id", purchase_id)
        .execute()
        .data or []
    )
    if attachments:
        try:
            db.storage.from_(BUCKET).remove([a["file_path"] for a in attachments])
        except Exception:
            pass
        db.from_("accounting_attachments").delete().eq("entity_type", "purchase").eq("entity_id", purchase_id).execute()

    db.from_("purchases").delete().eq("id", purchase_id).execute()
    log_audit(db, user.id, "purchase.delete", "purchase", purchase_id)
    return {"ok": True}


# ── Commande : validation unique (admin N+1) + alimentation du journal ───────

@router.post("/{purchase_id}/validate-order")
def validate_order(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Validation UNIQUE de la commande (admin). Émet la commande et met la DA à
    'commande_emise'. La nature (caisse sociale / comptable) N'EST PLUS fixée ici :
    elle est décidée paiement par paiement dans l'onglet Paiements, où chaque
    décaissement réel est inscrit au journal de caisse avec sa propre nature. Le
    journal de caisse n'est donc PAS alimenté à l'émission (ce serait un engagement,
    pas un décaissement réel, et cela double-compterait les paiements)."""
    _require_validate(user)

    rows = (
        db.from_("purchases")
        .select("id, valide_responsable_at, purchase_request_id, total_incl_vat, supplier_id, title, purchase_number")
        .eq("id", purchase_id).execute().data
    )
    if not rows:
        raise HTTPException(404, "Not found")
    p = rows[0]
    if p.get("valide_responsable_at"):
        raise HTTPException(400, "Commande déjà validée.")

    # L'échéancier de paiement est obligatoire et doit couvrir exactement le
    # montant de la commande AVANT de valider/émettre — une fois émise, il est
    # verrouillé (INSTALLMENT_EDIT_ALLOWED), donc c'est la dernière occasion
    # de le corriger. Sans cette porte, une commande pouvait être émise sans
    # aucun mode de règlement planifié, ou avec un total qui ne colle plus.
    pr_id = p.get("purchase_request_id")
    if pr_id:
        installments = (
            db.from_("purchase_installments").select("amount")
            .eq("purchase_request_id", pr_id).execute().data or []
        )
        if not installments:
            raise HTTPException(
                400,
                "Aucun échéancier de paiement n'est planifié pour cette commande. "
                "Renseignez le mode & l'échéancier de règlement avant de valider.",
            )
        planned_total = sum(float(r.get("amount") or 0) for r in installments)
        order_total = float(p.get("total_incl_vat") or 0)
        if abs(planned_total - order_total) > 0.01:
            ecart = planned_total - order_total
            verbe = "dépasse" if ecart > 0 else "est inférieur à"
            raise HTTPException(
                400,
                f"L'échéancier planifié ({planned_total:.2f} MAD) {verbe} le montant de la commande "
                f"({order_total:.2f} MAD) — écart de {abs(ecart):.2f} MAD. Corrigez l'échéancier avant "
                f"de valider : une fois la commande émise, il ne sera plus modifiable.",
            )

    now = datetime.now(timezone.utc).isoformat()
    # On pose les deux marqueurs en une fois (compat. avec l'affichage existant).
    res = db.from_("purchases").update({
        "valide_responsable_by": user.id, "valide_responsable_at": now,
        "valide_comptable_by": user.id, "valide_comptable_at": now,
    }).eq("id", purchase_id).execute()

    # DA liée → commande émise (sans axe n/c global : il est porté par chaque
    # jalon de l'échéancier et par chaque paiement effectif).
    pr_id = p.get("purchase_request_id")
    if pr_id:
        db.from_("purchase_requests").update({
            "status": "commande_emise",
        }).eq("id", pr_id).execute()
        log_audit(db, user.id, "purchase_request.order_emitted", "purchase_request", pr_id,
                  {"purchase_id": purchase_id})

    log_audit(db, user.id, "purchase.validate_order", "purchase", purchase_id, {})
    return res.data[0]


# ── Échéancier de paiement (lecture — rattaché à la DA) ─────────────────────
# La saisie/édition se fait sur la DA (accounting_purchase_requests, en amont de
# la consultation). Ce GET reste pour les vues indexées par bon de commande
# (onglet Paiements) : il résout la DA liée et renvoie son échéancier.

@router.get("/{purchase_id}/installments")
def list_installments(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Échéancier prévisionnel du bon de commande, résolu via la DA liée
    (lecture ouverte aux utilisateurs authentifiés)."""
    p_rows = db.from_("purchases").select("purchase_request_id").eq("id", purchase_id).execute().data
    pr_id = p_rows[0].get("purchase_request_id") if p_rows else None
    if not pr_id:
        return []
    rows = (
        db.from_("purchase_installments").select("*")
        .eq("purchase_request_id", pr_id).order("rank").execute().data
    ) or []
    return rows


# ── Attachments ────────────────────────────────────────────────────────────

@router.post("/{purchase_id}/attachments")
async def upload_attachment(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    file: UploadFile,
    kind: Annotated[str, Form()] = "document",
):
    _require_admin(user)
    if kind not in ATTACHMENT_KINDS:
        raise HTTPException(400, f"Invalid kind. Use one of: {', '.join(ATTACHMENT_KINDS)}")

    purchase = db.from_("purchases").select("id").eq("id", purchase_id).execute().data
    if not purchase:
        raise HTTPException(404, "Purchase not found")

    data, ext = await validate_and_read(file)
    file_path = f"purchase/{purchase_id}/{uuid.uuid4().hex}.{ext}"

    try:
        db.storage.from_(BUCKET).upload(file_path, data, {"content-type": file.content_type})
    except Exception as e:
        raise HTTPException(500, f"Failed to store file: {str(e)}")

    res = db.from_("accounting_attachments").insert({
        "entity_type": "purchase",
        "entity_id": purchase_id,
        "kind": kind,
        "file_path": file_path,
        "file_name": file.filename or "document",
        "file_type": file.content_type,
        "file_size": len(data),
        "uploaded_by": user.id,
    }).execute()
    new_attachment = res.data[0]
    log_audit(db, user.id, "purchase.attachment.upload", "purchase", purchase_id, {"kind": kind, "file_name": file.filename})
    return new_attachment


@router.get("/attachments/{attachment_id}/download")
def download_attachment(
    attachment_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)
    rows = db.from_("accounting_attachments").select("*").eq("id", attachment_id).execute().data
    if not rows:
        raise HTTPException(404, "Not found")
    signed = db.storage.from_(BUCKET).create_signed_url(rows[0]["file_path"], SIGNED_URL_TTL)
    return {"signed_url": signed.get("signedURL") or signed.get("signed_url"), "file_name": rows[0]["file_name"]}


@router.delete("/attachments/{attachment_id}")
def delete_attachment(
    attachment_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_admin(user)
    rows = db.from_("accounting_attachments").select("*").eq("id", attachment_id).execute().data
    if not rows:
        raise HTTPException(404, "Not found")
    try:
        db.storage.from_(BUCKET).remove([rows[0]["file_path"]])
    except Exception:
        pass
    db.from_("accounting_attachments").delete().eq("id", attachment_id).execute()
    log_audit(db, user.id, "purchase.attachment.delete", "purchase", rows[0]["entity_id"])
    return {"ok": True}


# ── Dashboard summary ───────────────────────────────────────────────────────

@router.get("/dashboard/summary")
async def dashboard_summary(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)

    purchases = (
        db.from_("purchases").select("total_incl_vat, payment_status, purchase_date").execute().data or []
    )
    now = datetime.now(timezone.utc)
    month_prefix = now.strftime("%Y-%m")

    total_purchases = len(purchases)
    total_amount = sum(p["total_incl_vat"] or 0 for p in purchases)
    total_paid = sum(p["total_incl_vat"] or 0 for p in purchases if p["payment_status"] == "paid")
    total_unpaid = sum(
        p["total_incl_vat"] or 0 for p in purchases if p["payment_status"] in ("pending", "partially_paid")
    )
    monthly_amount = sum(
        p["total_incl_vat"] or 0 for p in purchases if (p["purchase_date"] or "").startswith(month_prefix)
    )

    supplier_count = len(db.from_("suppliers").select("id").execute().data or [])

    return {
        "total_purchases": total_purchases,
        "total_purchases_amount": total_amount,
        "total_paid": total_paid,
        "total_unpaid": total_unpaid,
        "monthly_expenses": monthly_amount,
        "supplier_count": supplier_count,
        "purchase_request_count": total_purchases,
    }


@router.get("/{purchase_id}/pdf")
def export_purchase_pdf(
    purchase_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    _require_read(user)
    p_rows = db.from_("purchases").select("*").eq("id", purchase_id).execute().data
    if not p_rows:
        raise HTTPException(404, "Achat introuvable")
    purchase = p_rows[0]

    supplier = {}
    if purchase.get("supplier_id"):
        s_rows = db.from_("suppliers").select("*").eq("id", purchase["supplier_id"]).execute().data
        if s_rows:
            supplier = s_rows[0]

    # Toutes les informations du bon de commande proviennent de la DA liée.
    pr = None
    if purchase.get("purchase_request_id"):
        pr_rows = (
            db.from_("purchase_requests").select("*")
            .eq("id", purchase["purchase_request_id"]).execute().data
        )
        if pr_rows:
            pr = pr_rows[0]

    # Devis retenu → sert à reporter la livraison sur le bon de commande.
    quote = None
    if purchase.get("purchase_request_id"):
        q_rows = (
            db.from_("quotations").select("*")
            .eq("purchase_request_id", purchase["purchase_request_id"])
            .eq("retenu", True).limit(1).execute().data
        )
        if q_rows:
            quote = q_rows[0]

    # Échéancier prévisionnel (rattaché à la DA) → reporté sur le bon de commande.
    installments = []
    if purchase.get("purchase_request_id"):
        installments = (
            db.from_("purchase_installments").select("*")
            .eq("purchase_request_id", purchase["purchase_request_id"]).order("rank").execute().data
        ) or []

    pdf_bytes = render_purchase_order_pdf(purchase, supplier, pr, quote, installments)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=Bon_de_commande_{purchase.get('purchase_number', 'CMD')}.pdf"
        }
    )

