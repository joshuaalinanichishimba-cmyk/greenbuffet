from fastapi import APIRouter

from app.api.v1 import (
    admin, auth, backups, books, customers, dashboard,
    home, health, kitchen, menu, people, reports,
    analytics, banking, devices, expenses, hours, it, lenco, offline, owner, rota, safety, sales, settings_api, stock, team,
    staffauth, passkeys,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(staffauth.router)
api_router.include_router(passkeys.router)
api_router.include_router(admin.router)
api_router.include_router(menu.router)
api_router.include_router(sales.router)
from app.api.v1 import receipts_public  # noqa: E402  (customer receipt page, 1.48.0)
api_router.include_router(receipts_public.router)
api_router.include_router(offline.router)
api_router.include_router(devices.router)
api_router.include_router(expenses.router)
api_router.include_router(safety.router)
api_router.include_router(rota.router)
api_router.include_router(owner.router)
api_router.include_router(hours.router)
api_router.include_router(banking.router)
api_router.include_router(lenco.router)
api_router.include_router(analytics.router)
api_router.include_router(kitchen.router)
api_router.include_router(stock.router)
api_router.include_router(books.router)
api_router.include_router(people.router)
api_router.include_router(reports.router)
api_router.include_router(settings_api.router)
api_router.include_router(customers.router)
api_router.include_router(dashboard.router)
api_router.include_router(home.router)
api_router.include_router(team.router)
api_router.include_router(backups.router)
api_router.include_router(it.router)
