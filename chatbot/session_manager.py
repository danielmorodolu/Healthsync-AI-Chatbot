import json
import logging
import os
import threading
import time
import uuid

logger = logging.getLogger(__name__)

DEFAULT_AGE = 30
DEFAULT_SEX = "male"

# Kept when an interview is reset, so a new diagnosis doesn't wipe the
# user's profile or the readings they entered.
PROFILE_KEYS = ("age", "sex", "manual_health_data")


def new_session(previous=None):
    session = {
        "interview_id": str(uuid.uuid4()),
        "evidence": [],
        "last_question": None,
        "question_count": 0,
        "last_activity": time.time(),
        "age": DEFAULT_AGE,
        "sex": DEFAULT_SEX,
    }
    for key in PROFILE_KEYS:
        if previous and key in previous:
            session[key] = previous[key]
    return session


class SessionManager:
    """Per-user interview state, keyed by the signed-in user's ID.

    State is kept in memory and written to a JSON file so it survives a
    restart of the process. The file holds health information, so it is
    git-ignored and should never be committed.
    """

    def __init__(self, storage_file="sessions.json"):
        self.storage_file = storage_file
        self.sessions = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        if not os.path.exists(self.storage_file):
            return
        try:
            with open(self.storage_file, "r") as f:
                loaded = json.load(f)
            self.sessions = {uid: {**new_session(), **data} for uid, data in loaded.items()}
            logger.info("Loaded %d interview sessions", len(self.sessions))
        except (OSError, ValueError) as e:
            logger.error("Could not load sessions file: %s", type(e).__name__)
            self.sessions = {}

    def save(self):
        with self._lock:
            tmp_file = f"{self.storage_file}.tmp"
            try:
                with open(tmp_file, "w") as f:
                    json.dump(self.sessions, f)
                os.replace(tmp_file, self.storage_file)
            except OSError as e:
                logger.error("Could not save sessions file: %s", type(e).__name__)

    def get_session(self, user_id):
        if user_id not in self.sessions:
            self.sessions[user_id] = new_session()
        return self.sessions[user_id]

    def reset_session(self, user_id):
        """Starts a new interview, keeping the user's age, sex and readings."""
        self.sessions[user_id] = new_session(self.sessions.get(user_id))
        self.save()
        return self.sessions[user_id]
