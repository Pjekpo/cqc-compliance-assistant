from pathlib import Path

from app.monitoring import cost_usd
from app.providers import FakeProvider
from app.rag import citation_coverage, renumber_citations
from ingest.chunk import MAX_WORDS, Doc, chunk_doc, parse_doc

SOURCES = [
    {
        "url": f"https://www.cqc.org.uk/page-{i}",
        "title": f"Page {i}",
        "heading": f"Page {i} > Section",
        "content": f"Content for page {i}. " * 5,
        "last_updated": "1 May 2025",
    }
    for i in range(1, 5)
]


def test_renumber_citations_orders_by_first_use_and_drops_invalid():
    text, cites, all_valid = renumber_citations(
        "Staff need training [3]. Records must be kept [1][3]. Bad [9].", SOURCES
    )
    assert text == "Staff need training [1]. Records must be kept [2][1]. Bad ."
    assert [c.url for c in cites] == [SOURCES[2]["url"], SOURCES[0]["url"]]
    assert all_valid is False


def test_renumber_citations_collapses_duplicates():
    text, cites, all_valid = renumber_citations("A rule applies [2][2].", SOURCES)
    assert text == "A rule applies [1]." and len(cites) == 1 and all_valid


def test_citation_coverage():
    assert citation_coverage("One fact is here [1]. Another fact is here [2].") == 1.0
    assert citation_coverage("One fact is here [1]. This sentence has no citation at all.") == 0.5
    assert citation_coverage("") == 0.0


def test_cost_usd_uses_published_prices():
    # 1M prompt + 1M completion tokens on gpt-4o-mini = $0.15 + $0.60; 1M embedding tokens = $0.02
    assert cost_usd("gpt-4o-mini", 1_000_000, 1_000_000, "text-embedding-3-small", 1_000_000) == 0.77
    assert cost_usd("gpt-4o-mini-2024-07-18", 1_000_000, 0, "text-embedding-3-small", 0) == 0.15
    assert cost_usd("unknown-model", 1000, 1000, "unknown", 1000) == 0.0


def test_fake_embeddings_are_normalised_and_deterministic():
    p = FakeProvider()
    a, b = p.embed(["duty of candour apology", "duty of candour apology"]).vectors
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6


def test_chunks_keep_headings_and_size_limits():
    doc = Doc(
        "https://x",
        "Regulation 99: Example",
        "",
        "2026-12-04",
        "## Intro\n\n" + ("Word " * 500) + "\n\n## Tiny A\n\nShort one.\n\n## Tiny B\n\nShort two.",
    )
    chunks = chunk_doc(doc)
    assert all(c.words <= MAX_WORDS for c in chunks)
    assert chunks[0].heading.startswith("Regulation 99: Example > Intro")
    grouped = chunks[-1].content
    assert "**Tiny A**" in grouped and "**Tiny B**" in grouped


def test_every_corpus_file_parses_and_chunks():
    corpus = sorted((Path(__file__).parents[2] / "data" / "corpus").glob("*.md"))
    assert len(corpus) > 50
    for path in corpus:
        doc = parse_doc(path.read_text())
        assert doc.url.startswith("https://www.cqc.org.uk/")
        assert chunk_doc(doc), path.name


class _FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        from types import SimpleNamespace as NS

        self.calls.append(kwargs)
        if "temperature" in kwargs:
            raise ValueError("Unsupported value: 'temperature' does not support 0 with this model.")
        return NS(
            choices=[NS(message=NS(content=" Answer [1] "))],
            usage=NS(prompt_tokens=120, completion_tokens=8),
            model="gpt-6-luna-2026-10-14",
        )


def test_openai_provider_retries_without_temperature():
    from types import SimpleNamespace as NS

    from app.providers import OpenAIProvider

    p = OpenAIProvider("sk-test", "gpt-6-luna", "text-embedding-3-small", 0.0)
    fake = _FakeCompletions()
    p.client = NS(chat=NS(completions=fake))
    res = p.chat("system", "user", 100)
    assert res.text == "Answer [1]" and res.prompt_tokens == 120 and res.completion_tokens == 8
    assert "temperature" in fake.calls[0] and "temperature" not in fake.calls[1]
    assert fake.calls[1]["max_completion_tokens"] == 100


def test_rrf_fuse_rewards_agreement_between_rankings():
    from app.rag import rrf_fuse

    fused = rrf_fuse([["a", "b", "c"], ["c", "a", "d"]], k=50)
    order = [item for item, _ in fused]
    assert order[0] == "a"  # ranked 1st and 2nd
    assert order[1] == "c"  # ranked 3rd and 1st
    assert set(order) == {"a", "b", "c", "d"}
    assert abs(dict(fused)["a"] - (1 / 51 + 1 / 52)) < 1e-12


def test_cosine():
    from app.rag import cosine

    assert abs(cosine([1, 0], [1, 0]) - 1) < 1e-9
    assert abs(cosine([1, 0], [0, 1])) < 1e-9
    assert cosine([0, 0], [1, 0]) == 0.0
