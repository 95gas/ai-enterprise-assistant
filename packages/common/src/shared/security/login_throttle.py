from __future__ import annotations

import hashlib
import os
from typing import Any

import redis


class LoginThrottled(PermissionError):
    """Raised when an IP or account/IP pair exceeds the login limits."""

    def __init__(self, retry_after: int) -> None:
        self.retry_after = max(1, retry_after)
        super().__init__("Too many login attempts. Try again later.")


class LoginThrottle:
    """Redis-backed per-IP rate limiting and temporary failed-login lockout."""

    def __init__(self, client: Any | None = None) -> None:
        if client is None:
            url = os.getenv("REDIS_URL")
            if url:
                client = redis.Redis.from_url(url, decode_responses=True)
            else:
                client = redis.Redis(
                    host=os.getenv("REDIS_HOST", "localhost"),
                    port=int(os.getenv("REDIS_PORT", "6379")),
                    password=os.getenv("REDIS_PASSWORD") or None,
                    db=int(os.getenv("REDIS_DB", "0")),
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=2,
                )
        self.client = client
        self.namespace = os.getenv("LOGIN_THROTTLE_NAMESPACE", "askme:login:v1")
        self.ip_max_attempts = int(os.getenv("LOGIN_IP_MAX_ATTEMPTS", "120"))
        self.ip_window_seconds = int(os.getenv("LOGIN_IP_WINDOW_SECONDS", "60"))
        self.failure_max_attempts = int(os.getenv("LOGIN_FAILURE_MAX_ATTEMPTS", "5"))
        self.failure_window_seconds = int(
            os.getenv("LOGIN_FAILURE_WINDOW_SECONDS", "900")
        )
        self.lockout_seconds = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "900"))

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()

    def check(self, email: str, client_ip: str) -> None:
        """Enforce the IP rate limit and active account/IP lockout."""
        ip_hash = self._digest(client_ip or "unknown")
        identity_hash = self._digest(f"{email}\0{client_ip or 'unknown'}")
        lock_key = f"{self.namespace}:lock:{identity_hash}"
        if self.client.exists(lock_key):
            lock_ttl = int(self.client.ttl(lock_key))
            raise LoginThrottled(
                lock_ttl if lock_ttl > 0 else self.lockout_seconds
            )

        rate_key = f"{self.namespace}:rate:{ip_hash}"
        attempts = int(self.client.incr(rate_key))
        if attempts == 1:
            self.client.expire(rate_key, self.ip_window_seconds)
        if attempts > self.ip_max_attempts:
            raise LoginThrottled(int(self.client.ttl(rate_key)))

    def record_failure(self, email: str, client_ip: str) -> None:
        """Count a bad credential and impose a temporary lockout at threshold."""
        identity_hash = self._digest(f"{email}\0{client_ip or 'unknown'}")
        failure_key = f"{self.namespace}:failure:{identity_hash}"
        attempts = int(self.client.incr(failure_key))
        if attempts == 1:
            self.client.expire(failure_key, self.failure_window_seconds)
        if attempts >= self.failure_max_attempts:
            self.client.set(
                f"{self.namespace}:lock:{identity_hash}",
                "1",
                ex=self.lockout_seconds,
            )
            self.client.delete(failure_key)

    def record_success(self, email: str, client_ip: str) -> None:
        """Clear the failed-login state after successful authentication."""
        identity_hash = self._digest(f"{email}\0{client_ip or 'unknown'}")
        self.client.delete(
            f"{self.namespace}:failure:{identity_hash}",
            f"{self.namespace}:lock:{identity_hash}",
        )


default_login_throttle = LoginThrottle()
