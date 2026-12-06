from supabase import Client

# V2 Comptabilité : l'administration et le validateur — ceux qui tranchent.
V2_ACCOUNTING_ROLES = ["admin", "validateur"]


def notify_users(
    db: Client,
    user_ids: list[str],
    title: str,
    message: str | None = None,
    type: str = "info",
    link: str | None = None,
) -> None:
    if not user_ids:
        return
    rows = [
        {"user_id": uid, "title": title, "message": message, "type": type, "link": link}
        for uid in user_ids
    ]
    db.from_("notifications").insert(rows).execute()


def role_user_ids(db: Client, roles: list[str], exclude: set[str] | None = None) -> list[str]:
    """Utilisateurs ayant l'un des rôles donnés (sans doublon, hors `exclude`)."""
    rows = db.from_("user_roles").select("user_id").in_("role", roles).execute().data or []
    skip = exclude or set()
    return sorted({r["user_id"] for r in rows if r.get("user_id") and r["user_id"] not in skip})


def accounting_decider_ids(
    db: Client,
    entity: str,
    amount: float | None = None,
    author_id: str | None = None,
    exclude: set[str] | None = None,
) -> list[str]:
    """Qui doit être prévenu qu'une décision Comptabilité est attendue —
    exactement ceux qui PEUVENT décider, selon le canal V0/V1/V2 :

      - Canal 1 (auto-validé, ex. DA ≤ 500 MAD) créé par un V1 (comptabilité) :
        l'auteur tranche lui-même → personne d'autre n'est dérangé ;
      - sinon : V2 (admin + validateur). Le V1 n'est jamais prévenu d'une
        décision qu'il n'a pas le droit de prendre, ni le V0.

    `exclude` retire l'auteur de l'action (on ne se notifie pas soi-même)."""
    from permissions import ENTITY_CHANNELS, Channel, channel_for

    if author_id and channel_for(entity, amount) == Channel.SELF_VALIDATED:
        v1_roles = set(ENTITY_CHANNELS.get(entity, (None, []))[1])
        author_roles = {
            r["role"] for r in
            (db.from_("user_roles").select("role").eq("user_id", author_id).execute().data or [])
        }
        if author_roles & v1_roles and not author_roles & set(V2_ACCOUNTING_ROLES):
            return []
    return role_user_ids(db, V2_ACCOUNTING_ROLES, exclude)
