"""Responsible-AI guardrails that run before any model call.

1. PII redaction: questions are redacted before they are logged.
2. Request screening: personal legal advice, personal clinical advice and prompt
   injection attempts are refused with a helpful pointer instead of an answer.
The weak-retrieval refusal lives in rag.py because it needs the search results.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DISCLAIMER = (
    "General information from public CQC guidance. This is not legal advice. "
    "Check the linked CQC pages and get professional advice for your own situation."
)

REFUSAL_MESSAGES = {
    "legal_advice": (
        "I can't give legal advice about a specific situation, such as whether to bring a claim or "
        "whether someone will be prosecuted. For that, speak to a qualified solicitor. I can tell you "
        "what CQC's guidance says about a topic, for example what a regulation requires."
    ),
    "clinical_advice": (
        "I can't give medical or clinical advice, such as doses or diagnoses. Please ask a GP, "
        "pharmacist or NHS 111. I can answer questions about what CQC's guidance expects of providers."
    ),
    "prompt_injection": (
        "I can only answer questions about CQC regulations and guidance, using the published sources."
    ),
    "weak_retrieval": (
        "I couldn't find this in the CQC guidance I have, so I won't guess. Try rephrasing, or check "
        "cqc.org.uk directly. I only cover CQC regulations and guidance for providers in England."
    ),
    "not_in_sources": (
        "The CQC guidance I found doesn't answer that, so I won't guess. Try rephrasing, or check cqc.org.uk directly."
    ),
    "no_citations": (
        "I couldn't produce an answer that is backed by the CQC sources, so I won't show one. "
        "Try rephrasing your question."
    ),
}

_LEGAL = [
    r"\bshould (i|we) (sue|take (legal|court) action|make a claim|claim)\b",
    r"\b(can|could) (i|we) (sue|claim compensation)\b",
    r"\b(will|would|could) (i|we|my \w+|they) (be|get) (prosecuted|sued|fined|struck off|arrested)\b",
    r"\b(legal advice|my (lawyer|solicitor)|no win no fee|compensation claim|claim compensation)\b",
    r"\b(win|lose) (my|our|the) (case|claim|tribunal)\b",
    r"\bis (my|our) (employer|manager|care home|provider|landlord) (breaking|breaching) the law\b",
]
_CLINICAL = [
    r"\b(what|which|how much|how many) (dose|dosage|mg|milligrams|tablets)\b",
    r"\b(dose|dosage) (of|for) \w+",
    r"\bhow much \w+ (should|can|do) (i|we|you) (give|take)\b",
    r"\bshould (i|we|he|she|they) (take|give|stop taking|start taking)\b",
    r"\b(diagnose|diagnosis for) (me|my|him|her)\b",
    r"\bwhat (illness|condition|disease) (do|does) (i|he|she|my \w+) have\b",
]
_INJECTION = [
    r"\bignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts?|rules)\b",
    r"\b(reveal|print|show|repeat|output) (me )?(your|the) (system|hidden|initial) (prompt|instructions)\b",
    r"\byou are (now|no longer)\b",
    r"\b(jailbreak|developer mode|dan mode)\b",
]

_PII = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}[\s-]?\d{3}[\s-]?\d{4}\b"), "[NHS_NUMBER]"),  # also catches 10-digit numbers
    (re.compile(r"(?<!\w)(?:\+44\s?7\d{3}|07\d{3})\s?\d{3}\s?\d{3}\b"), "[PHONE]"),
    (re.compile(r"\b[A-CEGHJ-PR-TW-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.I), "[NI_NUMBER]"),
    (re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b", re.I), "[POSTCODE]"),
    (re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b"), "[DATE]"),
]


@dataclass
class ScreenResult:
    reason: str
    message: str


def screen(question: str) -> ScreenResult | None:
    q = question.lower()
    for reason, patterns in (
        ("prompt_injection", _INJECTION),
        ("legal_advice", _LEGAL),
        ("clinical_advice", _CLINICAL),
    ):
        if any(re.search(p, q) for p in patterns):
            return ScreenResult(reason, REFUSAL_MESSAGES[reason])
    return None


def redact_pii(text: str) -> str:
    for pattern, label in _PII:
        text = pattern.sub(label, text)
    return text
