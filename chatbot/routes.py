import logging
import time

from flask import jsonify, render_template, request, session
from rapidfuzz import fuzz, process

from chatbot.config import ChatConfig
from chatbot.nlp import CHOICES
from fitbit.fitbit import empty_basic_data
from utils.helpers import current_user_id, login_required

logger = logging.getLogger(__name__)

EVIDENCE = ChatConfig.EVIDENCE_IDS


def add_evidence(user_session, symptom_id, choice_id="present", source=None):
    """Adds evidence unless that symptom is already recorded (Infermedica rejects duplicates)."""
    if any(e["id"] == symptom_id for e in user_session["evidence"]):
        return
    item = {"id": symptom_id, "choice_id": choice_id}
    if source:
        item["source"] = source
    user_session["evidence"].append(item)


def readings_to_evidence(manual_health_data):
    """Turns the user's own temperature and blood pressure readings into Infermedica evidence."""
    evidence = []
    temperature = manual_health_data.get("temperature")
    if temperature is not None and temperature >= 38.0:
        evidence.append(EVIDENCE["fever"])
        evidence.append(EVIDENCE["fever_over_40"] if temperature > 40.0 else EVIDENCE["fever_38_to_40"])

    bp = manual_health_data.get("blood_pressure")
    if bp:
        systolic, diastolic = bp["systolic"], bp["diastolic"]
        if systolic >= 180:
            evidence.append(EVIDENCE["bp_over_180"])
        elif systolic >= 140:
            evidence.append(EVIDENCE["bp_140_to_179"])
        elif diastolic >= 90:
            evidence.append(EVIDENCE["bp_elevated"])
        else:
            evidence.append(EVIDENCE["bp_normal"])
    return evidence


def parse_age_and_sex(data, user_session):
    """Validates age and sex from the request, falling back to the saved profile."""
    try:
        age = int(data.get("age", user_session.get("age")))
    except (TypeError, ValueError):
        raise ValueError("Please enter your age as a number.")
    sex = str(data.get("sex", user_session.get("sex"))).lower()
    if age < ChatConfig.MIN_AGE:
        raise ValueError("HealthSync is for adults aged 18 and over. For a child, please contact your GP or NHS 111.")
    if age > ChatConfig.MAX_AGE:
        raise ValueError("Please check your age.")
    if sex not in ChatConfig.SEXES:
        raise ValueError("Please choose male or female in your profile. The symptom checker needs this.")
    return age, sex


def build_follow_up(question):
    """Turns an Infermedica question into what the chat page needs to render it."""
    question_type = question["type"]
    items = question["items"]
    if question_type == "single":
        # One observation answered with present / absent / unknown.
        options = [c.get("label", c["id"]) for c in items[0].get("choices", [])] or ["Yes", "No", "Don't know"]
        ui_hint = "dropdown"
    elif question_type == "group_single":
        options = [item["name"] for item in items]
        ui_hint = "dropdown"
    elif question_type == "group_multiple":
        options = [item["name"] for item in items]
        ui_hint = "checkboxes"
    else:
        options = []
        ui_hint = "text"
    return {
        "text": question["text"],
        "type": question_type,
        "options": options,
        "ui_hint": ui_hint,
        "is_binary": question_type == "single",
    }


def _match_item(answer, items):
    names = {item["name"].lower(): item for item in items}
    if answer.lower() in names:
        return names[answer.lower()]
    match = process.extractOne(answer.lower(), names.keys(), scorer=fuzz.ratio, score_cutoff=80)
    return names[match[0]] if match else None


def answer_to_evidence(answer, question):
    """Converts the user's answer to the last question into evidence. Returns [] if unclear."""
    items = question["items"]
    question_type = question["type"]
    answers = answer if isinstance(answer, list) else [answer]
    answers = [str(a).strip() for a in answers if str(a).strip()]

    if question_type == "single":
        if not answers:
            return []
        choice_by_label = {c.get("label", "").lower(): c["id"] for c in items[0].get("choices", [])}
        choice = choice_by_label.get(answers[0].lower()) or CHOICES.get(answers[0].lower())
        return [{"id": items[0]["id"], "choice_id": choice}] if choice else []

    if question_type == "group_single":
        item = _match_item(answers[0], items) if answers else None
        return [{"id": item["id"], "choice_id": "present"}] if item else []

    if question_type == "group_multiple":
        selected = {item["id"] for a in answers if (item := _match_item(a, items))}
        # Ticked items are present; everything left unticked is absent.
        return [{"id": item["id"], "choice_id": "present" if item["id"] in selected else "absent"} for item in items]

    return []


