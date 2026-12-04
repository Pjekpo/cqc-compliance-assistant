"""Model providers.

OpenAIProvider: real embeddings and chat (text-embedding-3-small, gpt-4o-mini by default).
FakeProvider:   deterministic, offline stand-in used by unit tests and by CI when no
                OpenAI key is configured. Hashed bag-of-words embeddings and an
                extractive "answer" built from the best-matching source sentences.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Protocol

EMBEDDING_DIM = 1536

# Weak-retrieval refusal threshold on cosine similarity, per provider.
# Tune with: python -m eval.calibrate
DEFAULT_MIN_SIMILARITY = {"openai": 0.25, "fake": 0.15}

STOPWORDS = set(
    """a an the and or of to in on for with by at from as is are was were be been being do does did
    what which who whom whose when where why how that this these those it its i you we they he she
    my our your their me us them can could should would will shall may might must not no yes if
    about into than then there here so such any all each every some more most other own same
    has have had having also just very too only over under again further once out up down off
    cqc tell please""".split()
)


def tokenize(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS and len(w) > 1]


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    tokens: int


@dataclass
class ChatResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    model: str


class Provider(Protocol):
    name: str
    chat_model: str
    embedding_model: str

    def embed(self, texts: list[str]) -> EmbeddingResult: ...

    def chat(self, system: str, user: str, max_tokens: int) -> ChatResult: ...


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str | None, chat_model: str, embedding_model: str, temperature: float | None):
        from openai import OpenAI  # imported lazily so the fake provider needs no key

        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set. Set it, or use LLM_PROVIDER=fake for offline runs.")
        self.client = OpenAI(api_key=api_key, max_retries=3, timeout=60)
        self.chat_model = chat_model
        self.embedding_model = embedding_model
        self.temperature = temperature

    def embed(self, texts: list[str]) -> EmbeddingResult:
        vectors: list[list[float]] = []
        tokens = 0
        for i in range(0, len(texts), 96):
            resp = self.client.embeddings.create(model=self.embedding_model, input=texts[i : i + 96])
            vectors += [d.embedding for d in resp.data]
            tokens += resp.usage.total_tokens
        return EmbeddingResult(vectors, tokens)

    def chat(self, system: str, user: str, max_tokens: int) -> ChatResult:
        kwargs = dict(
            model=self.chat_model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_completion_tokens=max_tokens,
        )
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except Exception as e:  # some newer models reject a custom temperature
            if "temperature" not in str(e).lower() or "temperature" not in kwargs:
                raise
            kwargs.pop("temperature")
            resp = self.client.chat.completions.create(**kwargs)
        usage = resp.usage
        return ChatResult(
            text=(resp.choices[0].message.content or "").strip(),
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            model=resp.model,
        )


class FakeProvider:
    """Offline provider. Good enough to exercise the whole pipeline, not to judge answer quality."""

    name = "fake"
    chat_model = "fake-extractive"
    embedding_model = "fake-hash-1536"

    @staticmethod
    def _vector(text: str) -> list[float]:
        words = tokenize(text)
        feats = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
        vec = [0.0] * EMBEDDING_DIM
        counts: dict[str, int] = {}
        for f in feats:
            counts[f] = counts.get(f, 0) + 1
        for f, n in counts.items():
            h = int(hashlib.md5(f.encode()).hexdigest(), 16)
            vec[h % EMBEDDING_DIM] += (1 if (h >> 20) & 1 else -1) * (1 + math.log(n))
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, texts: list[str]) -> EmbeddingResult:
        return EmbeddingResult([self._vector(t) for t in texts], sum(len(t) // 4 for t in texts))

    def chat(self, system: str, user: str, max_tokens: int) -> ChatResult:
        question = user.split("QUESTION:", 1)[-1].strip()
        q_words = set(tokenize(question))
        sources = re.findall(
            r"^\[(\d+)\] [^\n]*\n(?:URL: [^\n]*\n)?(.*?)(?=^\[\d+\] |^QUESTION:|\Z)", user, re.S | re.M
        )
        scored = []
        for num, body in sources:
            for sent in re.split(r"(?<=[.!?])\s+|\n+", body):
                sent = sent.strip(" -*#")
                words = set(tokenize(sent))
                if len(words) < 4:
                    continue
                overlap = len(q_words & words) / (len(q_words) or 1)
                scored.append((overlap, int(num), sent))
        scored.sort(key=lambda x: -x[0])
        if not scored or scored[0][0] < 0.25:
            text = "NOT_IN_SOURCES"
        else:
            picked, seen = [], set()
            for overlap, num, sent in scored:
                if sent in seen or overlap < scored[0][0] * 0.5:
                    continue
                seen.add(sent)
                picked.append(f"{sent.rstrip('.')}. [{num}]")
                if len(picked) == 3:
                    break
            text = " ".join(picked)
        return ChatResult(text, len(system + user) // 4, len(text) // 4, self.chat_model)


def get_provider(settings) -> Provider:
    if settings.llm_provider == "fake":
        return FakeProvider()
    if settings.llm_provider == "openai":
        return OpenAIProvider(
            settings.openai_api_key, settings.chat_model, settings.embedding_model, settings.chat_temperature
        )
    raise ValueError(f"Unknown LLM_PROVIDER: {settings.llm_provider}")


def min_similarity_for(settings) -> float:
    if settings.min_similarity is not None:
        return settings.min_similarity
    return DEFAULT_MIN_SIMILARITY.get(settings.llm_provider, 0.3)
