import pytest

from src.shared.security.login_throttle import LoginThrottle, LoginThrottled


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.expirations = {}

    def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    def expire(self, key, seconds):
        self.expirations[key] = seconds

    def ttl(self, key):
        return self.expirations.get(key, -2)

    def exists(self, key):
        return key in self.values

    def set(self, key, value, ex):
        self.values[key] = value
        self.expirations[key] = ex

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)
            self.expirations.pop(key, None)


def test_failed_login_threshold_locks_account_and_success_clears_lock(monkeypatch):
    monkeypatch.setenv("LOGIN_FAILURE_MAX_ATTEMPTS", "2")
    client = FakeRedis()
    throttle = LoginThrottle(client)

    throttle.record_failure("user@example.test", "192.0.2.1")
    throttle.record_failure("user@example.test", "192.0.2.1")

    with pytest.raises(LoginThrottled):
        throttle.check("user@example.test", "192.0.2.1")

    throttle.record_success("user@example.test", "192.0.2.1")
    throttle.check("user@example.test", "192.0.2.1")


def test_ip_rate_limit_is_enforced(monkeypatch):
    monkeypatch.setenv("LOGIN_IP_MAX_ATTEMPTS", "1")
    client = FakeRedis()
    throttle = LoginThrottle(client)

    throttle.check("first@example.test", "192.0.2.8")
    with pytest.raises(LoginThrottled):
        throttle.check("second@example.test", "192.0.2.8")
