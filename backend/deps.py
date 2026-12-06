import os
import base64
import hashlib
import json
import threading
import time
from functools import lru_cache
from typing import Annotated, Iterable, Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from supabase import create_client, Client
from gotrue.errors import AuthRetryableError
from dotenv import load_dotenv

from utils.login_approval import enforce_login_gate
from permissions import Channel, ENTITY_CHANNELS, channel_for

load_dotenv()

SUPABASE_URL: str = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_KEY: str = os.environ["SUPABASE_SERVICE_KEY"]
FRONTEND_URL: str = os.environ.get("FRONTEND_URL", "http://localhost:5178")


def accounting_channel_for_roles(roles: Iterable[str]) -> Optional[str]:
    """Canal de permission Comptabilité (questionnaire des canaux) déduit
    d'un ensemble de rôles — même mapping que le frontend
    (dashboard.users.tsx::channelFor). V2 (admin) prime sur V1
    (comptabilite), qui prime sur V0 (professor/assistant_rh/accountant)."""
    role_set = set(roles)
    if "admin" in role_set:
        return "v2"
    if "validateur" in role_set:
        return "val"
    if "comptabilite" in role_set:
        return "v1"
    if role_set & {"professor", "assistant_rh", "accountant"}:
        return "v0"
    return None


# Sens inverse — quels rôles un canal donné regroupe. V0 en couvre 3 d'un
# coup (Formateurs/Assistantes/Comptable) ; V1/V2 n'en couvrent qu'un.
# Même mapping que le frontend (dashboard.users.tsx::CHANNEL_ROLES).
ACCOUNTING_CHANNELS = ("v0", "v1", "val", "v2")
ACCOUNTING_CHANNEL_ROLES: dict[str, list[str]] = {
    "v0": ["professor", "assistant_rh", "accountant"],
    "v1": ["comptabilite"],
    "val": ["validateur"],
    "v2": ["admin"],
}


def _force_http1(client: Client) -> None:
    """postgrest-py ET gotrue-py forcent http2=True pour leurs sessions HTTP
    (voir postgrest/_sync/client.py::SyncPostgrestClient.create_session et
    gotrue/_sync/gotrue_base_api.py::SyncGoTrueBaseAPI.__init__) sans laisser
    de moyen public de le désactiver via create_client/ClientOptions dans ces
    versions. Sur ce déploiement, la connexion HTTP/2 vers Supabase est coupée
    par le réseau (RemoteProtocolError/ConnectionTerminated) après seulement
    1-2 requêtes — pas seulement après une inactivité prolongée — ce qui
    pointe vers un intermédiaire réseau qui gère mal le multiplexage HTTP/2
    plutôt qu'un simple timeout d'inactivité. HTTP/1.1 keep-alive ne connaît
    pas ce mode de panne, donc on remplace les deux sessions (REST ET auth —
    get_current_user appelle db.auth.get_user() à chaque requête) par des
    équivalentes en HTTP/1.1 juste après la création du client."""
    old = client.postgrest.session  # déclenche la création lazy si besoin
    new = type(old)(
        base_url=old.base_url,
        headers=old.headers,
        timeout=old.timeout,
        follow_redirects=True,
        http2=False,
    )
    client.postgrest.session = new
    try:
        old.close()
    except Exception:
        pass

    old_auth = client.auth._http_client
    new_auth = type(old_auth)(follow_redirects=True, http2=False)
    client.auth._http_client = new_auth
    # client.auth.admin (SyncGoTrueAdminAPI) reçoit sa propre référence à
    # _http_client à la construction de GoTrueClient (voir gotrue_client.py
    # `self.admin = SyncGoTrueAdminAPI(http_client=self._http_client)`) —
    # réassigner client.auth._http_client ci-dessus ne le met PAS à jour. Sans
    # cette ligne, client.auth.admin garde le client HTTP/2 fermé juste après
    # (old_auth.close()) et toute création/suppression d'utilisateur échoue
    # avec "Cannot send a request, as the client has been closed."
    client.auth.admin._http_client = new_auth
    try:
        old_auth.close()
    except Exception:
        pass


@lru_cache(maxsize=1)
def _client() -> Client:
    client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
    _force_http1(client)
    return client


def get_db() -> Client:
    return _client()


