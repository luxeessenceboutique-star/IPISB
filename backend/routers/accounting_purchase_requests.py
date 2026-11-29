import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from typing import Annotated, Optional
from pydantic import BaseModel
from supabase import Client
from deps import get_current_user, get_db, CurrentUser
from security import sanitize_filter_term
from models import PurchaseRequestCreate, PurchaseRequestUpdate, DecisionInput, QuoteSelectInput, PurchaseInstallmentsReplace
from permissions import Channel, channel_for
from utils.audit import log_audit
from utils.pdf_generators import render_purchase_request_pdf
from utils.uploads import validate_and_read

router = APIRouter(prefix="/accounting/purchase-requests", tags=["accounting"])

BUCKET = "accounting"
SIGNED_URL_TTL = 60 * 60  # 1 heure — même bucket que les pièces jointes de devis

REQUEST_TYPES = {"nouveau_besoin", "renouvellement"}
ASSET_CATEGORIES = {"consommable", "equipement", "locaux", "service"}
# Critères de conformité standard (cases à cocher).
CONFORMITY_CRITERIA = {"frais", "congele", "scelle", "peremption", "certificat", "qhse"}
DECISIONS = {"validation", "retour", "annulation"}
# Statut résultant d'une décision (besoin ou devis)
_DECISION_STATUS = {"retour": "retournee", "annulation": "annulee"}
# Statuts « figés » : on n'édite plus la DA
LOCKED_STATUSES = {"commande_emise", "annulee"}
# Modes de règlement d'une échéance. « Autre » retiré ; « caisse_sociale »
# renommée Caisse comptable et rattachée au journal comptable (tous les modes
# sont désormais de nature comptable — plus de distinction « noir »).
INSTALLMENT_MODES = {"ov_permanent", "ov_ponctuel", "cheque", "caisse_sociale"}
# Plafond réglementaire d'un règlement en Caisse comptable (mêmes 4 500 MAD que
# les notes de caisse) — ne s'applique pas aux modes bancaires (chèque, OV).
CASH_REGISTER_MAX = 4500
# Le mode/échéancier se saisit APRÈS le choix du devis (devis retenu) et
# jusqu'à la validation de la commande — au-delà (commande_emise), tout est
# verrouillé : la validation exige déjà un échéancier complet qui couvre le
# montant exact de la commande (voir accounting_purchases.validate_order),
# le modifier ensuite romprait cette garantie.
INSTALLMENT_EDIT_ALLOWED = {"devis_valide"}


# Barème par montant (permissions.py, entité "accounting.purchase_requests") :
# ≤500 MAD comptabilite décide seule (canal 1) ; 500–10 000 MAD admin décide
# en dernier ressort (canal 2, comptabilite ne peut plus valider elle-même) ;
# au-delà de 10 000 MAD, admin exclusivement (canal 3). La SOUMISSION (créer/
# voir/modifier/supprimer sa propre DA) reste ouverte à tout utilisateur quel
# que soit le montant — seule l'autorité de DÉCISION est bornée ici.
_ENTITY = "accounting.purchase_requests"


def _require_decide(user: CurrentUser, pr: dict) -> None:
    amount = pr.get("budget_estimate") or 0
    if not user.can_act(_ENTITY, "validate_v2", amount=amount):
        raise HTTPException(
            403,
            "Ce montant nécessite une décision administrateur "
            "(comptabilité ne peut valider seule qu'en dessous de 500 MAD).",
        )
    # Canal 1 (SELF_VALIDATED, <= 500 MAD) : « auto-validation » veut dire
    # l'auteur de la DA valide sa propre demande — pas n'importe quel autre
    # comptable. V2 (admin) garde toujours la main, comme sur les autres canaux.
    if not (user.is_admin() or user.is_validateur()) and channel_for(_ENTITY, amount) == Channel.SELF_VALIDATED:
        if pr.get("created_by") != user.id:
            raise HTTPException(
                403,
                "En dessous de 500 MAD, seul l'auteur de la demande peut la valider.",
            )


def _attach_items(db: Client, prs: list[dict]) -> list[dict]:
    if not prs:
        return prs
    try:
        rows = (
            db.from_("purchase_request_items").select("*")
            .in_("purchase_request_id", [p["id"] for p in prs])
            .order("sort_order")
            .execute().data or []
        )
    except Exception:
        rows = []  # migration L77 pas encore appliquée : DA mono-article comme avant
    by_pr: dict[str, list[dict]] = {}
    for r in rows:
        by_pr.setdefault(r["purchase_request_id"], []).append(r)
    for p in prs:
        p["items"] = by_pr.get(p["id"], [])
    return prs


