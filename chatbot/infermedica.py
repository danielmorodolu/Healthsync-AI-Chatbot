import logging

import requests
from decouple import config

from chatbot.config import ChatConfig

logger = logging.getLogger(__name__)

TIMEOUT = 15  # seconds


class InfermedicaClient:
    """Client for the Infermedica Engine API v3."""

    def __init__(self):
        self.api_url = config("INFERMEDICA_API_URL", default="https://api.infermedica.com/v3")
        self.app_id = config("INFERMEDICA_APP_ID")
        self.app_key = config("INFERMEDICA_APP_KEY")

    def _headers(self, interview_id=None):
        headers = {
            "App-Id": self.app_id,
            "App-Key": self.app_key,
            "Content-Type": "application/json",
        }
        if interview_id:
            headers["Interview-Id"] = interview_id
        return headers

    def _post(self, endpoint, payload, interview_id=None):
        try:
            response = requests.post(
                f"{self.api_url}/{endpoint}",
                json=payload,
                headers=self._headers(interview_id),
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error("Infermedica /%s request failed: %s", endpoint, type(e).__name__)
            return None
        if response.status_code != 200:
            logger.warning("Infermedica /%s returned %s", endpoint, response.status_code)
            return None
        return response.json()

    def parse(self, text, age, sex, interview_id=None):
        """Turns free text into evidence via /parse. Returns a list (may be empty)."""
        data = self._post("parse", {"text": text, "age": {"value": age}, "sex": sex}, interview_id)
        if not data:
            return []
        return [
            {"id": m["id"], "choice_id": m["choice_id"], "source": "initial"}
            for m in data.get("mentions", [])
        ]

    def search(self, phrase, age, sex, interview_id=None):
        """Finds the best-matching symptom ID for a phrase via /search, or None."""
        try:
            response = requests.get(
                f"{self.api_url}/search",
                params={"phrase": phrase, "age.value": age, "sex": sex, "max_results": 1, "types": "symptom"},
                headers=self._headers(interview_id),
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            logger.error("Infermedica /search request failed: %s", type(e).__name__)
            return None
        if response.status_code != 200:
            logger.warning("Infermedica /search returned %s", response.status_code)
            return None
        results = response.json()
        return results[0]["id"] if results else None

    def get_diagnosis(self, evidence, age, sex, interview_id):
        """Calls /diagnosis. Returns the response, or {"error": ...}."""
        data = self._post("diagnosis", {"sex": sex, "age": {"value": age}, "evidence": evidence}, interview_id)
        return data if data is not None else {"error": "The symptom checker is unavailable right now."}

    def get_triage(self, evidence, age, sex, interview_id):
        """Calls /triage. Returns the triage level, or "unknown"."""
        if not evidence:
            return "unknown"
        data = self._post("triage", {"sex": sex, "age": {"value": age}, "evidence": evidence}, interview_id)
        if not data:
            return "unknown"
        return data.get("triage_level", "unknown")

    @staticmethod
    def triage_message(triage_level):
        return ChatConfig.TRIAGE_MESSAGES.get(triage_level, ChatConfig.UNKNOWN_TRIAGE_MESSAGE)

    @staticmethod
    def format_response(conditions, triage_level=None, is_final=False):
        """Builds the bot's reply from the conditions and (when final) the triage level."""
        if not conditions:
            text = "I couldn't narrow it down to a specific condition yet."
        else:
            conditions = sorted(conditions, key=lambda c: c["probability"], reverse=True)
            top = conditions[0]
            close = [
                c for c in conditions[1:3]
                if top["probability"] - c["probability"] <= ChatConfig.PROBABILITY_DIFF_THRESHOLD
            ]
            text = f"The most likely condition is **{top['name']}** ({top['probability'] * 100:.0f}% likely)."
            if close:
                others = ", ".join(f"{c['name']} ({c['probability'] * 100:.0f}%)" for c in close)
                text += f" Other possibilities: {others}."

        if is_final:
            text += f" **What to do next:** {InfermedicaClient.triage_message(triage_level)} {ChatConfig.DISCLAIMER}"
        return text
