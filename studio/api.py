"""Same-origin HTTP API for a single local user."""

import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .catalog import Definition, SAMPLE_NAMES, MAPPING, Strict, defaults, demo, save
from .combine import Combination, combine
from .exports import export
from .ingest import MAX_BYTES, scan, stage, validate_name
from .provider import Config, Provider, redact
from .semantic import Business, LABELS, METRICS, suggest
from .storage import ROOT, Workspace, UserError
from .tasks import JobQueue
from .tickets import list_tickets, receipt
from .workflow import Question, execute


class Source(Strict):
    file: str
    name: str = Field(min_length=1, max_length=200)
    sheet: str = Field(default="", max_length=128)


class Feedback(Strict):
    run: str
    claim: str
    category: Literal["数字有误", "口径不符", "依据不足", "建议无关"]
    note: str = Field(default="", max_length=500)


def create_app(path=None, provider=None):
    ws = Workspace(path or ROOT / ".runtime" / "workspace")
    jobs = JobQueue(ws)
    model = provider or Provider(Config.load())

    @asynccontextmanager
    async def lifespan(app):
        ws.recover()
        yield
        jobs.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_only(request, call_next):
        origin = request.headers.get("origin")
        # A user may follow a link to the static landing page. API requests stay same-origin.
        landing = (
            request.method == "GET"
            and request.url.path == "/"
            and request.headers.get("sec-fetch-mode") == "navigate"
            and request.headers.get("sec-fetch-dest") == "document"
        )
        if (
            request.headers.get("sec-fetch-site") == "cross-site"
            and not landing
            or origin
            and origin != f"{request.url.scheme}://{request.headers.get('host')}"
            or request.method == "POST"
            and request.headers.get("x-workbench") != "1"
        ):
            return JSONResponse({"error": "仅限本机工作台访问。"}, status_code=403)
        if request.method == "POST" and request.url.path != "/api/files":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or int(length) > 512000:
                return JSONResponse({"error": "请求内容过大或长度未知。"}, status_code=413)
        res = await call_next(request)
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        res.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/") or request.url.path == "/":
            res.headers["Cache-Control"] = "no-store"
        return res

    @app.exception_handler(UserError)
    async def handle_error(request: Request, exc: UserError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        loc = " / ".join(map(str, exc.errors()[0]["loc"][1:]))
        return JSONResponse(
            {"error": f"请检查输入的字段、范围或格式（{loc or '请求内容'}）。"}, status_code=422
        )

    @app.get("/api/status")
    def status():
        return {
            "app": "analysis-workbench",
            "ready": model.cfg.ready,
            "model": model.cfg.model if model.cfg.ready else "",
            "host": urlsplit(model.cfg.endpoint).hostname if model.cfg.ready else "",
            "templates": MAPPING,
            "samples": SAMPLE_NAMES,
            "business": {"labels": LABELS, "metrics": METRICS, "defaults": Business().model_dump()},
            "version": "0.1.0",
        }

    @app.post("/api/files")
    async def upload(request: Request, name: str):
        name = Path(name).name
        validate_name(name)
        if len(name) > 180:
            raise UserError("请将文件名缩短至 180 字以内。")
        length = request.headers.get("content-length")
        if length and int(length) > MAX_BYTES:
            raise UserError("单个文件不能超过 1000 MiB。")
        with tempfile.TemporaryDirectory(dir=ws.files) as tmp:
            path = Path(tmp) / "file"
            size = 0
            with path.open("wb") as out:
                async for buf in request.stream():
                    size += len(buf)
                    if size > MAX_BYTES:
                        raise UserError("单个文件不能超过 1000 MiB。")
                    out.write(buf)
            return await run_in_threadpool(stage, ws, path, name, temporary=True)

    def preview(load):
        def read(job):
            profile = load(job)
            return {"profile": profile, "definition": defaults(profile).model_dump(mode="json")}

        return jobs.submit("scan", read)

    @app.post("/api/scan")
    def scan_file(source: Source):
        return preview(lambda job: scan(job, source.model_dump(), source.sheet))

    @app.post("/api/combine")
    def combine_files(spec: Combination):
        return preview(lambda job: combine(job, spec))

    @app.post("/api/samples/{name}")
    def example(name: str):
        if name not in SAMPLE_NAMES:
            raise UserError("示例不存在。")
        return jobs.submit("scan", lambda job: demo(job, name))

    @app.get("/api/datasets")
    def datasets():
        return ws.datasets()

    @app.post("/api/datasets")
    def create_dataset(definition: Definition):
        return save(ws, definition)

    @app.get("/api/datasets/{ident}")
    def get_dataset(ident: str):
        return ws.dataset(ident)

    @app.get("/api/datasets/{ident}/settings")
    def settings(ident: str):
        ds = ws.dataset(ident)
        if ds["kind"] == "generic" and "business" not in ds:
            ds["business"] = suggest(ds["fields"])[0].model_dump()
        profile = ws.profile(ds["table"])
        for i, col in enumerate(profile["fields"]):
            if ds["fields"][col["name"]]["role"] == "private":
                for row in profile["preview"]:
                    row[i] = "••••"
                col.pop("min", None)
                col.pop("max", None)
        return {
            "definition": {k: ds[k] for k in Definition.model_fields if k in ds},
            "profile": profile,
            "visits": ws.profile(ds["visits"]) if ds["visits"] else None,
        }

    @app.post("/api/ask")
    def ask(req: Question):
        ws.dataset(req.dataset)
        if req.mode == "live" and (not model.cfg.ready or not req.consent):
            raise UserError("请先配置模型并确认发送范围。")
        return jobs.submit(
            "analysis",
            lambda job: execute(job, req, model),
            dataset=req.dataset,
            parent=req.parent,
            question=redact(req.question),
            mode=req.mode,
        )

    @app.get("/api/history")
    def history():
        return ws.history()

    @app.get("/api/runs/{ident}")
    def get_run(ident: str):
        return ws.run(ident)

    @app.post("/api/runs/{ident}/cancel")
    def cancel(ident: str):
        return jobs.cancel(ident)

    @app.get("/api/runs/{ident}/export/{ext}")
    def download(ident: str, ext: Literal["csv", "html"]):
        body = export(ws, ident, ext)
        return Response(
            body,
            media_type="text/csv" if ext == "csv" else "text/html",
            headers={"Content-Disposition": f'attachment; filename="analysis-{ident[:10]}.{ext}"'},
        )

    @app.get("/api/tickets")
    def tickets():
        return list_tickets(ws)

    @app.get("/api/tickets/receipt/{ident}")
    def check(ident: str):
        return receipt(ws, ident)

    @app.post("/api/feedback")
    def add_feedback(entry: Feedback):
        return ws.record_feedback(entry.run, entry.claim, entry.category, redact(entry.note))

    @app.get("/api/feedback")
    def feedback():
        return ws.feedback()

    dist = ROOT / "web" / "dist"
    app.mount("/assets", StaticFiles(directory=dist / "assets", check_dir=False), name="assets")

    @app.get("/")
    def index():
        if not (dist / "index.html").is_file():
            raise UserError("请先执行 npm --prefix web run build 构建工作台。")
        return FileResponse(dist / "index.html")

    return app
