"""Fetch public CQC guidance pages into data/corpus as dated markdown files.

Run:  python -m ingest.fetch_corpus            (from backend/)
      python -m ingest.fetch_corpus --max-pages 40

Crawls the seed pages in data/sources.yaml, follows links that stay inside the
allowed URL prefixes, and writes one markdown file per page with front matter
(title, url, last_updated, retrieved, licence). CQC content is reused under the
Open Government Licence v3.0.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
import yaml
from bs4 import BeautifulSoup
from markdownify import markdownify

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "data" / "sources.yaml"
CORPUS = ROOT / "data" / "corpus"
USER_AGENT = "Mozilla/5.0 (compatible; cqc-compliance-assistant/1.0; portfolio research)"
SLUG_SHORTENINGS = [
    ("regulations-service-providers-and-managers", "regs"),
    ("health-social-care-act", "hsca"),
    ("cqc-registration-regulations", "registration-regs"),
    ("assessment/single-assessment-framework", "saf"),
    ("assessment/assessing-quality-and-performance", "assessing"),
    ("assessment/evidence-categories", "evidence"),
    ("registration/guidance", "notifications-guidance"),
]
LICENCE = "Open Government Licence v3.0 (Care Quality Commission copyright)"


def canonical(url: str) -> str:
    p = urlparse(url)
    return f"https://www.cqc.org.uk{p.path.rstrip('/')}" if p.netloc.endswith("cqc.org.uk") else url


def slug_for(url: str) -> str:
    path = urlparse(url).path.strip("/")
    path = re.sub(r"^guidance-regulation/(providers/)?", "", path)
    for long, short in SLUG_SHORTENINGS:
        path = path.replace(long, short)
    return re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")[:100] or "index"


def allowed(url: str, prefixes: list[str], exclude: list[str]) -> bool:
    path = urlparse(url).path
    if not urlparse(url).netloc.endswith("cqc.org.uk"):
        return False
    if any(x in path for x in exclude) or path.lower().endswith((".pdf", ".docx", ".odt", ".xlsx")):
        return False
    return path.startswith("/node/") or any(path.startswith(p) for p in prefixes)


def extract(html: str) -> tuple[str, str, str, list[str]]:
    """Return (title, last_updated, markdown, links)."""
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.string or "").replace("- Care Quality Commission", "").strip() if soup.title else ""
    m = re.search(r"(?:Page )?last updated:?\s*(\d{1,2} \w+ \d{4})", soup.get_text(" ", strip=True), re.I)
    updated = m.group(1) if m else ""
    body = soup.select_one("div.block-system-main-block") or soup.find("main")
    links: list[str] = []
    nav = soup.select_one("div.block-book-navigation")
    for scope in (body, nav):
        if scope:
            links += [a["href"] for a in scope.find_all("a", href=True)]
    if body is None:
        return title, updated, "", links
    for tag in body.select("script, style, nav, form, button, .visually-hidden, .book-navigation, .pager"):
        tag.decompose()
    md = markdownify(str(body), heading_style="ATX", bullets="-", strip=["img", "a"])
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(?m)^(Previous page|Next page).*$", "", md)
    md = re.sub(r"(?m)^\*\*Page last updated:\*\*.*$|^Categories\s*$|^Public\s*$", "", md)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, updated, md, links


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-pages", type=int, default=150)
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests (be polite)")
    args = ap.parse_args()

    cfg = yaml.safe_load(SOURCES.read_text())
    prefixes, exclude = cfg["follow_prefixes"], cfg.get("exclude", [])
    queue = deque(cfg["seeds"])
    seen_urls: set[str] = set()
    saved: dict[str, str] = {}
    CORPUS.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()

    with httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30) as client:
        while queue and len(saved) < args.max_pages:
            url = canonical(queue.popleft())
            if url in seen_urls:
                continue
            seen_urls.add(url)
            try:
                r = client.get(url)
            except httpx.HTTPError as e:
                print(f"  ! {url}: {e}")
                continue
            final = canonical(str(r.url))
            seen_urls.add(final)
            if r.status_code != 200 or final in saved or not allowed(final, prefixes, exclude):
                continue
            title, updated, md, links = extract(r.text)
            for href in links:
                nxt = canonical(urljoin(final, href).split("#")[0])
                if allowed(nxt, prefixes, exclude) and nxt not in seen_urls:
                    queue.append(nxt)
            if len(md.split()) < cfg.get("min_words", 60):
                continue
            slug = slug_for(final)
            front = {"title": title, "url": final, "last_updated": updated, "retrieved": today, "licence": LICENCE}
            (CORPUS / f"{slug}.md").write_text("---\n" + yaml.safe_dump(front, sort_keys=False) + "---\n\n" + md + "\n")
            saved[final] = slug
            print(f"  saved {slug} ({len(md.split())} words)")
            time.sleep(args.delay)

    print(f"Saved {len(saved)} pages to {CORPUS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
