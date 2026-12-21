from decouple import config


class ChatConfig:
    # Cached copy of Infermedica's symptom list: [[name, id], ...]
    CACHE_FILE = "symptoms_cache.json"

    # Interview stopping rules
    PROBABILITY_THRESHOLD = 0.5
    MIN_QUESTIONS = 6
    MAX_QUESTIONS = 10
    PROBABILITY_DIFF_THRESHOLD = 0.1

    # Infermedica limits
    MIN_AGE = 18
    MAX_AGE = 130
    SEXES = ("male", "female")

    # OpenAI (optional). gpt-3.5-turbo was shut down by OpenAI on 23 Oct 2026,
    # so the model is a setting rather than hard-coded.
    OPENAI_MODEL = config("OPENAI_MODEL", default="gpt-5.6-terra")

    FINAL_MESSAGE = "Assessment complete. Press Start New Diagnosis to check something else."
    DISCLAIMER = "This is not a medical diagnosis. If you are worried, contact NHS 111 or your GP."

    # Infermedica returns one of these five levels from /triage.
    TRIAGE_MESSAGES = {
        "emergency_ambulance": "Call 999 now (or your local emergency number). Your symptoms may need an ambulance.",
        "emergency": "Go to A&E now. If you can't get there safely, call 999.",
        "consultation_24": "See a doctor within 24 hours. If your symptoms suddenly get worse, go to A&E.",
        "consultation": "Book an appointment with a doctor.",
        "self_care": "You can probably manage this at home. See a doctor if your symptoms get worse or don't improve.",
    }
    EMERGENCY_LEVELS = ("emergency_ambulance", "emergency")
    UNKNOWN_TRIAGE_MESSAGE = "I couldn't work out a triage level. If you are worried, contact NHS 111 or your GP."

    # Symptom IDs from Infermedica's own symptom list (see symptoms_cache.json).
    EVIDENCE_IDS = {
        "fever": "s_98",
        "fever_38_to_40": "s_100",
        "fever_over_40": "s_2000",
        "bp_normal": "s_2272",
        "bp_elevated": "s_543",
        "bp_140_to_179": "s_2408",
        "bp_over_180": "s_1933",
    }
