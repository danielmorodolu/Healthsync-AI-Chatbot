import os
import re
import tempfile

# Dummy settings so the app can start without real keys. These must be set
# before the app module is imported.
_tmp = tempfile.mkdtemp(prefix="healthsync-tests-")
os.environ.update({
    "FLASK_SECRET_KEY": "test-secret",
    "INFERMEDICA_APP_ID": "test-id",
    "INFERMEDICA_APP_KEY": "test-key",
    "FITBIT_CLIENT_ID": "fitbit-id",
    "FITBIT_CLIENT_SECRET": "fitbit-secret",
    "FITBIT_ENABLED": "true",
    "AUTH0_DOMAIN": "example.eu.auth0.com",
    "AUTH0_CLIENT_ID": "auth0-id",
    "AUTH0_CLIENT_SECRET": "auth0-secret",
    "OPENAI_API_KEY": "",
    "SESSION_DIR": os.path.join(_tmp, "flask_session"),
    "SESSIONS_FILE": os.path.join(_tmp, "sessions.json"),
})

import pytest  # noqa: E402
import requests  # noqa: E402


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class FakeHTTP:
    """Stands in for requests.get/post. Routes are matched by regex on the URL,
    each with a queue of responses (the last one repeats)."""

    def __init__(self):
        self.routes = []
        self.calls = []

    def add(self, method, pattern, *responses):
        self.routes.append((method, re.compile(pattern), list(responses)))

    def _handle(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        for route_method, pattern, responses in self.routes:
            if route_method == method and pattern.search(url):
                return responses.pop(0) if len(responses) > 1 else responses[0]
        return FakeResponse(404, {})

    def get(self, url, **kwargs):
        return self._handle("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._handle("POST", url, **kwargs)

    def calls_to(self, pattern):
        return [c for c in self.calls if re.search(pattern, c["url"])]


@pytest.fixture
def http(monkeypatch):
    fake = FakeHTTP()
    monkeypatch.setattr(requests, "get", fake.get)
    monkeypatch.setattr(requests, "post", fake.post)
    return fake


@pytest.fixture
def app(http, tmp_path, monkeypatch):
    monkeypatch.setenv("SESSIONS_FILE", str(tmp_path / "sessions.json"))
    monkeypatch.setenv("SESSION_DIR", str(tmp_path / "flask_session"))
    from app import create_app
    application = create_app({"TESTING": True})
    return application


@pytest.fixture
def services(app):
    return app.extensions["healthsync"]


@pytest.fixture
def client(app):
    return app.test_client()


def sign_in(client, user_id="auth0|alice", **extra):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["auth0_user"] = {"sub": user_id, "name": "Test User", "email": "test@example.com"}
        sess.update(extra)
