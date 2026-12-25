"""aiohttp web application factory for health checks."""

from __future__ import annotations

from aiohttp import web

from app.web.routes import routes


async def create_web_app(bot=None) -> web.Application:
    web_app = web.Application(client_max_size=30_000_000)
    web_app["bot"] = bot
    web_app["ready"] = False
    web_app.add_routes(routes)
    return web_app
