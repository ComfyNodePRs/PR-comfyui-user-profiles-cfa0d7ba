"""Sessions and brute-force protection."""

from __future__ import annotations

import hashlib
import secrets
import time

from .errors import ProfileError

FREE_ATTEMPTS = 5
BASE_DELAY = 30
MAX_DELAY = 900
MAX_TRACKED = 10_000


class Sessions:
    """Random tokens, kept hashed in memory, that live only while a profile is unlocked."""

    def __init__(self):
        self._digests: set[str] = set()

    @staticmethod
    def new_token() -> str:
        return secrets.token_urlsafe(32)

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "surrogateescape")).hexdigest()

    def add(self, token: str) -> None:
        self._digests.add(self._digest(token))

    def valid(self, token: str | None) -> bool:
        return bool(token) and self._digest(token) in self._digests

    def keep_only(self, token: str | None) -> None:
        self._digests = {self._digest(token)} & self._digests if token else set()

    def clear(self) -> None:
        self._digests.clear()


class OpenRequests:
    """Requests being served, with the session they were admitted with.

    A websocket or slow upload accepted before a profile was unlocked would otherwise
    keep running inside it.
    """

    def __init__(self, sessions: Sessions):
        self._sessions = sessions
        self._open: dict[int, tuple] = {}

    def add(self, request, token: str | None) -> None:
        self._open[id(request)] = (request, token)

    def remove(self, request) -> None:
        self._open.pop(id(request), None)

    def abort_unauthorized(self) -> None:
        for request, token in list(self._open.values()):
            if request.transport is not None and not self._sessions.valid(token):
                request.transport.abort()


class AttemptLimiter:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._attempts: dict[tuple[str, str], tuple[int, float]] = {}

    def check(self, remote: str, profile_id: str) -> None:
        _, blocked_until = self._attempts.get((remote, profile_id), (0, 0.0))
        remaining = blocked_until - self._clock()
        if remaining > 0:
            raise ProfileError(
                f"Too many attempts. Try again in {int(remaining) + 1} seconds", 429, "rate_limited"
            )

    def fail(self, remote: str, profile_id: str) -> None:
        count = self._attempts.get((remote, profile_id), (0, 0.0))[0] + 1
        delay = 0
        if count >= FREE_ATTEMPTS:
            delay = min(BASE_DELAY * 2 ** min(count - FREE_ATTEMPTS, 10), MAX_DELAY)
        if len(self._attempts) >= MAX_TRACKED:
            self._attempts.pop(next(iter(self._attempts)))
        self._attempts[(remote, profile_id)] = (count, self._clock() + delay)

    def succeed(self, remote: str, profile_id: str) -> None:
        self._attempts.pop((remote, profile_id), None)