def reset_db_client() -> None:
    """Jette le client Supabase mis en cache pour forcer une nouvelle connexion
    à la prochaine requête. Le client (et son pool de connexions sous-jacent)
    est un singleton réutilisé pour toute la durée de vie du process ; si une
    connexion se retrouve coupée côté serveur/réseau, httpx ne s'en aperçoit
    qu'en la réutilisant, ce qui fait échouer la requête suivante avec un
    RemoteProtocolError. Voir le handler dans main.py."""
    _client.cache_clear()


_bearer = HTTPBearer(auto_error=True)


class CurrentUser:
    def __init__(self, id: str, email: str, roles: list[str]):
        self.id = id
        self.email = email
        self.roles = roles

    def is_admin(self) -> bool:
        return "admin" in self.roles

    def is_prof(self) -> bool:
        return "professor" in self.roles

    def is_cashier(self) -> bool:
        return "cashier" in self.roles

    def is_accountant(self) -> bool:
        return "accountant" in self.roles

    def is_rh(self) -> bool:
        return "rh" in self.roles

    def is_assistant_rh(self) -> bool:
        return "assistant_rh" in self.roles

    def is_comptabilite(self) -> bool:
        return "comptabilite" in self.roles

    def is_validateur(self) -> bool:
        """Validateur Comptabilité : tranche tout ce que V0/V1 soumettent
        (comme l'admin), SANS les pouvoirs d'administration (pas de gestion
        des utilisateurs, de paramétrage, d'annulation ni de suppression)."""
        return "validateur" in self.roles

    def can_validate_accounting(self) -> bool:
        """Peut prendre une décision de validation en Comptabilité."""
        return self.can_access_accounting_full() or self.is_validateur()

    def can_view_accounting_all(self) -> bool:
        """Voit toutes les pièces Comptabilité (pour pouvoir les valider),
        y compris celles des autres — en lecture seule pour le validateur."""
        return self.can_access_accounting_full() or self.is_validateur()

    def can_create(self) -> bool:
        return self.is_admin() or self.is_prof()

    def can_read_accounting(self) -> bool:
        """Admin/comptabilité (plein accès), comptable (lecture seule), caissier (saisie→validation)."""
        return self.is_admin() or self.is_comptabilite() or self.is_accountant() or self.is_cashier() or self.is_validateur()

    def accounting_channel(self) -> Optional[str]:
        """Canal de permission Comptabilité (V0/V1/V2, questionnaire des
        canaux) de cet utilisateur — voir accounting_channel_for_roles()."""
        return accounting_channel_for_roles(self.roles)

    def is_rh_manager(self) -> bool:
        """Gère la page RH : l'administration et le QHSE (clé « validateur »)
        — avec les mêmes droits. Les autres utilisateurs passent par
        l'Espace employé (leurs congés, documents et demandes)."""
        return self.is_admin() or self.is_validateur()

    def can_access_rh(self) -> bool:
        """Toute la plateforme RH (Employés, Congés, Recrutement…)."""
        return self.is_rh_manager()

    def can_access_rh_payroll(self) -> bool:
        """Paie / salaires."""
        return self.is_rh_manager()

    def can_access_accounting_full(self) -> bool:
        """Plein accès Comptabilité (équivalent admin) — hors RH/Cours."""
        return self.is_admin() or self.is_comptabilite()

    ADMIN_ASSIGNABLE_ROLES = ["professor", "rh", "assistant_rh", "comptabilite", "validateur"]

    def assignable_roles(self) -> list[str]:
        """Rôles que cet utilisateur peut attribuer en créant un nouveau compte."""
        if self.is_admin():
            return list(self.ADMIN_ASSIGNABLE_ROLES)
        if self.is_prof():
            return ["student"]
        return []

    # ── Canaux de validation V1/V2 (permissions.py) ─────────────────────
    def has_v1_role(self, entity: str) -> bool:
        """V1 = le(s) rôle(s) métier qui exécute·nt normalement `entity`."""
        _, v1_roles = ENTITY_CHANNELS[entity]
        return any(r in self.roles for r in v1_roles)

    def can_act(self, entity: str, action: str, amount: float | None = None) -> bool:
        """Autorise `action` sur `entity` selon son canal (permissions.py).

        action ∈ {"create", "view", "edit", "export", "import",
        "validate_v1", "validate_v2", "cancel", "delete"}. V2 = admin,
        toujours. Si `entity` a un barème par montant
        (permissions.AMOUNT_TIERED_ENTITIES) et que `amount` est fourni, le
        canal effectif en dépend (ex. Demandes d'achat : ≤500 MAD → canal 1,
        500–10 000 → canal 2, >10 000 → canal 3) ; sinon le canal fixe du
        registre s'applique. Lève KeyError si `entity` n'est pas encore
        enregistrée — un router ne doit appeler ceci qu'une fois son entité
        déclarée dans permissions.py.
        """
        # RH : réservée à l'admin et au QHSE, tous deux avec tous les droits.
        if entity.startswith("rh."):
            return self.is_rh_manager()

        channel = channel_for(entity, amount)
        is_v1 = self.has_v1_role(entity)
        is_v2 = self.is_admin()

        # Validateur Comptabilité : décide (validate_v1 / validate_v2) sur
        # toute entité Comptabilité, quel que soit le canal ou le montant —
        # mais rien d'autre (ni créer, ni modifier, ni annuler, ni supprimer).
        if self.is_validateur() and entity.startswith("accounting.") and action in ("validate_v1", "validate_v2", "view", "export"):
            return True

        if channel == Channel.SELF_VALIDATED:
            # V1 s'auto-valide entièrement ; V2 garde un accès de supervision
            # sur tout (Voir/Exporter/Annuler/Supprimer comme sur le reste).
            return is_v1 or is_v2

        if channel == Channel.V1_THEN_V2:
            if action in ("cancel", "delete", "validate_v2"):
                return is_v2
            if action == "validate_v1":
                return is_v1
            return is_v1 or is_v2  # create/view/export/import/edit partagés

        if channel == Channel.V2_ONLY:
            return is_v2

        return False


