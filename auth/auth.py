import base64
import hashlib
import logging
import secrets
from urllib.parse import urlencode

import requests
from decouple import config
from flask import redirect, request, session, url_for

logger = logging.getLogger(__name__)

TIMEOUT = 15  # seconds
PRODUCTION_URL = "https://healthsync-ai-chatbot.onrender.com"

# heartrate/oxygen_saturation for the chat page; activity, sleep, weight and
# nutrition for the health dashboard.
FITBIT_SCOPES = "activity heartrate oxygen_saturation sleep weight nutrition"


class AuthManager:
    """Sign-in with Fitbit (OAuth 2.0 + PKCE) or Auth0 (OpenID Connect)."""

    def __init__(self, app):
        self.app = app
        self.auth0_domain = config("AUTH0_DOMAIN")
        self.auth0_client_id = config("AUTH0_CLIENT_ID")
        self.auth0_client_secret = config("AUTH0_CLIENT_SECRET")
        # Optional: Google switched off the Fitbit Web API in November 2026.
        self.fitbit_client_id = config("FITBIT_CLIENT_ID", default="")
        self.fitbit_client_secret = config("FITBIT_CLIENT_SECRET", default="")
        self.fitbit_enabled = config("FITBIT_ENABLED", default=False, cast=bool) and bool(self.fitbit_client_id)
        self.fitbit_auth_url = "https://www.fitbit.com/oauth2/authorize"
        self.fitbit_token_url = "https://api.fitbit.com/oauth2/token"

        production = config("ENVIRONMENT", default="development").lower() == "production"
        default_base = PRODUCTION_URL if production else "http://127.0.0.1:5000"
        self.auth0_callback_url = config("AUTH0_CALLBACK_URL", default=f"{default_base}/auth0/callback")
        self.fitbit_redirect_uri = config("FITBIT_REDIRECT_URI", default=f"{default_base}/callback")

        app.add_url_rule("/auth0/login", "auth0_login", self.auth0_login)
        app.add_url_rule("/auth0/callback", "auth0_callback", self.auth0_callback)
        app.add_url_rule("/auth0/logout", "auth0_logout", self.auth0_logout)
        app.add_url_rule("/fitbit/login", "fitbit_login", self.fitbit_login)
        app.add_url_rule("/callback", "callback", self.callback)
        app.add_url_rule("/logout", "logout", self.logout)

    @staticmethod
    def generate_pkce_values():
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = base64.urlsafe_b64encode(
            hashlib.sha256(code_verifier.encode("utf-8")).digest()
        ).rstrip(b"=").decode("utf-8")
        state = secrets.token_urlsafe(16)
        return code_verifier, code_challenge, state

    @staticmethod
    def _state_matches():
        expected = session.pop("oauth_state", None)
        received = request.args.get("state")
        return bool(expected and received and secrets.compare_digest(expected, received))

    @staticmethod
    def _start_user_session(user_id, **values):
        # A fresh session on every sign-in, so nothing carries over from before.
        session.clear()
        session["user_id"] = user_id
        session.update(values)
        session.permanent = True

    # Auth0

    def auth0_login(self):
        state = secrets.token_urlsafe(16)
        session["oauth_state"] = state
        params = {
            "response_type": "code",
            "client_id": self.auth0_client_id,
            "redirect_uri": self.auth0_callback_url,
            "scope": "openid profile email",
            "state": state,
        }
        return redirect(f"https://{self.auth0_domain}/authorize?{urlencode(params)}")

    def auth0_callback(self):
        code = request.args.get("code")
        if not code or not self._state_matches():
            logger.warning("Auth0 callback rejected: missing code or state mismatch")
            return "Sign-in failed. Please try again.", 400

        try:
            token_response = requests.post(
                f"https://{self.auth0_domain}/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "client_id": self.auth0_client_id,
                    "client_secret": self.auth0_client_secret,
                    "code": code,
                    "redirect_uri": self.auth0_callback_url,
                },
                timeout=TIMEOUT,
            )
            if token_response.status_code != 200:
                logger.error("Auth0 token exchange returned %s", token_response.status_code)
                return "Sign-in failed. Please try again.", 400

            userinfo = requests.get(
                f"https://{self.auth0_domain}/userinfo",
                headers={"Authorization": f"Bearer {token_response.json()['access_token']}"},
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error("Auth0 request failed: %s", type(e).__name__)
            return "Sign-in failed. Please try again.", 502
        if userinfo.status_code != 200 or not userinfo.json().get("sub"):
            logger.error("Auth0 userinfo returned %s", userinfo.status_code)
            return "Sign-in failed. Please try again.", 400

        info = userinfo.json()
        self._start_user_session(
            info["sub"],
            auth0_user={"sub": info["sub"], "name": info.get("name"), "email": info.get("email")},
        )
        return redirect(url_for("chat_get"))

    def auth0_logout(self):
        session.clear()
        params = {"client_id": self.auth0_client_id, "returnTo": url_for("index", _external=True)}
        return redirect(f"https://{self.auth0_domain}/v2/logout?{urlencode(params)}")

    # Fitbit

    def fitbit_login(self):
        if not self.fitbit_enabled:
            return redirect(url_for("index"))
        code_verifier, code_challenge, state = self.generate_pkce_values()
        session["code_verifier"] = code_verifier
        session["oauth_state"] = state
        params = {
            "response_type": "code",
            "client_id": self.fitbit_client_id,
            "redirect_uri": self.fitbit_redirect_uri,
            "scope": FITBIT_SCOPES,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "state": state,
        }
        return redirect(f"{self.fitbit_auth_url}?{urlencode(params)}")

    def callback(self):
        if not self.fitbit_enabled:
            return redirect(url_for("index"))
        code = request.args.get("code")
        code_verifier = session.pop("code_verifier", None)
        if not code or not code_verifier or not self._state_matches():
            logger.warning("Fitbit callback rejected: missing code/verifier or state mismatch")
            return "Sign-in failed. Please try again.", 400

        auth_header = base64.b64encode(f"{self.fitbit_client_id}:{self.fitbit_client_secret}".encode()).decode()
        try:
            token_response = requests.post(
                self.fitbit_token_url,
                headers={"Authorization": f"Basic {auth_header}"},
                data={
                    "grant_type": "authorization_code",
                    "client_id": self.fitbit_client_id,
                    "code": code,
                    "redirect_uri": self.fitbit_redirect_uri,
                    "code_verifier": code_verifier,
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error("Fitbit token request failed: %s", type(e).__name__)
            return "Sign-in failed. Please try again.", 502
        if token_response.status_code != 200:
            logger.error("Fitbit token exchange returned %s", token_response.status_code)
            return "Sign-in failed. Please try again.", 400

        token_data = token_response.json()
        fitbit_user_id = token_data.get("user_id")
        if not fitbit_user_id:
            logger.error("Fitbit token response had no user_id")
            return "Sign-in failed. Please try again.", 400

        self._start_user_session(
            f"fitbit|{fitbit_user_id}",
            fitbit_user={"user_id": fitbit_user_id},
            access_token=token_data["access_token"],
            refresh_token=token_data.get("refresh_token"),
        )
        logger.info("Fitbit sign-in complete (scopes: %s)", token_data.get("scope"))
        return redirect(url_for("chat_get"))

    def logout(self):
        session.clear()
        return redirect(url_for("index"))
