"""HTTP API and the middleware that protects an unlocked profile."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import secrets
from pathlib import Path

from aiohttp import web

from .access import Sessions
from .errors import ProfileError
from .service import ProfileService
from .store import Profile

log = logging.getLogger(__name__)

PREFIX = "/user-profiles"
ROOT = Path(__file__).resolve().parent.parent
REQUEST_HEADER = "X-User-Profiles"
NO_STORE = {"Cache-Control": "no-store"}
PAGE_HEADERS = {
    **NO_STORE,
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
STATIC_FILES = {
    "client.js": ROOT / "web" / "js" / "client.js",
    "ui.js": ROOT / "web" / "js" / "ui.js",
    "profiles.css": ROOT / "web" / "css" / "profiles.css",
    "gate.js": ROOT / "gate" / "gate.js",
}
FORWARDING_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Real-IP")


def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return (mapped or address).is_loopback


class Api:
    def __init__(self, service: ProfileService):
        self.service = service

    # Requests

    @staticmethod
    def _cookie_name(request: web.Request, kind: str) -> str:
        # Browsers share cookies between ports, and people run several ComfyUI instances.
        return f"comfyui_profiles_{kind}_{request.url.port or 0}"

    def _token(self, request: web.Request) -> str | None:
        return request.cookies.get(self._cookie_name(request, "session"))

    def authorized(self, request: web.Request) -> bool:
        return not self.service.guarded or self.service.sessions.valid(self._token(request))

    def can_manage(self, request: web.Request) -> bool:
        """Profiles choose folders on this computer, so only its user may configure them."""
        if self.service.store.allow_remote_management:
            return True
        return (
            _is_loopback(request.remote)
            and _is_loopback(request.url.host)
            and not any(header in request.headers for header in FORWARDING_HEADERS)
        )

    def _require_manager(self, request: web.Request) -> None:
        if not self.can_manage(request):
            raise ProfileError(
                "Profiles can only be managed on the computer that runs ComfyUI", 403, "local_only"
            )

    def _require_control(self, request: web.Request) -> None:
        """Locking or replacing the open profile needs its session or local access."""
        if not self.authorized(request) and not self.can_manage(request):
            raise ProfileError("Another profile is in use", 403, "in_use")

    @staticmethod
    async def _body(request: web.Request) -> dict:
        # A custom header cannot be sent cross-site without a CORS preflight.
        if REQUEST_HEADER not in request.headers:
            raise ProfileError(f"Missing {REQUEST_HEADER} header", 403, "forbidden")
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ProfileError("Invalid JSON body")
        return body

    @staticmethod
    def _client_id(body: dict) -> str | None:
        client_id = body.get("client_id")
        return client_id if isinstance(client_id, str) and client_id else None

    # Responses

    def _set_session(self, request: web.Request, response: web.StreamResponse, token: str) -> None:
        response.set_cookie(
            self._cookie_name(request, "session"),
            token,
            path="/",
            httponly=True,
            samesite="Lax",
            secure=request.secure,
        )

    def _describe(self, profile: Profile, detailed: bool) -> dict:
        summary = {
            "id": profile.id,
            "name": profile.name,
            "protected": profile.protected,
            "encrypt": profile.encrypt,
        }
        if detailed:
            summary |= {
                "input_folder": profile.input_folder,
                "output_folder": profile.output_folder,
                "auto_lock_minutes": profile.auto_lock_minutes,
                "lock_on_exit": profile.lock_on_exit,
                "has_old_files": bool(profile.legacy_salt),
            }
        return summary

    async def _stream(self, request, operation, token: str | None = None) -> web.StreamResponse:
        """Run an operation and report its progress as newline-delimited JSON."""
        loop = asyncio.get_running_loop()
        events: asyncio.Queue = asyncio.Queue()

        def emit(event: dict) -> None:
            loop.call_soon_threadsafe(events.put_nowait, event)

        async def run() -> None:
            try:
                result = await operation(emit)
                event = {"type": "done", "processed": result.processed, "failures": result.failures}
            except ProfileError as error:
                event = {"type": "error", "message": error.message, "code": error.code}
            except Exception:
                log.exception("[User Profiles] Operation failed")
                event = {"type": "error", "message": "Unexpected error. See the ComfyUI log", "code": "internal"}
            emit(event)

        response = web.StreamResponse(
            headers={**NO_STORE, "Content-Type": "application/x-ndjson", "X-Accel-Buffering": "no"}
        )
        if token:
            self._set_session(request, response, token)
        self.service.run_detached(run())
        await response.prepare(request)
        while True:
            event = await events.get()
            # Big folders produce events faster than browsers draw them.
            while event["type"] == "progress" and not events.empty():
                event = events.get_nowait()
            await response.write(json.dumps(event).encode("utf-8") + b"\n")
            if event["type"] != "progress":
                break
        await response.write_eof()
        return response

    # Handlers

    async def state(self, request: web.Request) -> web.Response:
        service = self.service
        authorized = self.authorized(request)
        detailed = self.can_manage(request) and authorized
        active = service.active
        return web.json_response(
            {
                "active": active.id if active and service.ready and authorized else None,
                "in_use": active is not None,
                "busy": service.busy,
                "can_manage": self.can_manage(request),
                "profiles": [
                    self._describe(profile, detailed)
                    for profile in service.store.profiles.values()
                ],
            },
            headers=NO_STORE,
        )

    async def unlock(self, request: web.Request) -> web.StreamResponse:
        body = await self._body(request)
        service = self.service
        profile = service.store.get(body.get("id"))
        self._require_control_unless_same(request, profile)
        service.require_idle()
        credentials = await service.authenticate(
            profile, body.get("password"), request.remote or ""
        )
        token = Sessions.new_token() if profile.protected else None

        if service.active is profile and service.ready and not service.busy:
            if token:
                service.sessions.add(token)
            service.touch()
            response = web.json_response({"type": "done", "processed": 0, "failures": []})
            if token:
                self._set_session(request, response, token)
            return response

        return await self._stream(
            request,
            lambda emit: service.unlock(
                profile,
                credentials,
                force=body.get("force") is True,
                client_id=self._client_id(body),
                token=token,
                emit=emit,
            ),
            token,
        )

    def _require_control_unless_same(self, request: web.Request, profile: Profile) -> None:
        if self.service.active is not profile:
            self._require_control(request)

    async def lock(self, request: web.Request) -> web.StreamResponse:
        body = await self._body(request)
        self._require_control(request)
        self.service.require_idle()
        return await self._stream(
            request,
            lambda emit: self.service.lock(
                force=body.get("force") is True, client_id=self._client_id(body), emit=emit
            ),
        )

    async def skip(self, request: web.Request) -> web.Response:
        await self._body(request)
        if self.service.active is not None:
            raise ProfileError("A profile is in use", 409, "in_use")
        response = web.json_response({})
        response.set_cookie(
            self._cookie_name(request, "skip"),
            self.service.skip_token,
            path="/",
            httponly=True,
            samesite="Lax",
            secure=request.secure,
        )
        return response

    async def activity(self, request: web.Request) -> web.Response:
        await self._body(request)
        if self.authorized(request):
            self.service.touch()
        return web.json_response({})

    async def create(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        self._require_manager(request)
        profile = await self.service.create(body)
        return web.json_response(self._describe(profile, True), status=201)

    async def update(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        self._require_manager(request)
        profile = self.service.store.get(request.match_info["id"])
        if profile is self.service.active:
            self._require_session(request)
        token = None
        if profile is self.service.active and body.get("new_password"):
            token = Sessions.new_token()
        profile = await self.service.update(profile.id, body, request.remote or "", token)
        response = web.json_response(self._describe(profile, True))
        if token:
            self._set_session(request, response, token)
        return response

    def _require_session(self, request: web.Request) -> None:
        if not self.authorized(request):
            raise ProfileError("Unlock this profile first", 401, "locked")

    async def delete(self, request: web.Request) -> web.StreamResponse:
        body = await self._body(request)
        self._require_manager(request)
        self.service.require_idle()
        profile = self.service.store.get(request.match_info["id"])
        credentials = await self.service.authenticate(
            profile, body.get("password"), request.remote or ""
        )
        return await self._stream(
            request,
            lambda emit: self.service.delete(
                profile, credentials, force=body.get("force") is True, emit=emit
            ),
        )

    async def rescue(self, request: web.Request) -> web.StreamResponse:
        body = await self._body(request)
        self._require_session(request)
        self.service.require_idle()
        return await self._stream(
            request, lambda emit: self.service.rescue(body.get("old_password"), emit)
        )

    async def folders(self, request: web.Request) -> web.Response:
        self._require_manager(request)
        self._require_session(request)
        listing = await asyncio.to_thread(
            self.service.policy.browse, request.query.get("path", "")
        )
        return web.json_response(listing, headers=NO_STORE)

    async def static(self, request: web.Request) -> web.StreamResponse:
        path = STATIC_FILES.get(request.match_info["name"])
        if path is None:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    # Wiring

    def _handle_errors(self, handler):
        async def wrapped(request: web.Request) -> web.StreamResponse:
            try:
                return await handler(request)
            except ProfileError as error:
                return web.json_response(
                    {"message": error.message, "code": error.code}, status=error.status
                )

        return wrapped

    def register(self, routes: web.RouteTableDef) -> None:
        for method, path, handler in (
            ("GET", "/state", self.state),
            ("GET", "/folders", self.folders),
            ("GET", "/static/{name}", self.static),
            ("POST", "/unlock", self.unlock),
            ("POST", "/lock", self.lock),
            ("POST", "/skip", self.skip),
            ("POST", "/activity", self.activity),
            ("POST", "/rescue", self.rescue),
            ("POST", "/profiles", self.create),
            ("POST", "/profiles/{id}", self.update),
            ("POST", "/profiles/{id}/delete", self.delete),
        ):
            routes.route(method, PREFIX + path)(self._handle_errors(handler))

    def _needs_gate(self, request: web.Request) -> bool:
        service = self.service
        if service.active is not None:
            return not self.authorized(request)
        if not service.store.profiles:
            return False
        skipped = request.cookies.get(self._cookie_name(request, "skip"), "")
        return not secrets.compare_digest(skipped.encode(), service.skip_token.encode())

    @staticmethod
    def _is_own_route(request: web.Request) -> bool:
        resource = request.match_info.route.resource
        canonical = resource.canonical if resource else ""
        return canonical.removeprefix("/api").startswith(PREFIX + "/")

    def middleware(self):
        @web.middleware
        async def guard(request: web.Request, handler):
            if self._is_own_route(request):
                return await handler(request)
            if request.path == "/" and request.method in ("GET", "HEAD") and self._needs_gate(request):
                return web.FileResponse(ROOT / "gate" / "gate.html", headers=PAGE_HEADERS)
            if not self.authorized(request):
                return web.json_response(
                    {"message": "This ComfyUI profile is locked", "code": "locked"}, status=401
                )
            self.service.requests.add(request, self._token(request))
            try:
                return await handler(request)
            finally:
                self.service.requests.remove(request)

        return guard