# Cache des utilisateurs authentifiés, par token. Sans lui, CHAQUE requête
# payait ~0,5 s avant tout travail utile : vérification du token auprès de
# Supabase Auth + lecture des rôles + contrôle d'approbation de connexion.
# Une page qui lance 4-5 appels payait ça 4-5 fois. Durée courte : un
# changement de rôle / une révocation est pris en compte en ≤ 60 s, et l'entrée
# n'est jamais gardée au-delà de l'expiration du token.
_AUTH_CACHE_TTL_S = 60
_AUTH_CACHE_MAX = 2000
_auth_cache: dict[str, tuple[float, "CurrentUser"]] = {}
_auth_cache_lock = threading.Lock()


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _token_exp(token: str) -> Optional[float]:
    """Date d'expiration (epoch) lue dans le JWT, sans vérifier la signature —
    sert uniquement à ne pas garder en cache un token déjà vérifié au-delà
    de son expiration."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp"))
    except Exception:
        return None


def clear_auth_cache() -> None:
    with _auth_cache_lock:
        _auth_cache.clear()


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(_bearer)],
    db: Annotated[Client, Depends(get_db)],
) -> CurrentUser:
    token = credentials.credentials
    key = _token_key(token)
    now = time.time()
    with _auth_cache_lock:
        hit = _auth_cache.get(key)
    if hit and hit[0] > now:
        return hit[1]

    try:
        resp = db.auth.get_user(token)
        if resp.user is None:
            raise ValueError("no user")
    except AuthRetryableError:
        # Coupure réseau/connexion transitoire vers Supabase (gotrue classe
        # déjà ça à part des vraies erreurs d'auth) — ne PAS la confondre avec
        # un token invalide/expiré : ça déconnecterait un utilisateur dont la
        # session est parfaitement valide à cause d'un simple aléa réseau.
        # On laisse remonter pour que le middleware de main.py réinitialise
        # le client et retente (GET/HEAD) au lieu d'afficher un faux 401.
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    uid = str(resp.user.id)
    roles_data = db.from_("user_roles").select("role").eq("user_id", uid).execute().data or []
    roles = [r["role"] for r in roles_data]
    enforce_login_gate(db, uid, resp.user.email or "", roles)
    user = CurrentUser(id=uid, email=resp.user.email or "", roles=roles)

    expires = now + _AUTH_CACHE_TTL_S
    exp = _token_exp(token)
    if exp is not None:
        expires = min(expires, exp)
    with _auth_cache_lock:
        if len(_auth_cache) >= _AUTH_CACHE_MAX:
            for k in [k for k, (t, _) in _auth_cache.items() if t <= now] or list(_auth_cache)[: _AUTH_CACHE_MAX // 4]:
                _auth_cache.pop(k, None)
        _auth_cache[key] = (expires, user)
    return user
