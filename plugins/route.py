import time
from aiohttp import web

from info import BOT_VERSION
from utils import get_deploy_info, temp

routes = web.RouteTableDef()


@routes.get("/", allow_head=True)
@routes.get("/health", allow_head=True)
async def root_route_handler(request):
    deploy = get_deploy_info()
    return web.json_response({
        "status": "ok",
        "version": BOT_VERSION,
        "repo": deploy["repo"],
        "branch": deploy["branch"],
        "commit": deploy["commit"],
        "bot": temp.U_NAME or "starting",
        "uptime_sec": int(max(0.0, time.monotonic() - temp.STARTED_AT)),
    })
