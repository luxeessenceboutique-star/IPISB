import asyncio
import logging
from contextlib import asynccontextmanager
import httpcore
import httpx
from gotrue.errors import AuthRetryableError
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from deps import FRONTEND_URL, get_db, reset_db_client
from security import IS_PRODUCTION, SECURITY_HEADERS, build_allowed_origins
from utils.reminders import scan_and_notify
from routers import meetings, notifications, users, dashboard
from routers import documents, announcements
from routers import accounting_categories, accounting_suppliers, accounting_purchases
from routers import document_templates
from routers import accounting_invoices, accounting_expenses, accounting_revenues
from routers import accounting_budgets, accounting_dashboard, accounting_analytics
from routers import accounting_purchase_requests, accounting_quotations
from routers import accounting_receptions, accounting_payments, accounting_inventory
from routers import accounting_locaux
from routers import portal, rh_requests, accounting_collections
from routers import accounting_inventory_categories
from routers import accounting_purchase_services
from routers import accounting_purchase_imputations
from routers import rh_employees, rh_leaves, rh_payroll, rh_performance, employee_files
from routers import rh_departments, rh_contract_types, rh_assets, rh_onboarding
from routers import rh_recruitment, rh_orgchart, rh_training, rh_talents
from routers import rh_job_descriptions, rh_daily_tasks
from routers import document_library
from routers import rh_employee_file_categories
from routers import copilot as copilot_router
from routers import accounting_tuition
from routers import accounting_cash_journal
from routers import accounting_cash_notes
from routers import accounting_mission_notes
from routers import accounting_cheques
from routers import approvals
from routers import auth as auth_router
from routers import tasks
from routers import communication_groups
from routers import agenda_gestion
from routers import governance_instances
from routers import conference_rooms

log = logging.getLogger(__name__)

REMINDER_SCAN_INTERVAL_SECONDS = 6 * 3600  # toutes les 6h
REMINDER_SCAN_INITIAL_DELAY_SECONDS = 30    # laisse l'app démarrer avant le 1er passage


async def _reminder_loop() -> None:
    """Boucle en tâche de fond : relance périodiquement les échéances
    RH/Comptabilité/Tâches (utils/reminders.py). Pas de dépendance externe
    (pas d'APScheduler) — une simple boucle asyncio dans le process."""
    await asyncio.sleep(REMINDER_SCAN_INITIAL_DELAY_SECONDS)
    while True:
        try:
            result = await scan_and_notify(get_db())
            log.info("Agenda de gestion — passage automatique : %s", result)
        except Exception:
            log.exception("Agenda de gestion — échec du passage automatique")
        await asyncio.sleep(REMINDER_SCAN_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_reminder_loop())
    try:
        yield
    finally:
        task.cancel()


