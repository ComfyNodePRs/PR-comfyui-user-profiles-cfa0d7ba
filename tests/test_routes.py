import asyncio
import json

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from profiles.routes import Api, _is_loopback

HEADERS = {"X-User-Profiles": "1"}
PASSWORD = "correct horse"


@pytest.fixture
def scenario(service):
    """Run an async test against a small server that mimics ComfyUI's route setup."""

    def start(test):
        async def main():
            routes = web.RouteTableDef()

            @routes.get("/")
            async def index(_):
                return web.Response(text="comfy")

            @routes.get("/view")
            async def view(_):
                return web.Response(text="image")

            @routes.get("/ws")
            async def websocket(request):
                socket = web.WebSocketResponse()
                await socket.prepare(request)
                async for _ in socket:
                    pass
                return socket

            api = Api(service)
            api.register(routes)
            prefixed = web.RouteTableDef()
            for route in routes:
                prefixed.route(route.method, "/api" + route.path)(route.handler)
            app = web.Application(middlewares=[api.middleware()])
            app.add_routes(prefixed)
            app.add_routes(routes)
            server = TestServer(app)
            async with TestClient(server) as owner, TestClient(server) as stranger:
                await test(owner, stranger)

        asyncio.run(main())

    return start


async def post(client, path, headers=HEADERS, **body):
    response = await client.post("/user-profiles" + path, json=body, headers=headers)
    text = await response.text()
    return response, [json.loads(line) for line in text.splitlines() if line]


async def create(client, name="Private", **data):
    response, body = await post(
        client, "/profiles", **{"name": name, "password": PASSWORD, "encrypt": True, **data}
    )
    assert response.status == 201, body
    return body[0]["id"]


async def get(client, path, **options):
    response = await client.get(path, **options)
    return response.status, await response.text()


def test_gate_and_isolation(scenario):
    async def check(owner, stranger):
        assert await get(owner, "/") == (200, "comfy")
        profile_id = await create(owner)
        assert "gate.js" in (await get(owner, "/"))[1]

        response, events = await post(owner, "/unlock", id=profile_id, password=PASSWORD)
        assert events[-1] == {"type": "done", "processed": 0, "failures": []}
        cookie = response.headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Lax" in cookie

        for path in ("/", "/view", "/api/view"):
            assert (await get(owner, path))[0] == 200
        for path in ("/view", "/api/view", "/unknown", "/user-profiles/../view", "/user-profiles-x"):
            assert (await get(stranger, path))[0] in (401, 404)
        assert (await get(stranger, "/view"))[0] == 401
        assert "gate.js" in (await get(stranger, "/"))[1]

        await post(owner, "/lock")
        assert "gate.js" in (await get(owner, "/"))[1]

    scenario(check)


def test_second_browser_needs_the_password(scenario):
    async def check(owner, stranger):
        profile_id = await create(owner)
        await post(owner, "/unlock", id=profile_id, password=PASSWORD)
        response, _ = await post(stranger, "/unlock", id=profile_id, password="wrong")
        assert response.status == 401
        assert (await get(stranger, "/view"))[0] == 401
        await post(stranger, "/unlock", id=profile_id, password=PASSWORD)
        assert (await get(stranger, "/view"))[0] == 200
        assert (await get(owner, "/view"))[0] == 200

    scenario(check)


def test_sockets_need_the_current_session(scenario):
    async def check(owner, stranger):
        async def closed(socket):
            return (await socket.receive(timeout=3)).type in (
                WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR
            )

        profile_id = await create(owner)
        early = [await client.ws_connect("/ws?clientId=same") for client in (stranger, owner)]
        await post(owner, "/unlock", id=profile_id, password=PASSWORD, client_id="same")
        assert all([await closed(socket) for socket in early])
        with pytest.raises(WSServerHandshakeError):
            await stranger.ws_connect("/ws")

        await post(stranger, "/unlock", id=profile_id, password=PASSWORD)
        second = await stranger.ws_connect("/ws")
        await post(owner, f"/profiles/{profile_id}", password=PASSWORD, new_password="another one")
        assert await closed(second)
        current = await owner.ws_connect("/ws")
        with pytest.raises(asyncio.TimeoutError):
            await current.receive(timeout=0.2)
        for socket in (*early, second, current):
            await socket.close()

    scenario(check)


