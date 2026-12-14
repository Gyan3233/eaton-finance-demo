"""Model provider abstraction.

The provider only words an explanation of facts that the calculation service
has already produced. `guard_narrative` rejects any narrative containing a
number that is not present in those facts, and the caller then falls back to
the deterministic wording. The mock provider needs no network and no key.
"""
from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    out = set()
    for m in _NUM.findall(text):
        n = m.replace(",", "")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.add(n.lstrip("0") or "0")
    return out


def guard_narrative(narrative: str, facts: list[str], question: str = "") -> list[str]:
    """Return the numbers in the narrative that do not appear in the facts or the question."""
    allowed = numbers_in(" ".join(facts) + " " + question)
    return sorted(numbers_in(narrative) - allowed)


class ModelProvider(ABC):
    name = "abstract"

    @abstractmethod
    def explain(self, question: str, facts: list[str]) -> str: ...


class MockProvider(ModelProvider):
    """Deterministic wording: the facts themselves, in order."""
    name = "mock"

    def explain(self, question, facts):
        return " ".join(facts)


class OpenAICompatibleProvider(ModelProvider):
    """Any endpoint exposing the chat-completions shape (approved Azure OpenAI deployment, hosted or local model).

    Configured only through environment variables: LLM_BASE_URL, LLM_MODEL, LLM_API_KEY. Not exercised by the
    automated tests because no approved endpoint exists yet.
    """
    name = "openai-compatible"

    def explain(self, question, facts):
        import httpx
        prompt = ("You are explaining finance analysis results to a finance user. Use ONLY the facts below. "
                  "Do not add, compute, round or estimate any number. Do not state that anything is an error or fraud; "
                  "flagged items are candidates for investigation. Be concise.\n\nQuestion: " + question +
                  "\n\nFacts:\n" + "\n".join(f"- {f}" for f in facts))
        r = httpx.post(os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
                       headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
                       json={"model": os.environ["LLM_MODEL"], "temperature": 0,
                             "messages": [{"role": "user", "content": prompt}]}, timeout=60)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()


def provider_from_env() -> ModelProvider:
    kind = os.environ.get("LLM_PROVIDER", "mock")
    if kind == "mock":
        return MockProvider()
    if kind == "openai-compatible":
        return OpenAICompatibleProvider()
    raise ValueError(f"Unknown LLM_PROVIDER '{kind}'")