def _get_or_404(db: Client, pr_id: str) -> dict:
    rows = db.from_("purchase_requests").select("*").eq("id", pr_id).execute().data
    if not rows:
        raise HTTPException(404, "Demande d'achat introuvable")
    return rows[0]


def _require_view(user: CurrentUser, pr: dict) -> None:
    """Lecture : auteur, plein accès Comptabilité ou validateur."""
    if not user.can_view_accounting_all() and pr.get("created_by") != user.id:
        raise HTTPException(403, "Accès réservé à l'auteur de la demande ou à l'administration.")


def _forbid_validateur_only(user: CurrentUser) -> None:
    """Le validateur décide (besoin / devis) mais ne gère pas le reste du
    circuit (annuler une décision, émettre la commande, échéancier)."""
    if user.is_validateur() and not user.can_access_accounting_full():
        raise HTTPException(403, "Action réservée à l'administration — le validateur ne fait que valider ou refuser.")


def _require_owner_or_admin(user: CurrentUser, pr: dict) -> None:
    """L'admin voit/gère tout ; sinon l'utilisateur ne touche que ses propres DA."""
    if not user.can_access_accounting_full() and pr.get("created_by") != user.id:
        raise HTTPException(403, "Accès réservé à l'auteur de la demande ou à l'administration.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.get("")
def list_requests(
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    q: Optional[str] = None,
    status: Optional[str] = None,
    request_type: Optional[str] = None,
    asset_category: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
):
    # Tout utilisateur connecté peut créer et suivre ses demandes ; l'admin voit tout.
    page = max(1, page)
    page_size = max(1, min(100, page_size))

    query = db.from_("purchase_requests").select("*", count="exact")
    if not user.can_view_accounting_all():
        query = query.eq("created_by", user.id)
    q = sanitize_filter_term(q or "")
    if q:
        query = query.or_(f"request_number.ilike.%{q}%,justification.ilike.%{q}%")
    if status:
        query = query.eq("status", status)
    if request_type:
        query = query.eq("request_type", request_type)
    if asset_category:
        query = query.eq("asset_category", asset_category)

    start = (page - 1) * page_size
    res = query.order("created_at", desc=True).range(start, start + page_size - 1).execute()
    return {"items": _attach_items(db, res.data or []), "total": res.count or 0, "page": page, "page_size": page_size}


@router.get("/{pr_id}")
def get_request(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_view(user, pr)
    quotes = (
        db.from_("quotations")
        .select("*, suppliers(company_name)")
        .eq("purchase_request_id", pr_id)
        .order("rank")
        .execute()
        .data or []
    )
    quotes = [
        {**{k: v for k, v in qt.items() if k != "suppliers"},
         "supplier_name": (qt.get("suppliers") or {}).get("company_name")}
        for qt in quotes
    ]
    purchase = (
        db.from_("purchases")
        .select("*, suppliers(company_name)")
        .eq("purchase_request_id", pr_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
        .data or []
    )
    order = None
    if purchase:
        p = purchase[0]
        order = {**{k: v for k, v in p.items() if k != "suppliers"},
                 "supplier_name": (p.get("suppliers") or {}).get("company_name")}
    [pr] = _attach_items(db, [pr])
    return {**pr, "quotations": quotes, "order": order}


@router.post("")
def create_request(
    body: PurchaseRequestCreate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    # Ouverte à tout utilisateur connecté (la décision reste à l'admin).
    if body.request_type not in REQUEST_TYPES:
        raise HTTPException(400, "request_type invalide")
    if body.asset_category not in ASSET_CATEGORIES:
        raise HTTPException(400, "asset_category invalide")

    items = body.items
    data = body.model_dump(exclude={"items"})
    # `imputation` n'existe qu'après la migration l64 : on ne l'envoie que si elle est renseignée,
    # pour que la création reste possible tant que la colonne n'a pas été ajoutée.
    if not data.get("imputation"):
        data.pop("imputation", None)
    data["created_by"] = user.id
    # Ne conserver que les critères de conformité connus.
    data["conformity_criteria"] = [c for c in (data.get("conformity_criteria") or []) if c in CONFORMITY_CRITERIA]
    # category_id (migration l49) : omis du payload quand non renseigné, pour
    # que la création d'une DA reste possible même si l49 n'a pas encore été
    # exécutée côté Supabase (contrairement à un category_id explicite, qui
    # échouera avec une erreur claire tant que la colonne n'existe pas).
    if data.get("category_id") is None:
        data.pop("category_id", None)
    if items:
        # Panier multi-articles (l77) : la DA elle-même n'en porte plus qu'un
        # résumé — budget_estimate devient la somme des lignes, les 4 champs
        # mono-article historiques restent vides (le panier fait foi côté
        # affichage). Une DA sans `items` (anciens appelants) garde le
        # comportement mono-article exact d'avant cette migration.
        data["budget_estimate"] = round(sum(float(it.budget_estimate or 0) for it in items), 2)
        data["article_code"] = None
        data["article_identification"] = None
        data["characteristics"] = None
        data["quantity"] = 1
    res = db.from_("purchase_requests").insert(data).execute()
    pr = res.data[0]

    if items:
        try:
            rows = [
                {
                    "purchase_request_id": pr["id"],
                    "catalog_article_id": it.catalog_article_id,
                    "article_code": it.article_code,
                    "article_identification": it.article_identification,
                    "characteristics": it.characteristics,
                    "quantity": it.quantity,
                    "budget_estimate": it.budget_estimate,
                    "sort_order": i,
                }
                for i, it in enumerate(items)
            ]
            db.from_("purchase_request_items").insert(rows).execute()
        except Exception as e:
            raise HTTPException(400, f"Migration L77 requise (table purchase_request_items) : {e}")
        pr["items"] = rows
    log_audit(db, user.id, "purchase_request.create", "purchase_request", pr["id"],
              {"request_number": pr["request_number"],
               "reference": pr.get("reference") or pr.get("request_number")})
    # Prévenir les AUTRES administrateurs qu'une DA attend une décision — y
    # compris quand c'est un admin/comptable qui l'a créée (seul l'auteur
    # lui-même est exclu, jamais toute l'administration).
    try:
        from utils.notify import notify_users
        admin_rows = db.from_("user_roles").select("user_id").in_("role", ["admin", "validateur"]).execute().data or []
        admin_ids = list({r["user_id"] for r in admin_rows if r.get("user_id") and r["user_id"] != user.id})
        if admin_ids:
            notify_users(
                db, admin_ids,
                title="Nouvelle demande d'achat 🛒",
                message=f"{user.email} a soumis la demande {pr.get('request_number', '')}. Une décision est attendue.",
                type="info",
                link=f"/dashboard/accounting?tab=purchase_requests&focus={pr['id']}",
            )
    except Exception:
        pass
    return pr


@router.patch("/{pr_id}")
def update_request(
    pr_id: str,
    body: PurchaseRequestUpdate,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_owner_or_admin(user, pr)
    if pr["status"] in LOCKED_STATUSES:
        raise HTTPException(400, "Cette demande est verrouillée (commande émise ou annulée).")
    if pr["status"] not in ("brouillon", "retournee") and not user.is_admin():
        raise HTTPException(403, "Cette demande a déjà été validée — seul un administrateur peut la modifier.")
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if updates.get("imputation") == "":
        updates.pop("imputation")
    if not updates:
        raise HTTPException(400, "Aucun champ à modifier")
    if "request_type" in updates and updates["request_type"] not in REQUEST_TYPES:
        raise HTTPException(400, "request_type invalide")
    if "asset_category" in updates and updates["asset_category"] not in ASSET_CATEGORIES:
        raise HTTPException(400, "asset_category invalide")
    if "conformity_criteria" in updates:
        updates["conformity_criteria"] = [c for c in updates["conformity_criteria"] if c in CONFORMITY_CRITERIA]

    new_items = updates.pop("items", None)
    if new_items is not None:
        updates["budget_estimate"] = round(sum(float(it.get("budget_estimate") or 0) for it in new_items), 2)
        if new_items:
            updates["article_code"] = None
            updates["article_identification"] = None
            updates["characteristics"] = None
            updates["quantity"] = 1

    res = db.from_("purchase_requests").update(updates).eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.update", "purchase_request", pr_id, updates)

    if new_items is not None:
        try:
            db.from_("purchase_request_items").delete().eq("purchase_request_id", pr_id).execute()
            if new_items:
                db.from_("purchase_request_items").insert([
                    {
                        "purchase_request_id": pr_id,
                        "catalog_article_id": it.get("catalog_article_id"),
                        "article_code": it.get("article_code"),
                        "article_identification": it.get("article_identification"),
                        "characteristics": it.get("characteristics"),
                        "quantity": it.get("quantity") or 1,
                        "budget_estimate": it.get("budget_estimate") or 0,
                        "sort_order": i,
                    }
                    for i, it in enumerate(new_items)
                ]).execute()
        except Exception as e:
            raise HTTPException(400, f"Migration L77 requise (table purchase_request_items) : {e}")

    # Prévenir les AUTRES administrateurs (jamais l'auteur de la modification
    # lui-même, quel que soit son rôle) ET le demandeur si ce n'est pas lui qui
    # a modifié — même deep-link `focus` que les autres notifications DA.
    try:
        from utils.notify import notify_users
        num = pr.get("request_number", "")
        requester_id = pr.get("created_by")
        admin_rows = db.from_("user_roles").select("user_id").in_("role", ["admin", "validateur"]).execute().data or []
        admin_ids = {r["user_id"] for r in admin_rows if r.get("user_id") and r["user_id"] != user.id}
        if admin_ids:
            notify_users(
                db, list(admin_ids),
                title="Demande d'achat modifiée ✏️",
                message=f"{user.email} a modifié la demande {num}.",
                type="info",
                link=f"/dashboard/accounting?tab=purchase_requests&focus={pr_id}",
            )
        if requester_id and requester_id != user.id and requester_id not in admin_ids:
            notify_users(
                db, [requester_id],
                title="Demande d'achat modifiée ✏️",
                message=f"Votre demande {num} a été modifiée.",
                type="info",
                link=f"/dashboard/purchase-requests?focus={pr_id}",
            )
    except Exception:
        pass

    [updated] = _attach_items(db, [res.data[0]])
    return updated


@router.delete("/{pr_id}")
def delete_request(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_owner_or_admin(user, pr)
    if pr["status"] not in ("brouillon", "retournee") and not user.is_admin():
        raise HTTPException(403, "Cette demande a déjà été validée — seul un administrateur peut la supprimer.")
    linked = db.from_("purchases").select("id").eq("purchase_request_id", pr_id).execute().data or []
    if linked:
        raise HTTPException(400, "Impossible de supprimer : une commande est liée à cette demande.")
    db.from_("quotations").delete().eq("purchase_request_id", pr_id).execute()
    db.from_("purchase_requests").delete().eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.delete", "purchase_request", pr_id)
    return {"ok": True}


@router.post("/{pr_id}/need-decision")
def need_decision(
    pr_id: str,
    body: DecisionInput,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Décision sur l'expression de besoin : validation / retour / annulation."""
    if body.decision not in DECISIONS:
        raise HTTPException(400, "Décision invalide")
    pr = _get_or_404(db, pr_id)
    _require_decide(user, pr)
    if pr["status"] not in ("brouillon", "retournee"):
        raise HTTPException(400, "La décision de besoin n'est possible qu'au stade brouillon.")

    new_status = "besoin_valide" if body.decision == "validation" else _DECISION_STATUS[body.decision]
    updates = {
        "need_decision": body.decision,
        "need_decision_comment": body.comment,
        "need_decided_by": user.id,
        "need_decided_at": _now(),
        "status": new_status,
    }
    res = db.from_("purchase_requests").update(updates).eq("id", pr_id).execute()
    # Prévenir le demandeur de la décision (et l'inviter à saisir les devis si validé).
    requester_id = pr.get("created_by")
    if requester_id and requester_id != user.id:
        try:
            from utils.notify import notify_users
            num = pr.get("request_number", "")
            if body.decision == "validation":
                title, msg, ntype = (
                    "Demande d'achat approuvée ✅",
                    f"Votre demande {num} a été approuvée. Vous pouvez maintenant saisir les devis (pièce jointe + commentaire).",
                    "success",
                )
            elif body.decision == "retour":
                title, msg, ntype = (
                    "Demande d'achat retournée ↩️",
                    f"Votre demande {num} a été retournée." + (f" Motif : {body.comment}" if body.comment else ""),
                    "warning",
                )
            else:
                title, msg, ntype = (
                    "Demande d'achat annulée ⛔",
                    f"Votre demande {num} a été annulée." + (f" Motif : {body.comment}" if body.comment else ""),
                    "error",
                )
            notify_users(db, [requester_id], title=title, message=msg, type=ntype,
                         link=f"/dashboard/purchase-requests?focus={pr_id}")
        except Exception:
            pass
    log_audit(db, user.id, "purchase_request.need_decision", "purchase_request", pr_id,
              {"decision": body.decision})
    return res.data[0]


@router.post("/{pr_id}/quote-decision")
def quote_decision(
    pr_id: str,
    body: QuoteSelectInput,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Décision sur les devis : retient un devis (validation) ou retourne/annule la DA."""
    if body.decision not in DECISIONS:
        raise HTTPException(400, "Décision invalide")
    pr = _get_or_404(db, pr_id)
    _require_decide(user, pr)
    if pr["status"] not in ("besoin_valide", "en_consultation"):
        raise HTTPException(400, "Le besoin doit être validé et en consultation avant de décider du devis.")

    quotes = db.from_("quotations").select("id").eq("purchase_request_id", pr_id).execute().data or []
    quote_ids = {qt["id"] for qt in quotes}
    if body.quotation_id not in quote_ids:
        raise HTTPException(400, "Ce devis n'appartient pas à cette demande.")

    if body.decision == "validation":
        # Marque le devis retenu, déverrouille les autres.
        for qid in quote_ids:
            db.from_("quotations").update({"retenu": qid == body.quotation_id}).eq("id", qid).execute()
        new_status = "devis_valide"
    else:
        new_status = _DECISION_STATUS[body.decision]

    updates = {
        "quote_decision": body.decision,
        "quote_decision_comment": body.comment,
        "quote_decided_by": user.id,
        "quote_decided_at": _now(),
        "status": new_status,
    }
    res = db.from_("purchase_requests").update(updates).eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.quote_decision", "purchase_request", pr_id,
              {"decision": body.decision, "quotation_id": body.quotation_id})
    return res.data[0]


def _notify_revert(db: Client, user: CurrentUser, pr: dict, pr_id: str, to_status: str) -> None:
    """Prévient les AUTRES administrateurs (une décision d'un pair vient d'être
    annulée) et le demandeur (si distinct) — même deep-link `focus`."""
    try:
        from utils.notify import notify_users
        num = pr.get("request_number", "")
        label = "brouillon" if to_status == "brouillon" else "consultation (devis à revoir)"
        requester_id = pr.get("created_by")
        admin_rows = db.from_("user_roles").select("user_id").in_("role", ["admin", "validateur"]).execute().data or []
        admin_ids = {r["user_id"] for r in admin_rows if r.get("user_id") and r["user_id"] != user.id}
        if admin_ids:
            notify_users(
                db, list(admin_ids),
                title="Demande d'achat renvoyée à l'étape précédente ↩️",
                message=f"{user.email} a ramené la demande {num} au stade « {label} ».",
                type="warning",
                link=f"/dashboard/accounting?tab=purchase_requests&focus={pr_id}",
            )
        if requester_id and requester_id != user.id and requester_id not in admin_ids:
            notify_users(
                db, [requester_id],
                title="Demande d'achat renvoyée à l'étape précédente ↩️",
                message=f"Votre demande {num} a été ramenée au stade « {label} ».",
                type="warning",
                link=f"/dashboard/purchase-requests?focus={pr_id}",
            )
    except Exception:
        pass


@router.post("/{pr_id}/revert")
def revert_request(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Annule la dernière décision et revient à l'étape précédente — même
    autorité que la décision elle-même (barème par montant). Bloqué dès que
    l'aval empêcherait un retour sûr : devis déjà saisis pour annuler la
    validation du besoin (les supprimer d'abord), commande déjà validée pour
    annuler le devis retenu (statut alors verrouillé, hors de portée ici)."""
    pr = _get_or_404(db, pr_id)
    _forbid_validateur_only(user)
    _require_decide(user, pr)

    if pr["status"] in ("besoin_valide", "en_consultation"):
        quotes = db.from_("quotations").select("id").eq("purchase_request_id", pr_id).execute().data or []
        if quotes:
            raise HTTPException(400, "Supprimez d'abord les devis saisis pour annuler la validation du besoin.")
        updates = {
            "status": "brouillon",
            "need_decision": "en_attente",
            "need_decision_comment": None,
            "need_decided_by": None,
            "need_decided_at": None,
        }
        res = db.from_("purchase_requests").update(updates).eq("id", pr_id).execute()
        log_audit(db, user.id, "purchase_request.revert", "purchase_request", pr_id, {"to": "brouillon"})
        _notify_revert(db, user, pr, pr_id, "brouillon")
        return res.data[0]

    if pr["status"] == "devis_valide":
        # À ce stade, une commande peut exister sans être encore validée (la
        # validation verrouille déjà la DA en 'commande_emise', hors de ce
        # cas) — on la retire pour permettre le retour en arrière.
        existing = db.from_("purchases").select("id").eq("purchase_request_id", pr_id).execute().data or []
        for p in existing:
            db.from_("purchases").delete().eq("id", p["id"]).execute()

        quote_ids = [q["id"] for q in (db.from_("quotations").select("id").eq("purchase_request_id", pr_id).execute().data or [])]
        for qid in quote_ids:
            db.from_("quotations").update({"retenu": False}).eq("id", qid).execute()

        updates = {
            "status": "en_consultation",
            "quote_decision": "en_attente",
            "quote_decision_comment": None,
            "quote_decided_by": None,
            "quote_decided_at": None,
        }
        res = db.from_("purchase_requests").update(updates).eq("id", pr_id).execute()
        log_audit(db, user.id, "purchase_request.revert", "purchase_request", pr_id, {"to": "en_consultation"})
        _notify_revert(db, user, pr, pr_id, "en_consultation")
        return res.data[0]

    raise HTTPException(400, "Aucune étape précédente disponible pour ce statut.")


@router.post("/{pr_id}/create-order")
def create_order(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Crée la commande (ligne purchases) à partir du devis retenu. Garde-fou :
    la DA doit être 'devis_valide' avec un devis retenu, et sans commande existante."""
    pr = _get_or_404(db, pr_id)
    _forbid_validateur_only(user)
    _require_decide(user, pr)
    if pr["status"] != "devis_valide":
        raise HTTPException(400, "La DA doit être au statut 'devis validé' pour émettre une commande.")

    retained = (
        db.from_("quotations").select("*").eq("purchase_request_id", pr_id).eq("retenu", True).execute().data or []
    )
    if not retained:
        raise HTTPException(400, "Aucun devis retenu.")
    existing = db.from_("purchases").select("id").eq("purchase_request_id", pr_id).execute().data or []
    if existing:
        raise HTTPException(400, "Une commande existe déjà pour cette demande.")

    quote = retained[0]
    title = (pr.get("justification") or pr["request_number"])[:200]
    # Le total de la commande doit inclure les frais de livraison quand ils
    # sont payants ET non compris dans le montant du devis (sinon la commande
    # sous-évalue le montant réellement dû au fournisseur).
    delivery_extra = 0.0
    if quote.get("delivery_required") and not quote.get("delivery_included"):
        delivery_extra = float(quote.get("delivery_cost") or 0)
    data = {
        "title": title,
        "supplier_id": quote.get("supplier_id"),
        "quantity": 1,
        "unit_price": float(quote.get("amount") or 0) + delivery_extra,  # HT + livraison éventuelle
        "vat_percent": float(quote.get("vat_percent") or 0),  # repris du devis retenu — purchases.total_incl_vat s'en charge
        "currency": quote.get("currency") or "MAD",
        "purchase_date": datetime.now(timezone.utc).date().isoformat(),
        "payment_method": pr.get("payment_mode"),
        "purchase_request_id": pr_id,
        "quotation_id": quote["id"],
        "edited_by": user.id,
        "edited_at": _now(),
        "requested_by": user.id,
        "created_by": user.id,
    }
    res = db.from_("purchases").insert(data).execute()
    purchase = res.data[0]
    log_audit(db, user.id, "purchase_request.create_order", "purchase_request", pr_id,
              {"purchase_id": purchase["id"], "purchase_number": purchase.get("purchase_number")})
    return purchase


# ── Échéancier de paiement (proposition, en amont de la consultation) ─────────

def _installment_row(it, rank: int, user_id: str, pr_id: str) -> dict:
    if it.payment_mode not in INSTALLMENT_MODES:
        raise HTTPException(400, f"Mode de règlement invalide : {it.payment_mode}")
    return {
        "purchase_request_id": pr_id,
        "rank": rank,
        "label": (it.label or "").strip() or None,
        "amount": max(float(it.amount or 0), 0),
        "payment_mode": it.payment_mode,
        "nc": "comptable",  # tous les modes sont désormais rattachés au journal comptable
        "due_date": it.due_date or None,
        "created_by": user_id,
    }


@router.get("/{pr_id}/installments")
def list_installments(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Échéancier prévisionnel (proposition de paiement) d'une DA — lecture ouverte
    aux utilisateurs authentifiés."""
    rows = (
        db.from_("purchase_installments").select("*")
        .eq("purchase_request_id", pr_id).order("rank").execute().data
    ) or []
    return rows


@router.put("/{pr_id}/installments")
def replace_installments(
    pr_id: str,
    body: PurchaseInstallmentsReplace,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Remplace intégralement l'échéancier (admin). Saisi une fois le devis retenu,
    avant/à l'émission de la commande. Le total planifié ne peut pas dépasser le
    devis retenu/la commande — un total inférieur reste permis (échéancier
    encore incomplet)."""
    pr = _get_or_404(db, pr_id)
    _forbid_validateur_only(user)
    _require_decide(user, pr)
    if pr["status"] not in INSTALLMENT_EDIT_ALLOWED:
        raise HTTPException(400, "Le mode de paiement se définit une fois le devis retenu.")

    to_insert = [
        _installment_row(it, i, user.id, pr_id)
        for i, it in enumerate(body.installments, start=1)
        if float(it.amount or 0) > 0 or (it.label or "").strip()
    ]

    # Règlement en Caisse comptable : plafonné à 4 500 MAD par échéance
    # (transaction), comme les notes de caisse — les modes bancaires ne sont
    # pas concernés.
    for row in to_insert:
        if row["payment_mode"] == "caisse_sociale" and row["amount"] > CASH_REGISTER_MAX:
            raise HTTPException(
                400,
                f"« {row['label'] or 'Échéance'} » ({row['amount']:.2f} MAD) dépasse le plafond "
                f"de {CASH_REGISTER_MAX} MAD pour un règlement en Caisse comptable.",
            )

    # Le total planifié doit correspondre EXACTEMENT au devis retenu/la commande
    # — même référence que schedTotal côté frontend (commande si émise, sinon
    # devis retenu TTC, sinon budget estimé). Ni dépassement ni échéancier
    # incomplet : les deux laissaient auparavant un écart non couvert.
    reference_total = float(pr.get("budget_estimate") or 0)
    order_rows = db.from_("purchases").select("total_incl_vat").eq("purchase_request_id", pr_id).limit(1).execute().data or []
    if order_rows:
        reference_total = float(order_rows[0].get("total_incl_vat") or 0)
    else:
        quote_rows = (
            db.from_("quotations").select("total_incl_vat")
            .eq("purchase_request_id", pr_id).eq("retenu", True).limit(1).execute().data or []
        )
        if quote_rows:
            reference_total = float(quote_rows[0].get("total_incl_vat") or 0)
    planned_total = sum(float(r.get("amount") or 0) for r in to_insert)
    # Un échéancier vide reste permis (réinitialisation) ; dès qu'une échéance
    # est saisie, le total doit coller au montant de référence à 0,01 MAD près.
    if to_insert and abs(planned_total - reference_total) > 0.01:
        ecart = planned_total - reference_total
        verbe = "dépasse le" if ecart > 0 else "est inférieur au"
        raise HTTPException(
            400,
            f"Le total planifié ({planned_total:.2f} MAD) {verbe} montant de référence "
            f"({reference_total:.2f} MAD) — écart de {abs(ecart):.2f} MAD. L'échéancier doit "
            f"couvrir l'intégralité du montant retenu, ni plus ni moins.",
        )

    db.from_("purchase_installments").delete().eq("purchase_request_id", pr_id).execute()
    if to_insert:
        db.from_("purchase_installments").insert(to_insert).execute()
    log_audit(db, user.id, "purchase_request.installments.replace", "purchase_request", pr_id,
              {"count": len(to_insert)})
    rows = (
        db.from_("purchase_installments").select("*")
        .eq("purchase_request_id", pr_id).order("rank").execute().data
    ) or []
    return rows


# ── Pièce jointe — cahier des charges (CDC) ───────────────────────────────────

@router.post("/{pr_id}/cdc")
async def upload_cdc_attachment(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
    file: UploadFile,
):
    """Joint (ou remplace) le cahier des charges de la demande. Ouvert à
    l'auteur de la DA et à l'administration."""
    pr = _get_or_404(db, pr_id)
    _require_owner_or_admin(user, pr)
    if pr["status"] in LOCKED_STATUSES:
        raise HTTPException(400, "Cette demande est verrouillée (commande émise ou annulée).")
    if pr["status"] not in ("brouillon", "retournee") and not user.is_admin():
        raise HTTPException(403, "Cette demande a déjà été validée — seul un administrateur peut la modifier.")

    data, ext = await validate_and_read(file)
    file_path = f"purchase_request/{pr_id}/cdc/{uuid.uuid4().hex}.{ext}"
    try:
        db.storage.from_(BUCKET).upload(file_path, data, {"content-type": file.content_type})
    except Exception as e:
        raise HTTPException(500, f"Échec du stockage du fichier : {str(e)}")

    # Remplace l'éventuel CDC précédent.
    if pr.get("cdc_attachment_path"):
        try:
            db.storage.from_(BUCKET).remove([pr["cdc_attachment_path"]])
        except Exception:
            pass

    res = db.from_("purchase_requests").update({
        "cdc_attachment_path": file_path,
        "cdc_attachment_name": file.filename or "cdc",
    }).eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.cdc.upload", "purchase_request", pr_id,
              {"file_name": file.filename})
    return res.data[0]


class CdcFromCatalog(BaseModel):
    article_id: str


@router.post("/{pr_id}/cdc/from-catalog")
def copy_cdc_from_catalog(
    pr_id: str,
    body: CdcFromCatalog,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    """Reprend le cahier des charges déjà attaché à un article du catalogue
    (Comptabilité → Catégories) sur cette DA, sans repasser par un nouvel
    upload — la sélection d'un article pré-rempli côté formulaire l'appelle
    automatiquement si l'article a un CDC."""
    pr = _get_or_404(db, pr_id)
    _require_owner_or_admin(user, pr)
    if pr["status"] in LOCKED_STATUSES:
        raise HTTPException(400, "Cette demande est verrouillée (commande émise ou annulée).")
    if pr["status"] not in ("brouillon", "retournee") and not user.is_admin():
        raise HTTPException(403, "Cette demande a déjà été validée — seul un administrateur peut la modifier.")

    rows = db.from_("accounting_category_articles").select("cdc_path, cdc_name").eq("id", body.article_id).execute().data
    if not rows or not rows[0].get("cdc_path"):
        raise HTTPException(404, "Cet article n'a pas de cahier des charges dans le catalogue.")
    source_path = rows[0]["cdc_path"]
    ext = source_path.rsplit(".", 1)[-1] if "." in source_path else "pdf"
    file_path = f"purchase_request/{pr_id}/cdc/{uuid.uuid4().hex}.{ext}"
    try:
        db.storage.from_(BUCKET).copy(source_path, file_path)
    except Exception as e:
        raise HTTPException(500, f"Échec de la copie du fichier : {str(e)}")

    if pr.get("cdc_attachment_path"):
        try:
            db.storage.from_(BUCKET).remove([pr["cdc_attachment_path"]])
        except Exception:
            pass

    res = db.from_("purchase_requests").update({
        "cdc_attachment_path": file_path,
        "cdc_attachment_name": rows[0].get("cdc_name") or "cdc",
    }).eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.cdc.copy_from_catalog", "purchase_request", pr_id,
              {"article_id": body.article_id})
    return res.data[0]


@router.get("/{pr_id}/cdc")
def download_cdc_attachment(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_view(user, pr)
    if not pr.get("cdc_attachment_path"):
        raise HTTPException(404, "Aucun cahier des charges joint à cette demande.")
    signed = db.storage.from_(BUCKET).create_signed_url(pr["cdc_attachment_path"], SIGNED_URL_TTL)
    return {
        "signed_url": signed.get("signedURL") or signed.get("signed_url"),
        "file_name": pr.get("cdc_attachment_name") or "cdc",
    }


@router.delete("/{pr_id}/cdc")
def delete_cdc_attachment(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_owner_or_admin(user, pr)
    if pr["status"] in LOCKED_STATUSES:
        raise HTTPException(400, "Cette demande est verrouillée (commande émise ou annulée).")
    if not pr.get("cdc_attachment_path"):
        raise HTTPException(404, "Aucun cahier des charges joint à cette demande.")
    try:
        db.storage.from_(BUCKET).remove([pr["cdc_attachment_path"]])
    except Exception:
        pass
    res = db.from_("purchase_requests").update({
        "cdc_attachment_path": None,
        "cdc_attachment_name": None,
    }).eq("id", pr_id).execute()
    log_audit(db, user.id, "purchase_request.cdc.delete", "purchase_request", pr_id)
    return res.data[0]


@router.get("/{pr_id}/pdf")
def export_request_pdf(
    pr_id: str,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Client, Depends(get_db)],
):
    pr = _get_or_404(db, pr_id)
    _require_view(user, pr)

    # Fetch quotes
    quotes = (
        db.from_("quotations")
        .select("*, suppliers(company_name)")
        .eq("purchase_request_id", pr_id)
        .order("rank")
        .execute()
        .data or []
    )
    quotes = [
        {**{k: v for k, v in qt.items() if k != "suppliers"},
         "supplier_name": (qt.get("suppliers") or {}).get("company_name")}
        for qt in quotes
    ]

    # Échéancier de paiement prévisionnel (rattaché à la DA)
    installments = (
        db.from_("purchase_installments").select("*")
        .eq("purchase_request_id", pr_id).order("rank").execute().data
    ) or []

    pdf_bytes = render_purchase_request_pdf(pr, quotes, installments)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=Demande_Achat_{pr.get('request_number', 'DA')}.pdf"
        }
    )

