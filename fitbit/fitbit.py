import base64
import logging
from datetime import datetime, timedelta

import requests
from decouple import config
from flask import session

logger = logging.getLogger(__name__)

API_ROOT = "https://api.fitbit.com"
TOKEN_URL = f"{API_ROOT}/oauth2/token"
TIMEOUT = 15  # seconds
CACHE_MINUTES = 15
RATE_LIMITED = "Rate Limit Exceeded"
NA = "N/A"


class RateLimited(Exception):
    pass


def empty_basic_data():
    return {"sp02": NA, "heart_rate": NA}


def empty_all_data():
    return {
        "sp02": NA,
        "heart_rate": NA,
        "heart_rate_zones": {
            zone: {"caloriesOut": NA, "minutes": NA}
            for zone in ("out_of_range", "fat_burn", "cardio", "peak")
        },
        "steps": NA,
        "distance": NA,
        "calories": NA,
        "active_minutes": NA,
        "floors": NA,
        "sleep_duration": NA,
        "sleep_stages": {"light": NA, "deep": NA, "rem": NA, "wake": NA},
        "weight": NA,
        "bmi": NA,
        "body_fat": NA,
        "water": NA,
        "calories_in": NA,
    }


class FitbitClient:
    """Fitbit Web API client.

    Note: Google switched off the Fitbit Web API on 2 November 2026 in favour
    of the Google Health API, so these calls no longer return data. The code
    is kept as a record of the original project.

    The access and refresh tokens live in the signed-in user's Flask session,
    so one client instance can safely serve every user. Refreshed tokens are
    written back to the session (Fitbit refresh tokens can only be used once).
    """

    def __init__(self):
        self.client_id = config("FITBIT_CLIENT_ID", default="")
        self.client_secret = config("FITBIT_CLIENT_SECRET", default="")

    # Tokens

    @property
    def access_token(self):
        return session.get("access_token")

    @property
    def refresh_token(self):
        return session.get("refresh_token")

    def refresh_access_token(self):
        if not self.refresh_token:
            logger.warning("No Fitbit refresh token in session")
            return False
        auth_header = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        try:
            response = requests.post(
                TOKEN_URL,
                headers={"Authorization": f"Basic {auth_header}"},
                data={"grant_type": "refresh_token", "refresh_token": self.refresh_token},
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error("Fitbit token refresh failed: %s", type(e).__name__)
            return False
        if response.status_code != 200:
            logger.error("Fitbit token refresh returned %s", response.status_code)
            return False
        token_data = response.json()
        session["access_token"] = token_data["access_token"]
        session["refresh_token"] = token_data.get("refresh_token", self.refresh_token)
        session.modified = True
        logger.info("Refreshed Fitbit access token")
        return True

    # Requests

    def _get(self, path):
        """GETs an API path. Refreshes the token once on 401. Returns JSON or None."""
        for attempt in range(2):
            try:
                response = requests.get(
                    f"{API_ROOT}{path}",
                    headers={"Authorization": f"Bearer {self.access_token}"},
                    timeout=TIMEOUT,
                )
            except requests.RequestException as e:
                logger.error("Fitbit request failed: %s", type(e).__name__)
                return None
            if response.status_code == 429:
                raise RateLimited()
            if response.status_code == 401 and attempt == 0 and self.refresh_access_token():
                continue
            if response.status_code != 200:
                logger.info("Fitbit %s returned %s", path.split("/date/")[0], response.status_code)
                return None
            return response.json()
        return None

    @staticmethod
    def _dates():
        today = datetime.now().strftime("%Y-%m-%d")
        week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        return today, week_ago

    def _cached(self, key):
        if key in session and f"{key}_timestamp" in session:
            fetched = datetime.fromisoformat(session[f"{key}_timestamp"])
            if datetime.now() - fetched < timedelta(minutes=CACHE_MINUTES):
                return session[key]
        return None

    def _cache(self, key, data):
        session[key] = data
        session[f"{key}_timestamp"] = datetime.now().isoformat()

    # Metrics

    def _spo2(self):
        today, week_ago = self._dates()
        data = self._get(f"/1/user/-/spo2/date/{today}.json")
        if isinstance(data, dict) and data.get("value", {}).get("avg"):
            return data["value"]["avg"]
        history = self._get(f"/1/user/-/spo2/date/{week_ago}/{today}.json")
        for entry in reversed(history if isinstance(history, list) else []):
            if entry.get("value", {}).get("avg"):
                return entry["value"]["avg"]
        return NA

    def _heart(self):
        """Returns (resting heart rate, heart-rate zones list) for the latest day with data."""
        today, week_ago = self._dates()
        data = self._get(f"/1/user/-/activities/heart/date/{today}/1d/1m.json")
        days = (data or {}).get("activities-heart", [])
        if days and days[0].get("value", {}).get("restingHeartRate"):
            value = days[0]["value"]
            return value["restingHeartRate"], value.get("heartRateZones", [])
        history = self._get(f"/1/user/-/activities/heart/date/{week_ago}/{today}.json")
        for entry in reversed((history or {}).get("activities-heart", [])):
            value = entry.get("value", {})
            if value.get("restingHeartRate"):
                return value["restingHeartRate"], value.get("heartRateZones", [])
        return NA, []

    def _latest(self, path_today, path_range, key):
        """Returns the first item under `key` for today, else from the past week."""
        today, week_ago = self._dates()
        data = self._get(path_today.format(today=today))
        if data and data.get(key):
            return data[key][0]
        data = self._get(path_range.format(today=today, week_ago=week_ago))
        if data and data.get(key):
            return data[key][0]
        return {}

    def get_basic_fitbit_data(self):
        """SpO2 and resting heart rate, for the chat page."""
        cached = self._cached("fitbit_basic_data")
        if cached:
            return cached
        if not self.access_token:
            return empty_basic_data()
        try:
            data = {"sp02": self._spo2(), "heart_rate": self._heart()[0]}
        except RateLimited:
            logger.warning("Fitbit rate limit reached")
            return {"sp02": RATE_LIMITED, "heart_rate": RATE_LIMITED}
        self._cache("fitbit_basic_data", data)
        return data

    def get_all_fitbit_data(self):
        """Everything shown on the health dashboard."""
        cached = self._cached("fitbit_all_data")
        if cached:
            return cached
        data = empty_all_data()
        if not self.access_token:
            return data
        today, _ = self._dates()
        try:
            data["sp02"] = self._spo2()
            data["heart_rate"], zones = self._heart()
            for zone in zones:
                name = zone.get("name", "").lower().replace(" ", "_")
                data["heart_rate_zones"][name] = {
                    "caloriesOut": zone.get("caloriesOut", NA),
                    "minutes": zone.get("minutes", NA),
                }

            activity = (self._get(f"/1/user/-/activities/date/{today}.json") or {}).get("summary", {})
            if activity:
                distances = activity.get("distances") or [{}]
                data["steps"] = activity.get("steps", NA)
                data["distance"] = distances[0].get("distance", NA)
                data["calories"] = activity.get("caloriesOut", NA)
                data["active_minutes"] = activity.get("fairlyActiveMinutes", 0) + activity.get("veryActiveMinutes", 0)
                data["floors"] = activity.get("floors", NA)

            sleep = self._latest(
                "/1.2/user/-/sleep/date/{today}.json",
                "/1.2/user/-/sleep/date/{week_ago}/{today}.json",
                "sleep",
            )
            if sleep.get("duration"):
                data["sleep_duration"] = round(sleep["duration"] / 60000)  # ms -> minutes
            stages = sleep.get("levels", {}).get("summary", {})
            if stages:
                data["sleep_stages"] = {
                    stage: stages.get(stage, {}).get("minutes", NA) for stage in ("light", "deep", "rem", "wake")
                }

            weight = self._latest(
                "/1/user/-/body/log/weight/date/{today}.json",
                "/1/user/-/body/log/weight/date/{week_ago}/{today}.json",
                "weight",
            )
            data["weight"] = weight.get("weight", NA)
            data["bmi"] = weight.get("bmi", NA)
            data["body_fat"] = weight.get("fat", NA)

            food = (self._get(f"/1/user/-/foods/log/date/{today}.json") or {}).get("summary", {})
            data["calories_in"] = food.get("calories", NA)
            water = (self._get(f"/1/user/-/foods/log/water/date/{today}.json") or {}).get("summary", {})
            data["water"] = water.get("water", NA)  # millilitres
        except RateLimited:
            logger.warning("Fitbit rate limit reached")
            return {key: RATE_LIMITED for key in data}

        self._cache("fitbit_all_data", data)
        return data
