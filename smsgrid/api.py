"""FastAPI app: every route from build/CONTRACT.md §6, plus the static mount.

Conventions held throughout:

* one connection per request, opened in a dependency and closed on teardown;
* 4xx with ``{"detail": "..."}`` for anything the caller got wrong — never a 500
  for bad input, and never a 500 because one message failed to parse;
* floats rounded at the serialiser boundary (store.py), not here;
* the static mount is registered last so ``/api/*`` always wins, and it tolerates
  a missing ``assets/`` directory (the UI is built in parallel).
"""

from __future__ import annotations

import csv
import io
import logging
import time
import uuid
from typing import Any, Iterator

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, rules, service, store

log = logging.getLogger("smsgrid.api")

APP_VERSION = config.VERSION


# --------------------------------------------------------------------------
# request models
# --------------------------------------------------------------------------


class IncomingMessage(BaseModel):
    sender: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)
    received_at: Any | None = None
    sim: str | None = None
    direction: str | None = "in"
    external_id: str | None = None
    thread_name: str | None = None


class BulkMessages(BaseModel):
    messages: list[IncomingMessage] = Field(min_length=1, max_length=2000)


class MessagePatch(BaseModel):
    category: str | None = None
    starred: bool | None = None
    read: bool | None = None
    archived: bool | None = None
    blocked: bool | None = None
    deleted: bool | None = None


class ThreadPatch(BaseModel):
    category: str | None = None
    name: str | None = None
    muted: bool | None = None
    archived: bool | None = None
    create_rule: bool | None = None


class ClassifyRequest(BaseModel):
    sender: str = ""
    body: str = ""
    apply_user_rules: bool = True


class ReminderPatch(BaseModel):
    status: str | None = None
    snooze_minutes: int | None = None


class BlockRequest(BaseModel):
    address: str = Field(min_length=1, max_length=200)


class RuleRequest(BaseModel):
    kind: str = "body"
    pattern: str = Field(min_length=1, max_length=300)
    category: str = "personal"
    weight: float | None = None


class SettingsBody(BaseModel):
    notifications: dict[str, bool] | None = None
    auto_clean_days: int | None = None
    quiet_hours: list[int] | None = None
    theme: str | None = None
    density: str | None = None
    blocklist: list[str] | None = None


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class ImportBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)
    path: str | None = None
    content_b64: str | None = None


class SeedBody(BaseModel):
    force: bool = False


class ResetBody(BaseModel):
    confirm: str = ""


# --------------------------------------------------------------------------
# app factory
# --------------------------------------------------------------------------


def _open_db() -> Iterator[Any]:
    """One connection per request; closes even when a handler raises."""
    path = config.db_path()
    db.ensure_db(path)
    con = db.connect(path)
    try:
        yield con
    finally:
        con.close()