# /docs, /redoc et /openapi.json cartographient toute l'API : désactivés en production.
app = FastAPI(
    title="IPISBE Connect API", version="1.0.0", lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

# CORS strict : URL exacte du frontend (+ ports locaux hors production). Plus de
# joker *.vercel.app : n'importe qui peut déployer un site sur ce domaine.
ALLOWED_ORIGINS = build_allowed_origins(FRONTEND_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Accept-Language"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


app.include_router(meetings.router, prefix="/api")
app.include_router(conference_rooms.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(documents.router, prefix="/api")
app.include_router(announcements.router, prefix="/api")
app.include_router(accounting_categories.router, prefix="/api")
app.include_router(accounting_suppliers.router, prefix="/api")
app.include_router(accounting_purchases.router, prefix="/api")
app.include_router(document_templates.router, prefix="/api")
app.include_router(accounting_invoices.router, prefix="/api")
app.include_router(accounting_expenses.router, prefix="/api")
app.include_router(accounting_revenues.router, prefix="/api")
app.include_router(accounting_budgets.router, prefix="/api")
app.include_router(accounting_dashboard.router, prefix="/api")
app.include_router(accounting_analytics.router, prefix="/api")
app.include_router(accounting_purchase_requests.router, prefix="/api")
app.include_router(accounting_quotations.router, prefix="/api")
app.include_router(accounting_receptions.router, prefix="/api")
app.include_router(accounting_payments.router, prefix="/api")
app.include_router(accounting_inventory.router, prefix="/api")
app.include_router(accounting_locaux.router, prefix="/api")
app.include_router(accounting_inventory_categories.router, prefix="/api")
app.include_router(accounting_purchase_services.router, prefix="/api")
app.include_router(accounting_purchase_imputations.router, prefix="/api")
app.include_router(rh_employees.router, prefix="/api")
app.include_router(employee_files.router, prefix="/api")
app.include_router(rh_leaves.router, prefix="/api")
app.include_router(rh_requests.router, prefix="/api")
app.include_router(portal.router, prefix="/api")
app.include_router(accounting_collections.router, prefix="/api")
app.include_router(rh_payroll.router, prefix="/api")
app.include_router(rh_performance.router, prefix="/api")
app.include_router(rh_job_descriptions.router, prefix="/api")
app.include_router(rh_daily_tasks.router, prefix="/api")
app.include_router(document_library.router, prefix="/api")
app.include_router(rh_employee_file_categories.router, prefix="/api")
app.include_router(rh_departments.router, prefix="/api")
app.include_router(rh_contract_types.router, prefix="/api")
app.include_router(rh_assets.router, prefix="/api")
app.include_router(rh_onboarding.router, prefix="/api")
app.include_router(rh_recruitment.router, prefix="/api")
app.include_router(rh_orgchart.router, prefix="/api")
app.include_router(rh_training.router, prefix="/api")
app.include_router(rh_talents.router, prefix="/api")
app.include_router(copilot_router.router, prefix="/api")
app.include_router(accounting_tuition.router, prefix="/api")
app.include_router(accounting_cash_journal.router, prefix="/api")
app.include_router(accounting_cash_notes.router, prefix="/api")
app.include_router(accounting_mission_notes.router, prefix="/api")
app.include_router(accounting_cheques.router, prefix="/api")
app.include_router(approvals.router, prefix="/api")
app.include_router(auth_router.router, prefix="/api")
app.include_router(tasks.router, prefix="/api")
app.include_router(communication_groups.router, prefix="/api")
app.include_router(agenda_gestion.router, prefix="/api")
app.include_router(governance_instances.router, prefix="/api")


@app.get("/health")
def health():
    return {"ok": True, "version": "1.0.0"}


# An exception that isn't an HTTPException (e.g. a missing-table DB error)
# propagates past CORSMiddleware entirely: Starlette always runs the outermost
# ServerErrorMiddleware above all user middleware (including CORS), even if you
# register @app.exception_handler(Exception) — Starlette special-cases that
# registration straight into ServerErrorMiddleware, which is *outside* CORS.
# So the 500 response never gets an Access-Control-Allow-Origin header, the
# browser blocks it as a cross-origin failure, and the frontend sees a bare
# "Failed to fetch" instead of the real error. Catching it ourselves in a
# middleware — with CORS headers attached by hand — sidesteps that ordering
# entirely, regardless of where CORSMiddleware sits in the stack.
# Le client Supabase (deps._client) est un singleton mis en cache pour tout
# le process : son pool de connexions HTTP/2 survit entre les requêtes. Après
# une période d'inactivité, Supabase referme la connexion de son côté ; httpx
# ne le détecte qu'en la réutilisant, et la requête suivante meurt avec ce
# type d'erreur au lieu de rouvrir une connexion. On le traite à part : on
# jette le client en cache (nouvelle connexion à la prochaine requête) et,
# pour les lectures (GET/HEAD, sans risque de double-écriture), on retente
# une fois avant d'abandonner.
_TRANSIENT_DB_CONN_ERRORS = (
    httpx.RemoteProtocolError,
    httpcore.RemoteProtocolError,
    httpx.ConnectError,
    httpcore.ConnectError,
    # gotrue classe déjà ses propres erreurs de transport à part (voir
    # gotrue.helpers.handle_exception) — deps.get_current_user relaie cette
    # exception telle quelle plutôt que de la déguiser en "token invalide".
    AuthRetryableError,
)


@app.middleware("http")
async def cors_safe_error_handler(request: Request, call_next):
    try:
        return await call_next(request)
    except _TRANSIENT_DB_CONN_ERRORS as exc:
        logging.warning("Connexion Supabase coupée (idle) sur %s %s (%r) — reconnexion.",
                         request.method, request.url.path, exc)
        reset_db_client()
        if request.method in ("GET", "HEAD"):
            try:
                return await call_next(request)
            except Exception:
                logging.exception("Échec après reconnexion sur %s %s", request.method, request.url.path)
        response = JSONResponse(status_code=503, content={"detail": "Service temporairement indisponible, réessayez."})
        origin = request.headers.get("origin")
        if origin and origin in ALLOWED_ORIGINS:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Vary"] = "Origin"
        return response
    except Exception:
        logging.exception("Unhandled exception on %s %s", request.method, request.url.path)
        response = JSONResponse(status_code=500, content={"detail": "Internal server error"})
        origin = request.headers.get("origin")
        if origin and origin in ALLOWED_ORIGINS:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Vary"] = "Origin"
        return response
