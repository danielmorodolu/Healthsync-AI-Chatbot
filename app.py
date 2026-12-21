import logging
from datetime import timedelta

from cachelib.file import FileSystemCache
from decouple import config
from flask import Flask, jsonify, render_template, request, session
from flask_session import Session

from auth.auth import AuthManager
from chatbot.config import ChatConfig
from chatbot.infermedica import InfermedicaClient
from chatbot.llm import LLMClient
from chatbot.nlp import NLPProcessor
from chatbot.routes import ChatRoutes
from chatbot.session_manager import SessionManager
from fitbit.fitbit import FitbitClient, empty_all_data
from utils.helpers import current_user_id, load_cached_symptoms, login_required

logging.basicConfig(
    level=config("LOG_LEVEL", default="INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


class ReadingError(ValueError):
    pass


def parse_readings(data):
    """Validates the temperature and blood pressure a user typed in."""
    readings = {}
    try:
        if data.get("temperature") not in (None, ""):
            readings["temperature"] = float(data["temperature"])
        systolic, diastolic = data.get("blood_pressure_systolic"), data.get("blood_pressure_diastolic")
        if systolic not in (None, "") or diastolic not in (None, ""):
            readings["blood_pressure"] = {"systolic": int(systolic), "diastolic": int(diastolic)}
    except (TypeError, ValueError):
        raise ReadingError("Please enter numbers only, and both blood pressure values.")

    if "temperature" in readings and not 30 <= readings["temperature"] <= 45:
        raise ReadingError("Temperature must be between 30°C and 45°C.")
    bp = readings.get("blood_pressure")
    if bp and not (50 <= bp["systolic"] <= 300 and 30 <= bp["diastolic"] <= 200 and bp["systolic"] > bp["diastolic"]):
        raise ReadingError("Please check your blood pressure reading.")
    return readings


def create_app(overrides=None):
    app = Flask(__name__)
    production = config("ENVIRONMENT", default="development").lower() == "production"

    app.config.update(
        SECRET_KEY=config("FLASK_SECRET_KEY"),
        # Sessions are stored on the server, so Fitbit tokens never reach the browser.
        SESSION_TYPE="cachelib",
        SESSION_CACHELIB=FileSystemCache(config("SESSION_DIR", default="flask_session"), threshold=1000),
        SESSION_PERMANENT=True,
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=production,
    )
    app.config.update(overrides or {})
    Session(app)

    session_manager = SessionManager(config("SESSIONS_FILE", default="sessions.json"))
    llm_client = LLMClient()
    infermedica_client = InfermedicaClient()
    nlp_processor = NLPProcessor(infermedica_client, llm_client, load_cached_symptoms())
    fitbit_client = FitbitClient()

    auth_manager = AuthManager(app)
    ChatRoutes(app, session_manager, infermedica_client, nlp_processor, fitbit_client)

    app.extensions["healthsync"] = {
        "session_manager": session_manager,
        "llm": llm_client,
        "infermedica": infermedica_client,
        "nlp": nlp_processor,
        "fitbit": fitbit_client,
    }

    @app.route("/")
    def index():
        return render_template("index.html", fitbit_enabled=auth_manager.fitbit_enabled)

    @app.route("/health_data", methods=["GET"])
    @login_required
    def health_data_get():
        return render_template("health_data.html")

    @app.route("/health_data", methods=["POST"])
    @login_required
    def health_data_post():
        data = request.get_json(silent=True) or {}
        try:
            readings = parse_readings(data)
        except ReadingError as e:
            return jsonify({"message": str(e)}), 400

        if not readings:
            return jsonify({"message": "Please enter at least one reading."}), 400
        user_session = session_manager.get_session(current_user_id())
        user_session.setdefault("manual_health_data", {}).update(readings)
        session_manager.save()
        return jsonify({"message": "Health data saved."})

    @app.route("/edit_profile", methods=["GET"])
    @login_required
    def edit_profile_get():
        user_session = session_manager.get_session(current_user_id())
        return render_template("edit_profile.html", age=user_session.get("age"), sex=user_session.get("sex"))

    @app.route("/edit_profile", methods=["POST"])
    @login_required
    def edit_profile_post():
        data = request.get_json(silent=True) or {}
        try:
            age = int(data.get("age"))
        except (TypeError, ValueError):
            return jsonify({"message": "Please choose your age."}), 400
        sex = str(data.get("sex", "")).lower()
        if not ChatConfig.MIN_AGE <= age <= ChatConfig.MAX_AGE:
            return jsonify({"message": "HealthSync is for adults aged 18 and over."}), 400
        if sex not in ChatConfig.SEXES:
            return jsonify({"message": "Please choose male or female."}), 400

        user_session = session_manager.get_session(current_user_id())
        user_session.update({"age": age, "sex": sex})
        session_manager.save()
        return jsonify({"message": "Profile updated."})

    @app.route("/fitbit_info")
    @login_required
    def fitbit_info():
        smartwatch_data = None
        insights = None
        if "fitbit_user" in session:
            smartwatch_data = fitbit_client.get_basic_fitbit_data()
            readings = [smartwatch_data.get("sp02"), smartwatch_data.get("heart_rate")]
            if any(isinstance(r, (int, float)) for r in readings):
                insights = llm_client.ask(
                    "You are a health information assistant. Give short, practical, non-diagnostic "
                    "wellbeing tips based on wearable readings. Suggest seeing a GP for anything worrying.",
                    f"Fitbit readings: average SpO2 {smartwatch_data['sp02']}%, "
                    f"resting heart rate {smartwatch_data['heart_rate']} bpm.",
                    max_tokens=400,
                )
        return render_template("fitbit_info.html", smartwatch_data=smartwatch_data, insights=insights)

    @app.route("/profile")
    @login_required
    def profile():
        user_info = session.get("auth0_user") or session.get("fitbit_user") or {}
        return render_template("profile.html", user_info=user_info)

    @app.route("/health_dashboard")
    @login_required
    def health_dashboard():
        user_session = session_manager.get_session(current_user_id())
        if "fitbit_user" in session:
            smartwatch_data = fitbit_client.get_all_fitbit_data()
        else:
            smartwatch_data = empty_all_data()

        steps = smartwatch_data.get("steps")
        steps_progress = round(min(steps / 10000 * 100, 100), 1) if isinstance(steps, (int, float)) else 0
        return render_template(
            "health_dashboard.html",
            smartwatch_data=smartwatch_data,
            manual_health_data=user_session.get("manual_health_data", {}),
            steps_progress=steps_progress,
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=config("FLASK_DEBUG", default=False, cast=bool))