def create_app(*, mount_static: bool = True) -> FastAPI:
    app = FastAPI(
        title="SMSGrid",
        version=APP_VERSION,
        description="Self-hosted SMS organizer: classification, codes, ledger, reminders, search.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def add_request_id(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Elapsed-Ms"] = f"{(time.perf_counter() - started) * 1000:.1f}"
        if response.status_code >= 500:
            log.error("500 on %s %s (rid=%s)", request.method, request.url.path, request_id)
        return response

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    # ----------------------------------------------------------------- health
    @app.get("/api/health")
    def health(con=Depends(_open_db)) -> dict:
        return {
            "ok": True,
            "version": APP_VERSION,
            "counts": store.counts(con),
            "time": db.now_ms(),
        }

    # --------------------------------------------------------------- messages
    @app.get("/api/messages")
    def get_messages(
        con=Depends(_open_db),
        category: str | None = None,
        sender: str | None = None,
        q: str | None = None,
        starred: bool | None = None,
        unread: bool | None = None,
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
        thread_id: int | None = None,
    ) -> dict:
        items, total = store.list_messages(
            con,
            category=category,
            sender=sender,
            q=q,
            starred=starred,
            unread=unread,
            thread_id=thread_id,
            limit=limit,
            offset=offset,
        )
        return {"items": items, "total": total}

    @app.post("/api/messages", status_code=201)
    def post_message(payload: IncomingMessage, con=Depends(_open_db)) -> dict:
        try:
            result = service.ingest(
                con,
                sender=payload.sender,
                body=payload.body,
                received_at=store.iso_to_ms(payload.received_at),
                sim=payload.sim,
                direction=payload.direction or "in",
                external_id=payload.external_id,
                thread_name=payload.thread_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    @app.post("/api/messages/bulk")
    def post_messages_bulk(payload: BulkMessages, con=Depends(_open_db)) -> dict:
        items = [item.model_dump() for item in payload.messages]
        return service.ingest_many(con, items)

    @app.get("/api/messages/{message_id}")
    def get_message(message_id: int, con=Depends(_open_db)) -> dict:
        found = store.get_message(con, message_id)
        if not found:
            raise HTTPException(status_code=404, detail="message not found")
        message, thread = found
        return {"message": message, "thread": thread}

    @app.patch("/api/messages/{message_id}")
    def patch_message(message_id: int, payload: MessagePatch, con=Depends(_open_db)) -> dict:
        patch = payload.model_dump(exclude_none=True)
        if not patch:
            raise HTTPException(status_code=400, detail="nothing to update")
        try:
            message = store.update_message(con, message_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if message is None:
            raise HTTPException(status_code=404, detail="message not found")
        return {"message": message}

    @app.delete("/api/messages/{message_id}")
    def delete_message(message_id: int, con=Depends(_open_db)) -> dict:
        if not store.delete_message(con, message_id):
            raise HTTPException(status_code=404, detail="message not found")
        return {"ok": True}

    # ---------------------------------------------------------------- threads
    @app.get("/api/threads")
    def get_threads(
        con=Depends(_open_db),
        category: str | None = None,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict:
        return {"items": store.list_threads(con, category=category, limit=limit, offset=offset)}

    @app.get("/api/threads/{thread_id}")
    def get_thread(thread_id: int, con=Depends(_open_db)) -> dict:
        thread = store.get_thread(con, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="thread not found")
        messages = thread.pop("messages", [])
        return {"thread": thread, "messages": messages}

    @app.patch("/api/threads/{thread_id}")
    def patch_thread(thread_id: int, payload: ThreadPatch, con=Depends(_open_db)) -> dict:
        patch = payload.model_dump(exclude_none=True)
        if not patch:
            raise HTTPException(status_code=400, detail="nothing to update")
        try:
            thread = store.update_thread(con, thread_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        rule_created = thread.pop("rule_created", None)
        return {"thread": thread, "rule_created": rule_created}

    # --------------------------------------------------------------- classify
    @app.post("/api/classify")
    def post_classify(payload: ClassifyRequest, con=Depends(_open_db)) -> dict:
        user_rules = store.user_rules_for_classifier(con) if payload.apply_user_rules else []
        result = rules.classify(payload.sender, payload.body, user_rules)
        result["extracted"] = _safe_extract(payload.body, result["category"])
        return result

    # ------------------------------------------------------------------ codes
    @app.get("/api/codes")
    def get_codes(
        con=Depends(_open_db),
        active: bool = True,
        purpose: str | None = None,
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        return {"items": store.list_codes(con, active=active, purpose=purpose, limit=limit)}

    @app.post("/api/codes/{code_id}/used")
    def post_code_used(code_id: int, con=Depends(_open_db)) -> dict:
        if not store.mark_code_used(con, code_id):
            raise HTTPException(status_code=404, detail="code not found")
        return {"ok": True}

    # ----------------------------------------------------------------- ledger
    @app.get("/api/ledger")
    def get_ledger(
        con=Depends(_open_db),
        from_: str | None = Query(None, alias="from"),
        to: str | None = None,
        account: str | None = None,
        limit: int = Query(200, ge=1, le=1000),
    ) -> dict:
        return store.ledger(
            con,
            from_ms=store.iso_to_ms(from_),
            to_ms=store.iso_to_ms(to),
            account=account,
            limit=limit,
        )

    @app.get("/api/reminders")
    def get_reminders(con=Depends(_open_db), status: str | None = None) -> dict:
        return {"items": store.list_reminders(con, status=status)}

    @app.patch("/api/reminders/{reminder_id}")
    def patch_reminder(reminder_id: int, payload: ReminderPatch, con=Depends(_open_db)) -> dict:
        patch = payload.model_dump(exclude_none=True)
        if not patch:
            raise HTTPException(status_code=400, detail="nothing to update")
        try:
            reminder = store.update_reminder(con, reminder_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if reminder is None:
            raise HTTPException(status_code=404, detail="reminder not found")
        return {"reminder": reminder}

    @app.get("/api/orders")
    def get_orders(con=Depends(_open_db), limit: int = Query(100, ge=1, le=500)) -> dict:
        return {"items": store.list_orders(con, limit=limit)}

    # ----------------------------------------------------------------- search
    @app.get("/api/search")
    def get_search(
        con=Depends(_open_db),
        q: str = "",
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict:
        if not q.strip():
            raise HTTPException(status_code=400, detail="q is required")
        items, total, took = store.search(con, q, limit=limit, offset=offset)
        return {"items": items, "total": total, "took_ms": took}

    # ------------------------------------------------------------------ stats
    @app.get("/api/stats")
    def get_stats(con=Depends(_open_db)) -> dict:
        return store.stats(con)

    # -------------------------------------------------------------- blocklist
    @app.get("/api/blocklist")
    def get_blocklist(con=Depends(_open_db)) -> dict:
        return {"items": store.get_blocklist(con)}

    @app.post("/api/blocklist")
    def post_blocklist(payload: BlockRequest, con=Depends(_open_db)) -> dict:
        try:
            items = store.block_sender(con, payload.address)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"items": items}

    @app.delete("/api/blocklist/{address}")
    def delete_blocklist(address: str, con=Depends(_open_db)) -> dict:
        items = store.unblock_sender(con, address)
        return {"ok": True, "items": items}

    # ------------------------------------------------------------------ rules
    @app.get("/api/rules")
    def get_rules(con=Depends(_open_db)) -> dict:
        shipped = rules.shipped_summary()
        user = store.list_user_rules(con)
        return {
            "shipped": {
                "version": shipped["version"],
                "senders": shipped["senders"],
                "body": shipped["body"],
                "negations": shipped["negations"],
            },
            "user": user,
            "counts": {**shipped["counts"], "user": len(user)},
        }

    @app.post("/api/rules", status_code=201)
    def post_rule(payload: RuleRequest, con=Depends(_open_db)) -> dict:
        try:
            rule = store.add_user_rule(con, payload.kind, payload.pattern, payload.category, payload.weight)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"rule": rule}

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: int, con=Depends(_open_db)) -> dict:
        if not store.delete_user_rule(con, rule_id):
            raise HTTPException(status_code=404, detail="rule not found")
        return {"ok": True}

    # --------------------------------------------------------------- settings
    @app.get("/api/settings")
    def get_settings(con=Depends(_open_db)) -> dict:
        return store.get_settings(con)

    @app.put("/api/settings")
    def put_settings(payload: SettingsBody, con=Depends(_open_db)) -> dict:
        patch = payload.model_dump(exclude_none=True)
        if "quiet_hours" in patch:
            hours = patch["quiet_hours"]
            if len(hours) != 2 or not all(isinstance(h, int) and 0 <= h <= 23 for h in hours):
                raise HTTPException(status_code=400, detail="quiet_hours must be [start, end] in 0..23")
        if "theme" in patch and patch["theme"] not in ("system", "light", "dark"):
            raise HTTPException(status_code=400, detail="theme must be system|light|dark")
        if "density" in patch and patch["density"] not in ("comfortable", "compact"):
            raise HTTPException(status_code=400, detail="density must be comfortable|compact")
        if "auto_clean_days" in patch and not (0 <= int(patch["auto_clean_days"]) <= 3650):
            raise HTTPException(status_code=400, detail="auto_clean_days out of range")
        return store.put_settings(con, patch)

    # ----------------------------------------------------------------- backup
    @app.post("/api/backup/export")
    def post_backup_export(payload: PasswordBody, con=Depends(_open_db)) -> dict:
        try:
            return service.export_backup(con, payload.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/backup/download")
    def get_backup_download(con=Depends(_open_db)) -> Response:
        blob = service.last_backup(con)
        if blob is None:
            raise HTTPException(status_code=404, detail="no backup has been exported yet")
        return Response(
            content=blob,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{service.BACKUP_FILENAME}"',
                "X-Content-Sha256": __import__("hashlib").sha256(blob).hexdigest(),
            },
        )

    @app.post("/api/backup/import")
    def post_backup_import(payload: ImportBody, con=Depends(_open_db)) -> dict:
        try:
            return service.import_backup(
                con, password=payload.password, path=payload.path, content_b64=payload.content_b64
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=f"backup file not found: {exc}") from exc
        except ValueError as exc:
            message = str(exc)
            raise HTTPException(status_code=400, detail=message) from exc

    @app.get("/api/export/csv")
    def get_export_csv(con=Depends(_open_db)) -> Response:
        text = service.csv_text(con)
        return PlainTextResponse(
            content=text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="smsgrid-messages.csv"'},
        )

    # -------------------------------------------------------------- dev tools
    @app.post("/api/dev/seed")
    def post_dev_seed(payload: SeedBody | None = Body(default=None), con=Depends(_open_db)) -> dict:
        force = bool(payload.force) if payload else False
        try:
            return service.load_seed(con, force=force)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=f"seed file missing: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/dev/reset")
    def post_dev_reset(payload: ResetBody, con=Depends(_open_db)) -> dict:
        if payload.confirm != "RESET":
            raise HTTPException(status_code=400, detail='confirm must be the string "RESET"')
        db.reset_all(con)
        return {"ok": True}

    # ----------------------------------------------------------- static mount
    if mount_static:
        assets = config.assets_dir()
        if assets.is_dir():
            app.mount("/", StaticFiles(directory=str(assets), html=True, check_dir=False), name="ui")
        else:
            log.info("assets/ not found at %s — serving API only", assets)

            @app.get("/")
            def placeholder() -> dict:
                return {
                    "ok": True,
                    "version": APP_VERSION,
                    "message": "SMSGrid API is running; the UI (assets/) is not built yet.",
                    "docs": "/api/docs",
                }

    return app


def _safe_extract(body: str, category: str) -> dict:
    from .extract import extract

    try:
        return extract(body, category)
    except Exception:  # pragma: no cover - extract is total, belt and braces
        log.exception("extract failed in /api/classify")
        return {"codes": [], "transaction": None, "reminder": None, "delivery": None}


def _ledger(con, params: dict) -> dict:
    from_ms = store.iso_to_ms(params.get("from"))
    to_ms = store.iso_to_ms(params.get("to"))
    account = params.get("account")
    try:
        limit = int(params.get("limit") or 200)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="limit must be an integer")
    limit = max(1, min(limit, 1000))
    return store.ledger(con, from_ms=from_ms, to_ms=to_ms, account=account, limit=limit)


app = create_app()
