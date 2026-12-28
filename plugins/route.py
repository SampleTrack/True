import time
from aiohttp import web

from utils import temp

routes = web.RouteTableDef()


@routes.get("/", allow_head=True)
@routes.get("/health", allow_head=True)
async def root_route_handler(request):
    return web.json_response({
        "status": "ok",
        "version": "6.0",
        "bot": temp.U_NAME or "starting",
        "uptime_sec": int(max(0.0, time.monotonic() - temp.STARTED_AT)),
    })
