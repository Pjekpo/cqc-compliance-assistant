"""The eval set must stay grounded in the corpus: every expected source exists, and every key fact
appears on at least one of the expected source pages. Fails if a corpus refresh removes a fact."""

from pathlib import Path

import pytest
import yaml

from ingest.chunk import parse_doc

ROOT = Path(__file__).parents[2]
CFG = yaml.safe_load((ROOT / "backend" / "eval" / "questions.yaml").read_text())
DOCS = [parse_doc(p.read_text()) for p in sorted((ROOT / "data" / "corpus").glob("*.md"))]
ANSWERABLE = [q for q in CFG["questions"] if q["expect"] == "answer"]


def test_eval_set_size_and_ids():
    ids = [q["id"] for q in CFG["questions"]]
    assert 30 <= len(ids) <= 50
    assert len(ids) == len(set(ids))
    assert any(q["expect"] == "refuse" for q in CFG["questions"])


@pytest.mark.parametrize("item", ANSWERABLE, ids=lambda q: q["id"])
def test_key_facts_appear_in_expected_sources(item):
    pages = [d for d in DOCS if any(s in d.url for s in item["sources"])]
    assert pages, f"no corpus page matches {item['sources']}"
    text = " ".join((d.title + " " + d.body).lower().replace("’", "'") for d in pages)
    for alternatives in item["key_facts"]:
        assert any(str(a).lower().replace("’", "'") in text for a in alternatives), alternatives
