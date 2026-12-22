"""ASGI entry point for the local Uvicorn server."""

from asyncio import to_thread

from a2wsgi import WSGIMiddleware

from .app import application
from .store import migrate


wsgi_app = WSGIMiddleware(application, workers=1)


async def app(scope, receive, send):
    if scope['type']!='lifespan':
        await wsgi_app(scope,receive,send)
        return

    await receive()  # lifespan.startup
    try:
        await to_thread(migrate)
    except Exception:
        await send({'type':'lifespan.startup.failed','message':'CSR database migration failed.'})
        raise
    await send({'type':'lifespan.startup.complete'})
    await receive()  # lifespan.shutdown
    await send({'type':'lifespan.shutdown.complete'})
