from conftest import FakeResponse

from chatbot.infermedica import InfermedicaClient
from chatbot.llm import LLMClient
from chatbot.nlp import NLPProcessor
from utils.helpers import load_cached_symptoms


class FakeLLM:
    enabled = True

    def __init__(self, reply=None, json_reply=None):
        self.reply, self.json_reply = reply, json_reply

    def ask(self, *args, **kwargs):
        return self.reply

    def ask_json(self, *args, **kwargs):
        return self.json_reply


def make_nlp(llm=None):
    return NLPProcessor(InfermedicaClient(), llm or FakeLLM(), load_cached_symptoms())


def test_symptom_cache_loads_as_a_lookup_table():
    symptoms = load_cached_symptoms()
    assert len(symptoms) > 1000
    assert symptoms["fever"] == "s_98"
    assert symptoms["fatigue"] == "s_2100"


def test_missing_symptom_cache_does_not_crash(tmp_path):
    assert load_cached_symptoms(str(tmp_path / "missing.json")) == {}


def test_exact_name_uses_cache_without_calling_api(http):
    assert make_nlp().map_symptom("Fatigue", 30, "male") == "s_2100"
    assert http.calls == []


def test_unknown_term_uses_infermedica_search(http):
    http.add("GET", r"/search", FakeResponse(200, [{"id": "s_1234", "label": "Itchy skin"}]))
    assert make_nlp().map_symptom("itching", 30, "male") == "s_1234"
    call = http.calls_to(r"/search")[0]
    assert call["params"]["phrase"] == "itching"


def test_no_match_is_skipped_rather_than_guessed(http):
    http.add("GET", r"/search", FakeResponse(200, []))
    # The old hard-coded table sent "itching" to s_192 (drooping eyelid).
    assert make_nlp().map_symptom("itching", 30, "male") is None


def test_parse_result_is_used_first(http):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_21", "choice_id": "present"}]}))
    evidence = make_nlp().parse_symptoms("I have a headache", 30, "male", "interview-1")
    assert evidence == [{"id": "s_21", "choice_id": "present", "source": "initial"}]
    assert http.calls_to(r"/parse$")[0]["headers"]["Interview-Id"] == "interview-1"


def test_llm_fallback_when_parse_finds_nothing(http):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": []}))
    nlp = make_nlp(FakeLLM(json_reply={"symptoms": ["fever", "fatigue", "fever"]}))
    evidence = nlp.parse_symptoms("I feel rubbish", 30, "male")
    assert [e["id"] for e in evidence] == ["s_98", "s_2100"]


def test_without_openai_key_the_llm_is_off_and_intent_defaults_to_medical():
    llm = LLMClient(api_key="")
    assert not llm.enabled
    assert llm.ask("system", "user") is None
    assert make_nlp(llm).classify_intent("what's the weather?") == "medical"
    assert make_nlp(llm).interpret_vague_symptoms("meh") == []


def test_free_text_negation():
    items = [{"id": "s_10", "name": "nausea"}]
    assert make_nlp().parse_free_text_answer("I don't have nausea", items) == [{"id": "s_10", "choice_id": "absent"}]
