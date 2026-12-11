import hmac
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from flowforge import __version__
from flowforge.engine import Worker
from flowforge.models import ValidationError
from flowforge.paths import setup_logging
from flowforge.store import Store


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT"}:
            await self.app(scope, receive, send)
            return
        # Ελέγχεται το πραγματικό μέγεθος του σώματος, ανεξάρτητα από τις κεφαλίδες.
        chunks = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunks.extend(event.get("body", b""))
            if len(chunks) > 262144:
                await JSONResponse(status_code=413, content={"detail": "Request too large"})(scope, receive, send)
                return
            if not event.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(chunks), "more_body": False}

        await self.app(scope, replay, send)


def create_app(store=None,api_key=None,start_worker=True):
    secret=api_key if api_key is not None else os.environ.get("FLOWFORGE_API_KEY", "")
    if len(secret)<16:
        raise ValueError("Set FLOWFORGE_API_KEY to at least 16 characters")
    setup_logging()
    db=store or Store()
    worker=Worker(db) if start_worker else None

    @asynccontextmanager
    async def lifespan(app):
        if worker:
            worker.start()
        try:
            yield
        finally:
            if worker:
                worker.stop()

    app=FastAPI(title="FlowForge",version=__version__,lifespan=lifespan,docs_url="/docs",redoc_url=None)

    async def auth(x_api_key: str = Header(default="")):
        if not hmac.compare_digest(x_api_key.encode(),secret.encode()):
            raise HTTPException(401,"Invalid API key")

    @app.exception_handler(ValidationError)
    async def invalid(request,exc):
        return JSONResponse(status_code=400,content={"detail":str(exc)})

    @app.exception_handler(KeyError)
    async def missing(request,exc):
        return JSONResponse(status_code=404,content={"detail":"Resource not found"})

    app.add_middleware(BodyLimit)

    @app.get("/health")
    def health():
        return {"status":"ok"}

    protected=[Depends(auth)]

    @app.get("/workflows",dependencies=protected)
    def workflows():
        return db.workflows()

    @app.put("/workflows/{key}",dependencies=protected)
    def save(key: str,body: dict=Body(...)):
        if body.get("id")!=key:
            raise ValidationError("Path and workflow IDs must match")
        return db.save(body)

    @app.get("/workflows/{key}",dependencies=protected)
    def workflow(key: str):
        return db.get(key)

    @app.post("/workflows/{key}/runs",status_code=202,dependencies=protected)
    @app.post("/webhooks/{key}",status_code=202,dependencies=protected)
    def enqueue(key: str,payload: Any=Body(default=None)):
        return {"run_id":db.enqueue(key,payload),"status":"queued"}

    @app.get("/runs",dependencies=protected)
    def runs(limit: int=50):
        return db.runs(limit)

    @app.get("/runs/{run_id}",dependencies=protected)
    def run(run_id: str):
        return db.run(run_id)

    @app.post("/runs/{run_id}/cancel",dependencies=protected)
    def cancel(run_id: str):
        db.cancel(run_id)
        return {"status":"cancelled"}

    @app.get("/schedules",dependencies=protected)
    def schedules():
        return db.schedules()

    @app.put("/schedules/{key}",dependencies=protected)
    def schedule(key: str,body: dict=Body(...)):
        db.schedule(key,body.get("seconds"),body.get("input"))
        return {"status":"enabled"}

    @app.delete("/schedules/{key}",dependencies=protected)
    def disable(key: str):
        db.disable_schedule(key)
        return {"status":"disabled"}

    return app
