from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from app import main, passwords
from app.auth import LoginThrottle, authenticate


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Give the login route a fresh throttle: 2 failures per 60 seconds."""
    fake = FakeClock()
    throttle = LoginThrottle(max_failures=2, window_seconds=60, clock=fake)
    monkeypatch.setattr(main, "login_throttle", throttle)
    return fake


@pytest.fixture
def other_client(client: TestClient) -> Iterator[TestClient]:
    with TestClient(client.app, client=("198.51.100.7", 50_000)) as test_client:
        yield test_client


def _status(client: TestClient, username: str, password: str) -> int:
    return client.post(
        "/login",
        json={"username": username, "password": password},
    ).status_code


@pytest.mark.parametrize("username", ["alice", "no-such-user"])
def test_repeated_failures_are_limited_until_the_window_ends(
    client: TestClient,
    clock: FakeClock,
    username: str,
) -> None:
    assert _status(client, username, "wrong") == 401
    assert _status(client, username, "wrong") == 401

    clock.now += 20
    limited = client.post(
        "/login",
        json={"username": username, "password": f"{username}-password"},
    )
    assert limited.status_code == 429
    assert limited.json() == {"detail": "too many failed logins"}
    assert limited.headers["Retry-After"] == "40"

    clock.now += 40
    expected = 200 if username == "alice" else 401
    assert _status(client, username, f"{username}-password") == expected


def test_one_client_cannot_lock_a_customer_out_of_another(
    client: TestClient,
    other_client: TestClient,
    clock: FakeClock,
) -> None:
    del clock
    for _ in range(3):
        last = _status(other_client, "alice", "wrong")

    assert last == 429
    assert _status(client, "alice", "alice-password") == 200
    assert _status(other_client, "bob", "bob-password") == 200


def test_successful_login_clears_earlier_failures(
    client: TestClient,
    clock: FakeClock,
) -> None:
    del clock
    for _ in range(2):
        assert _status(client, "alice", "wrong") == 401
        assert _status(client, "alice", "alice-password") == 200


def test_throttle_memory_is_bounded() -> None:
    clock = FakeClock()
    throttle = LoginThrottle(
        max_failures=1,
        window_seconds=60,
        max_entries=3,
        clock=clock,
    )
    for number in range(10):
        assert throttle.reserve("client", f"user-{number}") == 0
    assert len(throttle) == 3
    assert throttle.reserve("client", "user-9") == 60

    clock.now += 60
    assert throttle.reserve("client", "user-9") == 0
    assert len(throttle) == 1


def test_unknown_user_does_the_same_hash_work_as_a_known_user(
    isolated_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del isolated_db
    calls: list[tuple[str, int]] = []
    real_hash: Callable[[str, str], str] = passwords.hash_password

    def recording_hash(password: str, salt: str) -> str:
        calls.append((password, len(salt)))
        return real_hash(password, salt)

    monkeypatch.setattr(passwords, "hash_password", recording_hash)

    assert authenticate("alice", "wrong") is None
    known_user_calls = calls.copy()
    calls.clear()
    assert authenticate("no-such-user", "wrong") is None

    assert calls == known_user_calls == [("wrong", 32)]
