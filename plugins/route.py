from aiohttp import web

from database.client import ping_database
from info import BOT_VERSION

routes = web.RouteTableDef()


@routes.get("/", allow_head=True)
async def root(request: web.Request) -> web.Response:
    return web.json_response(
        {"service": "true-telegram-file-bot", "version": BOT_VERSION}
    )


@routes.get("/health/live", allow_head=True)
async def liveness(request: web.Request) -> web.Response:
    return web.json_response({"status": "alive"})


@routes.get("/health/ready", allow_head=True)
async def readiness(request: web.Request) -> web.Response:
    if not request.app.get("ready"):
        return web.json_response({"status": "starting"}, status=503)
    bot = request.app.get("bot")
    if bot is None or not bot.is_connected:
        return web.json_response({"status": "telegram_disconnected"}, status=503)
    try:
        await ping_database()
    except Exception:
        return web.json_response({"status": "database_unavailable"}, status=503)
    return web.json_response({"status": "ready"})
