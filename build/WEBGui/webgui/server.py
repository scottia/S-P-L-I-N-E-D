"""Single-installation WebGUI. All writes require an authenticated, explicit review."""
import base64
from contextlib import asynccontextmanager
from pathlib import Path
import secrets
import threading

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic
from pydantic import BaseModel

from . import database, library
from .setup import settings
from .storage import installation_storage


class Choice(BaseModel):
    target: str
    album_key: str
    cover: str


class Approval(Choice):
    token: str


def create_app(storage):
    @asynccontextmanager
    async def lifespan(app):
        with database.connect(storage) as db:
            database.initialize(db, settings(storage)["installation"])
        yield

    def login(credentials=Depends(HTTPBasic())):
        password = storage.credential("admin").read_bytes().strip()
        if (not password or credentials.username != "admin"
                or not secrets.compare_digest(password, credentials.password.encode())):
            raise HTTPException(401, "Sign in", headers={"WWW-Authenticate": "Basic"})

    def action(x_splined: str = Header()):
        if x_splined != "review":
            raise HTTPException(403, "Use the artwork workspace")

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(login)])
    # Within this WebGUI process a refresh and a file write cannot change one review.
    work = threading.Lock()

    @app.exception_handler(ValueError)
    async def mismatch(request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(OSError)
    async def missing(request, exc):
        return JSONResponse(status_code=409, content={"detail": "Check the media path and permissions"})

    @app.get("/")
    def home():
        return FileResponse(Path(__file__).with_name("index.html"))

    def session():
        cfg = settings(storage)
        with database.connect(storage) as db:
            database.assert_owner(db, cfg["installation"])
            yield db, cfg

    @app.get("/tracks")
    def tracks(offset: int = Query(0, ge=0), search: str = "", context=Depends(session)):
        return library.choices(context[0], offset, search)

    @app.post("/refresh", dependencies=[Depends(action)])
    def refresh(context=Depends(session)):
        db, cfg = context
        with work:
            tracks = library.index(storage, cfg)
            database.refresh(db, tracks)
            db.commit()
        return {"tracks": len(tracks)}

    @app.post("/preview", dependencies=[Depends(action)])
    def preview(choice: Choice, context=Depends(session)):
        token, picture, *_ = library.prepare(*context, **choice.model_dump())
        return {"token": token, "image": base64.b64encode(picture).decode("ascii")}

    @app.post("/embed", dependencies=[Depends(action)])
    def embed(choice: Approval, context=Depends(session)):
        db, cfg = context
        with work:
            library.embed(db, cfg, **choice.model_dump())
            db.commit()
        return {"verified": True}

    return app


def application():
    return create_app(installation_storage())
