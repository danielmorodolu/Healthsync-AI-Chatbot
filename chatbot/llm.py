import json
import logging
import re

from decouple import config
from openai import OpenAI

from chatbot.config import ChatConfig

logger = logging.getLogger(__name__)


class LLMClient:
    """Thin wrapper around the OpenAI API.

    OpenAI is optional: without OPENAI_API_KEY every call returns None and the
    app carries on with Infermedica alone.
    """

    def __init__(self, api_key=None, model=None):
        api_key = api_key if api_key is not None else config("OPENAI_API_KEY", default="")
        self.model = model or ChatConfig.OPENAI_MODEL
        self.client = OpenAI(api_key=api_key) if api_key else None

    @property
    def enabled(self):
        return self.client is not None

    def ask(self, system, user, max_tokens=400):
        """Returns the model's reply as text, or None if it is unavailable."""
        if not self.enabled:
            return None
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_completion_tokens=max_tokens,
            )
            content = response.choices[0].message.content
            return content.strip() if content else None
        except Exception as e:
            logger.error("OpenAI request failed: %s", type(e).__name__)
            return None

    def ask_json(self, system, user, max_tokens=400):
        """Like ask(), but parses the first JSON object in the reply."""
        text = self.ask(system, user, max_tokens)
        if not text:
            return None
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            logger.warning("OpenAI reply was not valid JSON")
            return None