def test_password_change_signs_out_other_browsers(scenario):
    async def check(owner, stranger):
        profile_id = await create(owner)
        for client in (owner, stranger):
            await post(client, "/unlock", id=profile_id, password=PASSWORD)
        response, body = await post(
            owner, f"/profiles/{profile_id}", password=PASSWORD, new_password="another one"
        )
        assert response.status == 200, body
        assert (await get(owner, "/view"))[0] == 200
        assert (await get(stranger, "/view"))[0] == 401

    scenario(check)


def test_state_hides_details_from_strangers(scenario):
    async def check(owner, stranger):
        profile_id = await create(owner)
        await post(owner, "/unlock", id=profile_id, password=PASSWORD)
        mine = json.loads((await get(owner, "/user-profiles/state"))[1])
        theirs = json.loads((await get(stranger, "/user-profiles/state"))[1])
        assert mine["active"] == profile_id and "output_folder" in mine["profiles"][0]
        assert theirs["active"] is None and theirs["in_use"]
        assert set(theirs["profiles"][0]) == {"id", "name", "protected", "encrypt"}

    scenario(check)


def test_remote_clients_cannot_manage(scenario, service, monkeypatch):
    async def check(owner, stranger):
        profile_id = await create(owner)
        other_id = await create(owner, "Other")
        monkeypatch.setattr(Api, "can_manage", lambda *_: False)
        for path in ("/profiles", f"/profiles/{profile_id}", f"/profiles/{profile_id}/delete"):
            response, _ = await post(stranger, path, name="x", password=PASSWORD)
            assert response.status == 403
        assert (await get(stranger, "/user-profiles/folders"))[0] == 403

        await post(owner, "/unlock", id=profile_id, password=PASSWORD)
        for path in ("/lock", "/unlock"):
            response, _ = await post(stranger, path, id=other_id, password=PASSWORD)
            assert response.status == 403
        assert service.active.id == profile_id

    scenario(check)


def test_management_requires_direct_local_access(scenario):
    async def check(owner, _):
        for headers in ({"X-Forwarded-For": "1.2.3.4"}, {"Host": "evil.example"}):
            response, _ = await post(owner, "/profiles", headers={**HEADERS, **headers}, name="x")
            assert response.status == 403

    scenario(check)


def test_posts_need_the_custom_header(scenario):
    async def check(owner, _):
        response, _ = await post(owner, "/profiles", headers={}, name="x")
        assert response.status == 403

    scenario(check)


def test_attempts_are_limited(scenario):
    async def check(owner, _):
        profile_id = await create(owner)
        for expected in [401] * 5 + [429]:
            response, _ = await post(owner, "/unlock", id=profile_id, password="wrong")
            assert response.status == expected

    scenario(check)


def test_skip_lasts_until_the_next_lock(scenario):
    async def check(owner, _):
        profile_id = await create(owner)
        await post(owner, "/skip")
        assert await get(owner, "/") == (200, "comfy")
        await post(owner, "/unlock", id=profile_id, password=PASSWORD)
        await post(owner, "/lock")
        assert "gate.js" in (await get(owner, "/"))[1]

    scenario(check)


def test_static_files_are_an_allowlist(scenario):
    async def check(owner, _):
        assert (await get(owner, "/user-profiles/static/client.js"))[0] == 200
        for name in ("main.js", "..%2F__init__.py", "nope"):
            assert (await get(owner, f"/user-profiles/static/{name}"))[0] == 404

    scenario(check)


@pytest.mark.parametrize(
    ("host", "expected"),
    [("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True), ("localhost", True),
     ("192.168.0.2", False), ("localhost.evil.com", False), (None, False)],
)
def test_loopback(host, expected):
    assert _is_loopback(host) is expected
