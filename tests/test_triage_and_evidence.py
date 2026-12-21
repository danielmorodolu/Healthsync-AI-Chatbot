import pytest

from chatbot.config import ChatConfig
from chatbot.infermedica import InfermedicaClient
from chatbot.routes import answer_to_evidence, readings_to_evidence
from utils.helpers import load_cached_symptoms

LEVELS = ["emergency_ambulance", "emergency", "consultation_24", "consultation", "self_care"]


@pytest.mark.parametrize("level", LEVELS)
def test_every_infermedica_triage_level_has_its_own_message(level):
    text = InfermedicaClient.format_response([{"name": "Flu", "probability": 0.7}], level, is_final=True)
    assert ChatConfig.TRIAGE_MESSAGES[level] in text
    assert ChatConfig.UNKNOWN_TRIAGE_MESSAGE not in text


def test_ambulance_level_tells_user_to_call_999():
    text = InfermedicaClient.format_response([], "emergency_ambulance", is_final=True)
    assert "Call 999" in text


def test_unknown_triage_level_does_not_pretend_to_be_assessing():
    text = InfermedicaClient.format_response([], "something_new", is_final=True)
    assert ChatConfig.UNKNOWN_TRIAGE_MESSAGE in text


def test_close_alternative_conditions_are_listed():
    conditions = [
        {"name": "Migraine", "probability": 0.40},
        {"name": "Tension headache", "probability": 0.35},
        {"name": "Sinusitis", "probability": 0.10},
    ]
    text = InfermedicaClient.format_response(conditions, "consultation", is_final=True)
    assert "Migraine" in text and "Tension headache" in text and "Sinusitis" not in text


def test_what_to_do_comes_before_the_condition_names():
    text = InfermedicaClient.format_response([{"name": "Heart attack", "probability": 0.7}], "emergency_ambulance", is_final=True)
    assert text.index("Call 999") < text.index("Heart attack")


def test_no_condition_guesses_mid_interview():
    assert InfermedicaClient.format_response([{"name": "Flu", "probability": 0.3}]) == ""


def test_evidence_ids_match_infermedica_symptom_names():
    # Guards against hand-typed IDs pointing at the wrong symptom.
    names_by_id = {v: k for k, v in load_cached_symptoms().items()}
    ids = ChatConfig.EVIDENCE_IDS
    assert names_by_id[ids["fever"]] == "fever"
    assert names_by_id[ids["fever_38_to_40"]].startswith("fever, between 38")
    assert names_by_id[ids["fever_over_40"]].startswith("fever, higher than 104")
    assert names_by_id[ids["bp_over_180"]] == "blood pressure, more than 180 mmhg"
    assert names_by_id[ids["bp_140_to_179"]] == "blood pressure, between 140 and 179 mmhg"
    assert names_by_id[ids["bp_elevated"]] == "blood pressure, elevated"
    assert names_by_id[ids["bp_normal"]] == "blood pressure, normal or prehypertension"


@pytest.mark.parametrize("readings, expected", [
    ({"temperature": 37.2}, []),
    ({"temperature": 38.6}, ["s_98", "s_100"]),
    ({"temperature": 40.5}, ["s_98", "s_2000"]),
    ({"blood_pressure": {"systolic": 120, "diastolic": 80}}, ["s_2272"]),
    ({"blood_pressure": {"systolic": 130, "diastolic": 92}}, ["s_543"]),
    ({"blood_pressure": {"systolic": 150, "diastolic": 95}}, ["s_2408"]),
    ({"blood_pressure": {"systolic": 185, "diastolic": 110}}, ["s_1933"]),
])
def test_readings_become_the_right_evidence(readings, expected):
    assert readings_to_evidence(readings) == expected


def test_high_blood_pressure_is_not_recorded_as_a_fever():
    evidence = readings_to_evidence({"blood_pressure": {"systolic": 160, "diastolic": 100}})
    assert "s_99" not in evidence and "s_98" not in evidence


SINGLE = {"type": "single", "items": [{"id": "s_21", "name": "Headache", "choices": [
    {"id": "present", "label": "Yes"}, {"id": "absent", "label": "No"}, {"id": "unknown", "label": "Don't know"}]}]}
GROUP_SINGLE = {"type": "group_single", "items": [{"id": "s_1", "name": "Less than a day"}, {"id": "s_2", "name": "1 to 3 days"}]}
GROUP_MULTIPLE = {"type": "group_multiple", "items": [{"id": "s_10", "name": "Nausea"}, {"id": "s_11", "name": "Vomiting"}]}


@pytest.mark.parametrize("answer, choice", [("Yes", "present"), ("No", "absent"), ("Don't know", "unknown")])
def test_single_question_answers(answer, choice):
    assert answer_to_evidence(answer, SINGLE) == [{"id": "s_21", "choice_id": choice}]


def test_group_single_answer_marks_chosen_item():
    assert answer_to_evidence("1 to 3 days", GROUP_SINGLE) == [{"id": "s_2", "choice_id": "present"}]


def test_group_multiple_marks_unticked_items_absent():
    assert answer_to_evidence(["Vomiting"], GROUP_MULTIPLE) == [
        {"id": "s_10", "choice_id": "absent"},
        {"id": "s_11", "choice_id": "present"},
    ]


def test_group_multiple_with_nothing_ticked_means_none():
    assert answer_to_evidence([], GROUP_MULTIPLE) == [
        {"id": "s_10", "choice_id": "absent"},
        {"id": "s_11", "choice_id": "absent"},
    ]


def test_unclear_answer_gives_no_evidence():
    assert answer_to_evidence("purple", GROUP_SINGLE) == []
