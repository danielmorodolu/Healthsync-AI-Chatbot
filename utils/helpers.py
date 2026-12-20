import json
import logging
import os
from functools import wraps

from flask import jsonify, redirect, request, session, url_for

from chatbot.config import ChatConfig

logger = logging.getLogger(__name__)


def load_cached_symptoms(cache_file=ChatConfig.CACHE_FILE):
    """Loads the cached Infermedica symptom list as {name: id}.

    The file is a snapshot of Infermedica's /symptoms list stored as
    [[name, id], ...]. Returns an empty dict if it is missing or unreadable.
    """
    if not os.path.exists(cache_file):
        logger.warning("Symptom cache %s not found; continuing without it", cache_file)
        return {}
    try:
        with open(cache_file, "r") as f:
            pairs = json.load(f)
        symptoms = {str(name).lower(): symptom_id for name, symptom_id in pairs}
        logger.info("Loaded %d symptoms from %s", len(symptoms), cache_file)
        return symptoms
    except (OSError, ValueError, TypeError) as e:
        logger.error("Could not read symptom cache: %s", type(e).__name__)
        return {}


def is_logged_in():
    return "user_id" in session and ("auth0_user" in session or "fitbit_user" in session)


def current_user_id():
    """The signed-in user's ID. Always taken from the server-side session,
    never from the request, so one user can't read or change another's data."""
    return session.get("user_id")


def login_required(view):
    """Redirects page requests, and rejects API (JSON) requests, from signed-out users."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_logged_in():
            if request.method != "GET" or request.is_json:
                return jsonify({"message": "Please sign in first."}), 401
            return redirect(url_for("index"))
        return view(*args, **kwargs)

    return wrapped
