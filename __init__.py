"""ComfyUI User Profiles: password-protected profiles with encrypted folders."""

import atexit
import logging

__version__ = "1.0.0"  # x-release-please-version

WEB_DIRECTORY = "./web"
NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

# A watchdog that is still encrypting stops within moments of being asked.
LOCK_TIMEOUT = 30

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]


def _setup() -> None:
    from server import PromptServer

    from .profiles import instance_lock
    from .profiles.host import ComfyHost
    from .profiles.routes import Api
    from .profiles.service import ProfileService
    from .profiles.store import Store
    from .profiles.watchdog import Watchdog

    server = PromptServer.instance
    host = ComfyHost(server)
    directory = host.user / "user_profiles"
    directory.mkdir(parents=True, exist_ok=True)
    instance_lock.request(directory / ".lock", LOCK_TIMEOUT)
    host.clear_previews()

    store = Store(directory)
    watchdog = Watchdog(directory, host.base, [host.input, host.output]) if store.watchdog else None
    service = ProfileService(host, store, watchdog)
    api = Api(service)
    api.register(server.routes)
    server.app.middlewares.append(api.middleware())

    async def start_background(_app) -> None:
        service.run_detached(service.run_background())

    server.app.on_startup.append(start_background)
    atexit.register(service.shutdown)


try:
    _setup()
except RuntimeError as error:
    logging.error("[User Profiles] Disabled: %s", error)
    WEB_DIRECTORY = None
