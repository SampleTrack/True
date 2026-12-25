from aiohttp import web

from .route import routes


async def web_server(bot=None) -> web.Application:
    web_app = web.Application(client_max_size=30_000_000)
    web_app["bot"] = bot
    web_app["ready"] = False
    web_app.add_routes(routes)
    return web_app
