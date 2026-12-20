import logging
import re

from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)

# Fuzzy matches below this score are ignored, so "itching" can't drift to an
# unrelated symptom that merely shares a word.
FUZZY_CUTOFF = 90

CHOICES = {"yes": "present", "no": "absent", "don't know": "unknown", "dont know": "unknown"}


def clean_text(text):
    """Splits run-together words ("HeadAche" -> "head ache"), lowercases and trims."""
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "").lower().strip()


class NLPProcessor:
    """Turns what the user typed into Infermedica evidence.

    Order of attempts for a new symptom description:
      1. Infermedica /parse on the user's own words.
      2. If that finds nothing, ask the LLM for likely symptom terms, then map
         each term to an Infermedica ID: exact name in the cached symptom list,
         then Infermedica /search, then a strict fuzzy match on the cached list.
    """

    def __init__(self, infermedica_client, llm_client, symptom_map=None):
        self.infermedica = infermedica_client
        self.llm = llm_client
        self.symptom_map = symptom_map or {}

    def load_symptom_map(self, symptom_map):
        self.symptom_map = symptom_map or {}

    def classify_intent(self, user_input):
        """Returns "medical" or "general". Defaults to "medical" when unsure."""
        reply = self.llm.ask(
            "Classify the user's message. Reply with exactly one word: medical (a symptom, "
            "health complaint or health question) or general (anything else).",
            clean_text(user_input),
            max_tokens=50,
        )
        return "general" if reply and "general" in reply.lower() and "medical" not in reply.lower() else "medical"

    def answer_general_question(self, user_input):
        reply = self.llm.ask(
            "You are HealthSync, a health information assistant. Answer briefly in plain English. "
            "If the question is not about health or wellbeing, say politely that you can only help "
            "with health questions and suggest the user describes any symptoms they have. "
            "Never diagnose; for anything urgent tell the user to call 999 or NHS 111.",
            user_input,
            max_tokens=300,
        )
        return reply or "I can help with health questions. Tell me about any symptoms you have and I'll ask a few questions."

    def interpret_vague_symptoms(self, user_input):
        """Asks the LLM for likely symptom terms. Returns a list of strings."""
        data = self.llm.ask_json(
            "You turn vague health complaints into standard medical symptom names. "
            'Reply only with JSON like {"symptoms": ["fever", "fatigue"]}. '
            'If nothing specific can be inferred, reply {"symptoms": []}.',
            clean_text(user_input),
            max_tokens=200,
        )
        symptoms = (data or {}).get("symptoms", [])
        return [s for s in symptoms if isinstance(s, str) and s.strip()]

    def map_symptom(self, symptom_text, age, sex, interview_id=None):
        """Maps one symptom term to an Infermedica symptom ID, or None."""
        term = clean_text(symptom_text)
        if term in self.symptom_map:
            return self.symptom_map[term]
        symptom_id = self.infermedica.search(term, age, sex, interview_id)
        if symptom_id:
            return symptom_id
        if self.symptom_map:
            match = process.extractOne(term, self.symptom_map.keys(), scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF)
            if match:
                return self.symptom_map[match[0]]
        logger.info("Could not map symptom term to an Infermedica ID")
        return None

    def parse_symptoms(self, user_input, age, sex, interview_id=None):
        """Returns initial evidence for a symptom description (may be empty)."""
        evidence = self.infermedica.parse(clean_text(user_input), age, sex, interview_id)
        if evidence:
            return evidence

        found = []
        for term in self.interpret_vague_symptoms(user_input):
            symptom_id = self.map_symptom(term, age, sex, interview_id)
            if symptom_id and symptom_id not in {e["id"] for e in found}:
                found.append({"id": symptom_id, "choice_id": "present", "source": "initial"})
        return found

    def parse_free_text_answer(self, user_input, question_items):
        """Maps a typed answer to one of the current question's items."""
        text = clean_text(user_input)
        names = {item["name"].lower(): item for item in question_items}

        negation = re.search(r"\b(?:don't have|do not have|no|not|haven't|didn't)\b\s*(.+)", text)
        if negation:
            negated = negation.group(1).strip()
            for name, item in names.items():
                if negated and negated in name:
                    return [{"id": item["id"], "choice_id": "absent"}]

        data = self.llm.ask_json(
            "Match the user's answer to one of the listed options. Reply only with JSON like "
            '{"item": "<option exactly as listed>", "choice": "yes" | "no" | "don\'t know"}, '
            'or {"item": null} if it is unclear.',
            f"Options: {list(names)}\nAnswer: {text}",
            max_tokens=100,
        )
        if not data or not data.get("item"):
            return []
        item = names.get(str(data["item"]).lower())
        choice = CHOICES.get(str(data.get("choice", "")).lower())
        if not item or not choice:
            return []
        return [{"id": item["id"], "choice_id": choice}]
