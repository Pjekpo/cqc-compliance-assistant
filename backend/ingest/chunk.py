"""Split corpus markdown into heading-aware chunks."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import yaml

CHUNKER_VERSION = "2"  # bump when chunking changes so every document is re-chunked
TARGET_WORDS = 260
MAX_WORDS = 380
OVERLAP_WORDS = 40
ALPHABET_INDEX = re.compile(r"^(?:[A-Z] \| )+[A-Z]$")


@dataclass
class Doc:
    url: str
    title: str
    last_updated: str
    retrieved: str
    body: str

    @property
    def content_hash(self) -> str:
        return hashlib.sha256((self.title + self.body).encode()).hexdigest()[:16]


@dataclass
class Chunk:
    index: int
    heading: str
    content: str

    @property
    def words(self) -> int:
        return len(self.content.split())

    @property
    def token_count(self) -> int:
        return int(self.words * 1.35)

    def embedding_text(self) -> str:
        return f"{self.heading}\n\n{self.content}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.embedding_text().encode()).hexdigest()[:24]


def parse_doc(text: str) -> Doc:
    _, front, body = text.split("---\n", 2)
    meta = yaml.safe_load(front)
    return Doc(meta["url"], meta["title"], meta.get("last_updated") or "", str(meta["retrieved"]), body.strip())


def _sections(doc: Doc) -> list[tuple[str, str]]:
    """Yield (heading path, text) for each markdown section."""
    path: list[tuple[int, str]] = []
    out: list[tuple[str, list[str]]] = []
    current: list[str] = []

    def heading_path() -> str:
        names = [doc.title] + [h for _, h in path if h.lower() != doc.title.lower()]
        return " > ".join(names)

    for line in doc.body.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            if current:
                out.append((heading_path(), current))
                current = []
            level, name = len(m.group(1)), m.group(2).strip().strip("*")
            path = [(lv, h) for lv, h in path if lv < level] + [(level, name)]
        else:
            current.append(line)
    if current:
        out.append((heading_path(), current))
    return [(h, "\n".join(lines).strip()) for h, lines in out if "\n".join(lines).strip()]


def _paragraphs(text: str) -> list[str]:
    """Paragraphs no longer than MAX_WORDS - OVERLAP_WORDS, so a chunk with overlap stays under MAX_WORDS."""
    limit = MAX_WORDS - OVERLAP_WORDS
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip() and not ALPHABET_INDEX.match(p.strip())]
    out: list[str] = []
    for p in paras:
        if len(p.split()) <= limit:
            out.append(p)
            continue
        # split long paragraphs (long lists) on line breaks, then sentences, then words
        pieces: list[str] = []
        for piece in re.split(r"\n|(?<=[.;])\s+", p):
            words = piece.split()
            pieces += [" ".join(words[i : i + TARGET_WORDS]) for i in range(0, len(words), TARGET_WORDS)] or [piece]
        buf: list[str] = []
        for piece in pieces:
            if buf and len(" ".join(buf + [piece]).split()) > TARGET_WORDS:
                out.append("\n".join(buf))
                buf = []
            buf.append(piece)
        if buf:
            out.append("\n".join(buf))
    return out


def _common_heading(headings: list[str]) -> str:
    parts = [h.split(" > ") for h in headings]
    common = []
    for level in zip(*parts):
        if len(set(level)) != 1:
            break
        common.append(level[0])
    return " > ".join(common) or headings[0]


SMALL_SECTION = 60


def chunk_doc(doc: Doc) -> list[Chunk]:
    """Chunk by section. Runs of small sections (e.g. glossary entries) are grouped,
    keeping each entry's own heading inline so the text stays correctly labelled."""
    chunks: list[Chunk] = []

    def emit(heading: str, paras: list[str]) -> None:
        buf: list[str] = []
        for p in paras:
            buf_words = len(" ".join(buf).split())
            if buf and buf_words >= 40 and buf_words + len(p.split()) > TARGET_WORDS:
                chunks.append(Chunk(len(chunks), heading, "\n\n".join(buf)))
                tail = " ".join(" ".join(buf).split()[-OVERLAP_WORDS:])
                buf = [f"…{tail}"] if len(buf) > 1 else []
            buf.append(p)
        if buf:
            chunks.append(Chunk(len(chunks), heading, "\n\n".join(buf)))

    group: list[tuple[str, list[str]]] = []

    def group_paras() -> list[str]:
        return [f"**{h.split(' > ')[-1]}**\n\n" + "\n\n".join(ps) for h, ps in group]

    def flush_group() -> None:
        if not group:
            return
        if len(group) == 1:
            emit(*group[0])
        else:
            emit(_common_heading([h for h, _ in group]), group_paras())
        group.clear()

    for heading, text in _sections(doc):
        paras = _paragraphs(text)
        if len(" ".join(paras).split()) < SMALL_SECTION:
            group.append((heading, paras))
            if sum(len(" ".join(ps).split()) for _, ps in group) >= TARGET_WORDS:
                flush_group()
            continue
        if group and sum(len(" ".join(ps).split()) for _, ps in group) < SMALL_SECTION:
            paras = group_paras() + paras  # a short lead-in joins the section that follows it
            group.clear()
        flush_group()
        emit(heading, paras)
    flush_group()
    return chunks