class ChatRoutes:
    def __init__(self, app, session_manager, infermedica_client, nlp_processor, fitbit_client):
        self.session_manager = session_manager
        self.infermedica = infermedica_client
        self.nlp = nlp_processor
        self.fitbit = fitbit_client

        app.add_url_rule("/chat", "chat_get", login_required(self.chat_get), methods=["GET"])
        app.add_url_rule("/chat", "chat_post", login_required(self.chat_post), methods=["POST"])
        app.add_url_rule("/reset", "reset", login_required(self.reset), methods=["POST"])
        app.add_url_rule("/symptoms", "get_symptoms", login_required(self.get_symptoms), methods=["GET"])

    def _smartwatch_data(self):
        if "fitbit_user" in session and session.get("access_token"):
            return self.fitbit.get_basic_fitbit_data()
        return empty_basic_data()

    def chat_get(self):
        user_session = self.session_manager.get_session(current_user_id())
        return render_template(
            "chat.html",
            fitbit_user="fitbit_user" in session,
            smartwatch_data=self._smartwatch_data() if "fitbit_user" in session else None,
            age=user_session.get("age"),
            sex=user_session.get("sex"),
            has_health_data=bool(user_session.get("manual_health_data")),
            disclaimer=ChatConfig.DISCLAIMER,
            final_message=ChatConfig.FINAL_MESSAGE,
        )

    def _reply(self, message, user_input="", status=200, **extra):
        body = {"message": message, "follow_up": "", "user_input": user_input, "error_message": None}
        body.update(extra)
        return jsonify(body), status

    def chat_post(self):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return self._reply("Invalid request.", status=400)

        user_id = current_user_id()
        user_session = self.session_manager.get_session(user_id)
        user_input = str(data.get("input") or "").strip()
        answer = data.get("answer")
        # An empty list is a real answer to a tick-box question: "none of these".
        has_answer = isinstance(answer, list) or bool(str(answer or "").strip())
        free_text = str(data.get("free_text") or "").strip()
        shown_input = user_input or free_text or (", ".join(answer) if isinstance(answer, list) else str(answer or ""))

        try:
            age, sex = parse_age_and_sex(data, user_session)
        except ValueError as e:
            return self._reply(str(e), shown_input, error_message=str(e))

        if not user_input and not has_answer and not free_text:
            return self._reply("Please describe your symptoms or answer the question.", shown_input)

        user_session.update({"age": age, "sex": sex, "last_activity": time.time()})

        try:
            # 1. A new message: either a general question or a fresh set of symptoms.
            if user_input:
                if self.nlp.classify_intent(user_input) == "general":
                    return self._reply(self.nlp.answer_general_question(user_input), user_input)

                # New symptoms after answering questions start a new interview;
                # extra symptoms typed before any answers are added to the current one.
                if user_session["question_count"] > 0:
                    user_session = self.session_manager.reset_session(user_id)
                    user_session.update({"age": age, "sex": sex})

                symptoms = self.nlp.parse_symptoms(user_input, age, sex, user_session["interview_id"])
                if not symptoms:
                    message = "I couldn't identify any symptoms in that. Could you describe them another way?"
                    return self._reply(message, user_input, error_message=message)
                for symptom in symptoms:
                    add_evidence(user_session, symptom["id"], symptom["choice_id"], source="initial")
                user_session["question_count"] = 0

            # 2. An answer to the previous follow-up question.
            else:
                question = user_session.get("last_question")
                if not question:
                    return self._reply("Please tell me your symptoms first.", shown_input)
                if free_text:
                    new_evidence = self.nlp.parse_free_text_answer(free_text, question["items"])
                else:
                    new_evidence = answer_to_evidence(answer, question)
                if not new_evidence:
                    return self._reply("Sorry, I didn't understand that answer. Please pick one of the options.", shown_input)
                for item in new_evidence:
                    add_evidence(user_session, item["id"], item["choice_id"])
                user_session["question_count"] += 1

            # 3. The user's own readings count as evidence too.
            for symptom_id in readings_to_evidence(user_session.get("manual_health_data", {})):
                add_evidence(user_session, symptom_id, source="initial")
            self.session_manager.save()

            # 4. Ask Infermedica for the next question or a result.
            diagnosis = self.infermedica.get_diagnosis(user_session["evidence"], age, sex, user_session["interview_id"])
            if "error" in diagnosis:
                return self._reply(diagnosis["error"] + " Please try again in a moment.", shown_input,
                                   error_message=diagnosis["error"])

            conditions = diagnosis.get("conditions", [])
            top_probability = max((c["probability"] for c in conditions), default=0)
            count = user_session["question_count"]
            question = diagnosis.get("question")
            should_stop = (
                diagnosis.get("should_stop", False)
                or count >= ChatConfig.MAX_QUESTIONS
                or (count >= ChatConfig.MIN_QUESTIONS and top_probability >= ChatConfig.PROBABILITY_THRESHOLD)
                or not (question and question.get("items"))
            )

            # 5. Either ask the next question, or finish with a triage level.
            triage_level = None
            if should_stop:
                triage_level = self.infermedica.get_triage(user_session["evidence"], age, sex, user_session["interview_id"])
                follow_up = ChatConfig.FINAL_MESSAGE
                self.session_manager.reset_session(user_id)
            else:
                user_session["last_question"] = {"type": question["type"], "items": question["items"]}
                follow_up = build_follow_up(question)
                self.session_manager.save()

            if should_stop:
                message = self.infermedica.format_response(conditions, triage_level, is_final=True)
            elif user_input:
                message = "Thanks. I'll ask a few questions to narrow this down."
            else:
                message = ""
            return self._reply(
                message,
                shown_input,
                follow_up=follow_up,
                triage_level=triage_level,
                is_emergency=triage_level in ChatConfig.EMERGENCY_LEVELS,
                smartwatch_data=self._smartwatch_data(),
            )
        except Exception:
            logger.exception("Unexpected error in chat_post")
            message = "Something went wrong on our side. Please try again."
            return self._reply(message, shown_input, status=500, error_message=message)

    def reset(self):
        self.session_manager.reset_session(current_user_id())
        return jsonify({"message": "Starting fresh. Tell me about your symptoms."})

    def get_symptoms(self):
        return jsonify({"symptoms": sorted(self.nlp.symptom_map.keys())})
