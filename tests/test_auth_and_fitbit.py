from urllib.parse import parse_qs, urlparse

from flask import session

from conftest import FakeResponse, sign_in


def test_auth0_login_sends_state(client):
    response = client.get("/auth0/login")
    query = parse_qs(urlparse(response.headers["Location"]).query)
    assert query["state"][0]
    with client.session_transaction() as sess:
        assert sess["oauth_state"] == query["state"][0]


def test_auth0_callback_rejects_wrong_state(client, http):
    client.get("/auth0/login")
    response = client.get("/auth0/callback?code=abc&state=forged")
    assert response.status_code == 400
    assert http.calls == []


def test_auth0_callback_uses_the_users_own_id(client, http):
    http.add("POST", r"/oauth/token$", FakeResponse(200, {"access_token": "a", "id_token": "i"}))
    http.add("GET", r"/userinfo$", FakeResponse(200, {"sub": "google-oauth2|123", "email": "dan@example.com", "name": "Dan"}))
    login = client.get("/auth0/login")
    state = parse_qs(urlparse(login.headers["Location"]).query)["state"][0]

    response = client.get(f"/auth0/callback?code=abc&state={state}")
    assert response.status_code == 302
    with client.session_transaction() as sess:
        assert sess["user_id"] == "google-oauth2|123"
        assert sess["auth0_user"]["email"] == "dan@example.com"
        assert "access_token" not in sess


def test_profile_shows_email(client):
    sign_in(client)
    assert b"test@example.com" in client.get("/profile").data
    assert b"Change Password" not in client.get("/profile").data


def test_fitbit_login_asks_for_dashboard_scopes_and_pkce(client):
    response = client.get("/fitbit/login")
    query = parse_qs(urlparse(response.headers["Location"]).query)
    for scope in ["heartrate", "oxygen_saturation", "activity", "sleep", "weight", "nutrition"]:
        assert scope in query["scope"][0]
    assert query["code_challenge_method"] == ["S256"]


def test_fitbit_callback_signs_user_in(client, http):
    http.add("POST", r"fitbit\.com/oauth2/token$", FakeResponse(200, {
        "access_token": "access-1", "refresh_token": "refresh-1", "user_id": "ABC123", "scope": "heartrate"}))
    login = client.get("/fitbit/login")
    state = parse_qs(urlparse(login.headers["Location"]).query)["state"][0]
    assert client.get(f"/callback?code=xyz&state={state}").status_code == 302
    with client.session_transaction() as sess:
        assert sess["user_id"] == "fitbit|ABC123"
        assert sess["access_token"] == "access-1"


def test_refreshed_fitbit_tokens_are_saved_for_next_time(app, http, services):
    fitbit = services["fitbit"]
    http.add("GET", r"/spo2/date/\d{4}-\d\d-\d\d\.json$", FakeResponse(401), FakeResponse(200, {"value": {"avg": 96.5}}))
    http.add("GET", r"/activities/heart/", FakeResponse(200, {"activities-heart": [{"value": {"restingHeartRate": 61}}]}))
    http.add("POST", r"oauth2/token$", FakeResponse(200, {"access_token": "access-2", "refresh_token": "refresh-2"}))

    with app.test_request_context():
        session.update({"access_token": "access-1", "refresh_token": "refresh-1"})
        data = fitbit.get_basic_fitbit_data()
        assert data == {"sp02": 96.5, "heart_rate": 61}
        # Fitbit refresh tokens work once, so the new pair must replace the old one.
        assert session["access_token"] == "access-2"
        assert session["refresh_token"] == "refresh-2"

    refresh_call = http.calls_to(r"oauth2/token$")[0]
    assert refresh_call["data"]["refresh_token"] == "refresh-1"
    retried = [c for c in http.calls_to(r"/spo2/") if c["headers"]["Authorization"] == "Bearer access-2"]
    assert retried


def test_fitbit_rate_limit_is_reported(app, http, services):
    http.add("GET", r"/spo2/", FakeResponse(429))
    with app.test_request_context():
        session["access_token"] = "access-1"
        assert services["fitbit"].get_basic_fitbit_data()["sp02"] == "Rate Limit Exceeded"


def test_dashboard_works_for_fitbit_user(client, http):
    http.add("GET", r"/spo2/", FakeResponse(200, {"value": {"avg": 97}}))
    http.add("GET", r"/activities/heart/", FakeResponse(200, {"activities-heart": [{"value": {
        "restingHeartRate": 60, "heartRateZones": [{"name": "Fat Burn", "caloriesOut": 120.5, "minutes": 30}]}}]}))
    http.add("GET", r"/activities/date/", FakeResponse(200, {"summary": {
        "steps": 12000, "distances": [{"distance": 8.1}], "caloriesOut": 2500, "floors": 4,
        "fairlyActiveMinutes": 10, "veryActiveMinutes": 20}}))
    http.add("GET", r"/sleep/", FakeResponse(200, {"sleep": [{"duration": 27000000, "levels": {"summary": {
        "light": {"minutes": 200}, "deep": {"minutes": 80}, "rem": {"minutes": 90}, "wake": {"minutes": 30}}}}]}))
    http.add("GET", r"/weight/", FakeResponse(200, {"weight": [{"weight": 75, "bmi": 23.1, "fat": 18}]}))
    http.add("GET", r"/foods/log/water/", FakeResponse(200, {"summary": {"water": 1500}}))
    http.add("GET", r"/foods/log/date/", FakeResponse(200, {"summary": {"calories": 2100}}))
    with client.session_transaction() as sess:
        sess.update({"user_id": "fitbit|ABC", "fitbit_user": {"user_id": "ABC"}, "access_token": "t"})

    response = client.get("/health_dashboard")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "12000" in page and "100" in page


def test_fitbit_sign_in_is_off_by_default(http, tmp_path, monkeypatch):
    monkeypatch.delenv("FITBIT_ENABLED")
    monkeypatch.setenv("SESSIONS_FILE", str(tmp_path / "s.json"))
    monkeypatch.setenv("SESSION_DIR", str(tmp_path / "fs"))
    from app import create_app
    client = create_app({"TESTING": True}).test_client()
    response = client.get("/fitbit/login")
    assert response.status_code == 302 and response.headers["Location"].endswith("/")
    assert client.get("/callback?code=x&state=y").status_code == 302
    assert http.calls == []


def test_fitbit_button_is_greyed_out_when_off(http, tmp_path, monkeypatch):
    monkeypatch.delenv("FITBIT_ENABLED")
    monkeypatch.setenv("SESSIONS_FILE", str(tmp_path / "s.json"))
    monkeypatch.setenv("SESSION_DIR", str(tmp_path / "fs"))
    from app import create_app
    page = create_app({"TESTING": True}).test_client().get("/").get_data(as_text=True)
    assert "Login with Fitbit" in page and "disabled" in page
    assert "/fitbit/login" not in page
    assert "/auth0/login" in page


def test_fitbit_button_works_when_switched_on(client):
    assert "/fitbit/login" in client.get("/").get_data(as_text=True)
