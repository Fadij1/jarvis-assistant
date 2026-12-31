"""Autonomous real-time internet search, multi-source extraction, fact-checking, comparison, citation reporting, and website/competitor monitoring."""

from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import hashlib
import html
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx

from backend.brain.knowledge_base import LocalKnowledgeBase
from backend.brain.memory import PersistentMemoryStore, _read_gemini_key
from backend.config import REPO_ROOT, get_settings, is_secret_configured

_MONITOR_DB_PATH = REPO_ROOT / "backend" / "data" / "web_monitors.db"
_KNOWLEDGE_NOTES_DIR = REPO_ROOT / "backend" / "data" / "knowledge_notes"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}


def _strip_html(raw: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", raw or "")).strip()


async def llm_generate_with_fallback(
    prompt: str,
    *,
    system_prompt: str = "",
    json_mode: bool = False,
) -> tuple[str, str]:
    """Generate text cleanly across Groq -> OpenRouter -> optional Gemini."""
    settings = get_settings()
    full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt

    try:
        from openai import AsyncOpenAI

        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        for label, key, base_url, model_id in (
            ("groq", settings.GROQ_API_KEY, settings.GROQ_BASE_URL, settings.GROQ_MODEL),
            ("openrouter", settings.OPENROUTER_API_KEY, settings.OPENROUTER_BASE_URL, settings.OPENROUTER_MODEL),
        ):
            if not is_secret_configured(key):
                continue
            try:
                cli = AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0, timeout=18.0)
                resp = await cli.chat.completions.create(
                    model=model_id,
                    messages=messages,  # type: ignore[arg-type]
                    temperature=0.2,
                )
                txt = (resp.choices[0].message.content or "").strip()
                if txt:
                    return txt, f"{label}:{model_id}"
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass

    gemini_key = _read_gemini_key()
    if gemini_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=gemini_key)
            cfg = types.GenerateContentConfig(response_mime_type="application/json") if json_mode else None
            for model_id in list(
                dict.fromkeys([settings.GEMINI_FLASH_MODEL, settings.GEMINI_PRO_MODEL, "gemini-2.5-flash"])
            ):
                try:
                    resp = client.models.generate_content(model=model_id, contents=full_prompt, config=cfg)
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt:
                        return txt, model_id
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass

    return "", "none"


async def web_search_realtime(query: str, max_results: int = 8, include_news: bool = True) -> dict[str, Any]:
    """Search the live web using ddgs multi-engine search, Wikipedia API, and Google News RSS."""
    q = (query or "").strip()
    if not q:
        return {"status": "ERROR", "error": "Query must not be empty."}
    limit = max(1, min(15, int(max_results)))
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    req_headers = {**_HEADERS, "Accept-Language": "en-US,en;q=0.9"}

    def _add_hit(title: str, url: str, snippet: str, source_type: str) -> bool:
        if not url or url in seen_urls or not url.startswith("http") or len(results) >= limit:
            return False
        seen_urls.add(url)
        results.append(
            {
                "title": (title or url).strip(),
                "url": url.strip(),
                "snippet": (snippet or "").strip(),
                "source_type": source_type,
            }
        )
        return len(results) >= limit

    try:
        from ddgs import DDGS

        def _run_ddgs() -> list[dict[str, Any]]:
            return list(DDGS().text(q, max_results=limit))

        ddg_hits = await asyncio.to_thread(_run_ddgs)
        for item in ddg_hits:
            if isinstance(item, dict):
                if _add_hit(
                    str(item.get("title") or ""),
                    str(item.get("href") or item.get("url") or ""),
                    str(item.get("body") or item.get("snippet") or ""),
                    "web",
                ):
                    break
    except Exception:  # noqa: BLE001
        pass

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=req_headers) as client:
        if len(results) < limit:
            try:
                ddg_html_resp = await client.post("https://html.duckduckgo.com/html/", data={"q": q})
                if ddg_html_resp.status_code == 200:
                    ddg_re = re.compile(
                        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
                        r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
                        flags=re.DOTALL | re.IGNORECASE,
                    )
                    for match in ddg_re.finditer(ddg_html_resp.text):
                        raw_href, raw_title, raw_snippet = match.groups()
                        if _add_hit(
                            _strip_html(raw_title),
                            html.unescape(raw_href),
                            _strip_html(raw_snippet),
                            "web",
                        ):
                            break
            except Exception:  # noqa: BLE001
                pass

        if len(results) < limit:
            try:
                w_resp = await client.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": q[:160],
                        "format": "json",
                        "srlimit": 3,
                    },
                )
                if w_resp.status_code == 200:
                    for item in w_resp.json().get("query", {}).get("search", []):
                        w_title = str(item.get("title") or "").strip()
                        if not w_title:
                            continue
                        w_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(w_title.replace(' ', '_'))}"
                        if _add_hit(
                            f"{w_title} - Wikipedia",
                            w_url,
                            _strip_html(item.get("snippet") or ""),
                            "reference",
                        ):
                            break
            except Exception:  # noqa: BLE001
                pass

        if include_news and len(results) < limit:
            try:
                rss_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=en-US&gl=US&ceid=US:en"
                rss_resp = await client.get(rss_url)
                if rss_resp.status_code == 200:
                    root = ET.fromstring(rss_resp.text)
                    for item in root.findall(".//item"):
                        pub = (item.findtext("pubDate") or "").strip()
                        if _add_hit(
                            (item.findtext("title") or "").strip(),
                            (item.findtext("link") or "").strip(),
                            f"Published: {pub}" if pub else "News result",
                            "news",
                        ):
                            break
            except Exception:  # noqa: BLE001
                pass

    if not results and len(q.split()) > 4:
        stop_words = {
            "the",
            "a",
            "an",
            "at",
            "in",
            "on",
            "of",
            "for",
            "to",
            "and",
            "or",
            "is",
            "are",
            "was",
            "fact",
            "check",
            "evidence",
            "standard",
        }
        kw = " ".join([w for w in re.findall(r"[a-zA-Z0-9.]+", q) if w.lower() not in stop_words][:6])
        if kw and kw.lower() != q.lower():
            return await web_search_realtime(kw, max_results=limit, include_news=include_news)

    return {
        "status": "SUCCESS" if results else "ERROR",
        "query": q,
        "count": len(results),
        "results": results,
        **({"error": "No search results returned from live web providers."} if not results else {}),
    }


async def fetch_webpage_clean(url: str, max_chars: int = 12000) -> dict[str, Any]:
    """Fetch a URL and extract its title, clean readable body text, and hyperlinks."""
    clean_url = (url or "").strip()
    if not clean_url:
        return {"status": "ERROR", "error": "URL must not be empty."}
    if not clean_url.startswith(("http://", "https://")):
        clean_url = f"https://{clean_url}"

    try:
        async with httpx.AsyncClient(timeout=14.0, follow_redirects=True, headers=_HEADERS) as client:
            resp = await client.get(clean_url)
            resp.raise_for_status()
            raw_html = resp.text
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "url": clean_url, "error": str(exc)}

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
    title = _strip_html(title_m.group(1)) if title_m else clean_url
    cleaned_html = re.sub(
        r"<(script|style|noscript|svg)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    plain = re.sub(r"\s+", " ", _strip_html(cleaned_html)).strip()
    links = [
        {"text": _strip_html(lbl), "href": urllib.parse.urljoin(str(resp.url), href)}
        for href, lbl in re.findall(
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
            raw_html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if _strip_html(lbl) and not href.startswith("#")
    ][:25]
    cap = max(500, min(30000, int(max_chars)))
    return {
        "status": "SUCCESS",
        "url": str(resp.url),
        "title": title,
        "text": plain[:cap],
        "text_hash": hashlib.sha256(plain[:20000].encode("utf-8", errors="ignore")).hexdigest(),
        "links": links,
    }


async def read_and_summarize_website(url: str, focus: str = "") -> dict[str, Any]:
    """Read a webpage in real time and return an AI executive summary with key takeaways and links."""
    page = await fetch_webpage_clean(url, max_chars=16000)
    if page.get("status") != "SUCCESS":
        return page
    focus_clause = f"Focus especially on: {focus.strip()}." if focus.strip() else ""
    summary, model_used = await llm_generate_with_fallback(
        f"Summarize this webpage concisely in structured bullet points (main points, prices/specs/dates if any, takeaways). {focus_clause}\n\n"
        f"Title: {page['title']}\nURL: {page['url']}\nContent:\n{page['text'][:12000]}"
    )
    return {
        "status": "SUCCESS",
        "url": page["url"],
        "title": page["title"],
        "summary": summary or page["text"][:1500],
        "model_used": model_used,
        "links_count": len(page.get("links") or []),
        "top_links": (page.get("links") or [])[:10],
    }


async def extract_multiple_sources(
    urls_or_query: list[str] | str,
    *,
    focus: str = "",
    max_sources: int = 4,
) -> dict[str, Any]:
    """Fetch multiple URLs concurrently (or search first if given a query) and extract structured facts per source."""
    urls: list[str] = []
    search_snippets: list[dict[str, str]] = []

    if isinstance(urls_or_query, str):
        search_res = await web_search_realtime(urls_or_query, max_results=max_sources * 2)
        search_snippets = search_res.get("results") or []
        urls = [r["url"] for r in search_snippets[:max_sources]]
    elif isinstance(urls_or_query, list):
        urls = [str(u).strip() for u in urls_or_query if str(u).strip()][:max_sources]

    if not urls:
        return {"status": "ERROR", "error": "No source URLs available to extract."}

    pages = await asyncio.gather(*(fetch_webpage_clean(u, max_chars=9000) for u in urls), return_exceptions=True)
    sources: list[dict[str, Any]] = []
    for idx, res in enumerate(pages):
        if isinstance(res, dict) and res.get("status") == "SUCCESS" and res.get("text"):
            txt = str(res["text"])
            marker = "From Wikipedia, the free encyclopedia"
            if marker in txt:
                txt = txt.split(marker, 1)[1].strip()
            sources.append(
                {
                    "index": len(sources) + 1,
                    "url": res["url"],
                    "title": res["title"],
                    "excerpt": txt[:6500],
                }
            )
        elif idx < len(search_snippets):
            snip = search_snippets[idx]
            sources.append(
                {
                    "index": len(sources) + 1,
                    "url": snip["url"],
                    "title": snip["title"],
                    "excerpt": snip["snippet"],
                }
            )

    if not sources:
        return {"status": "ERROR", "error": "Failed retrieving readable content from target sources."}

    combined = "\n\n".join(f"[{s['index']}] {s['title']} ({s['url']})\n{s['excerpt'][:4500]}" for s in sources)
    focus_line = f"Extraction focus: {focus.strip()}\n" if focus.strip() else ""
    extracted_summary, model_used = await llm_generate_with_fallback(
        f"Extract the most important factual points, statistics, prices, and quotes from these sources. "
        f"Cite every claim inline with [1], [2], etc.\n{focus_line}\n{combined}"
    )
    return {
        "status": "SUCCESS",
        "source_count": len(sources),
        "sources": [{"index": s["index"], "title": s["title"], "url": s["url"]} for s in sources],
        "extracted_facts": extracted_summary or combined[:2000],
        "model_used": model_used,
    }


async def research_topic(
    topic: str,
    *,
    depth: str = "standard",
    save_to_kb: bool = False,
) -> dict[str, Any]:
    """Autonomously plan sub-queries, search real-time web, extract multiple sources, and synthesize a cited brief."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        return {"status": "ERROR", "error": "Topic must not be empty."}

    sub_queries = [clean_topic]
    if depth.lower() in ("deep", "comprehensive", "standard"):
        plan_json, _ = await llm_generate_with_fallback(
            f"Break this research topic into 2 complementary web search queries (comma-separated, no numbering): '{clean_topic}'"
        )
        if plan_json:
            extras = [q.strip(" \"'-•0123456789.") for q in re.split(r"[\n,]+", plan_json) if len(q.strip()) > 4][:2]
            sub_queries.extend(extras)

    search_runs = await asyncio.gather(*(web_search_realtime(q, max_results=4) for q in sub_queries[:3]))
    candidate_urls: list[str] = []
    seen: set[str] = set()
    for sr in search_runs:
        for item in sr.get("results") or []:
            u = item.get("url") or ""
            if u and u not in seen:
                seen.add(u)
                candidate_urls.append(u)

    extracted = await extract_multiple_sources(
        candidate_urls[:5] if candidate_urls else clean_topic,
        focus=clean_topic,
        max_sources=5,
    )
    if extracted.get("status") != "SUCCESS":
        return extracted

    sources = extracted["sources"]
    citations_block = "\n".join(f"[{s['index']}] {s['title']} — {s['url']}" for s in sources)
    report_body, model_used = await llm_generate_with_fallback(
        f"Write a structured, objective research brief on '{clean_topic}' using ONLY the extracted source material below. "
        f"Use inline citations like [1], [2]. End with a concise Key Takeaways section.\n\n"
        f"Extracted Facts:\n{extracted['extracted_facts']}\n\nSources:\n{citations_block}"
    )

    out: dict[str, Any] = {
        "status": "SUCCESS",
        "topic": clean_topic,
        "sub_queries": sub_queries[:3],
        "sources": sources,
        "report": report_body or extracted["extracted_facts"],
        "citations": citations_block,
        "model_used": model_used,
    }
    if save_to_kb:
        saved = save_finding_to_knowledge(
            title=f"Research: {clean_topic[:80]}",
            content=f"{out['report']}\n\n## Sources\n{citations_block}",
            sources=[s["url"] for s in sources],
            tags="research",
        )
        out["saved_to_knowledge"] = saved
    return out


async def compare_products_services(items_or_query: str, criteria: str = "") -> dict[str, Any]:
    """Compare products, services, software, or prices in real time across multiple web sources."""
    clean_q = (items_or_query or "").strip()
    if not clean_q:
        return {"status": "ERROR", "error": "Provide products/services or a comparison query."}
    crit = criteria.strip() or "pricing, key features, pros, cons, performance, and best use case"
    search_q = f"{clean_q} price features comparison review"
    extracted = await extract_multiple_sources(search_q, focus=f"Compare {clean_q} on {crit}", max_sources=5)
    if extracted.get("status") != "SUCCESS":
        return extracted

    sources = extracted["sources"]
    citations = "\n".join(f"[{s['index']}] {s['title']} — {s['url']}" for s in sources)
    raw_cmp, model_used = await llm_generate_with_fallback(
        f"Compare '{clean_q}' across criteria ({crit}) using the multi-source facts below. "
        f"Return a concise Markdown comparison table followed by clear recommendations and inline citations [1], [2].\n\n"
        f"Evidence:\n{extracted['extracted_facts']}\n\nSources:\n{citations}"
    )
    return {
        "status": "SUCCESS",
        "query": clean_q,
        "criteria": crit,
        "comparison": raw_cmp or extracted["extracted_facts"],
        "sources": sources,
        "model_used": model_used,
    }


async def fact_check_claim(claim: str) -> dict[str, Any]:
    """Fact-check a statement or claim against multiple real-time web sources."""
    clean_claim = (claim or "").strip()
    if not clean_claim:
        return {"status": "ERROR", "error": "Claim must not be empty."}

    stop_words = {
        "the",
        "a",
        "an",
        "at",
        "in",
        "on",
        "of",
        "for",
        "to",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "that",
        "this",
    }
    search_query = (
        " ".join([w for w in re.findall(r"[a-zA-Z0-9.-]+", clean_claim) if w.lower() not in stop_words][:7])
        or clean_claim
    )
    extracted = await extract_multiple_sources(search_query, focus=f"Verify claim: {clean_claim}", max_sources=5)
    if extracted.get("status") != "SUCCESS":
        return extracted

    sources = extracted["sources"]
    citations = "\n".join(f"[{s['index']}] {s['title']} — {s['url']}" for s in sources)
    verdict_raw, model_used = await llm_generate_with_fallback(
        f"Fact-check this claim strictly using the retrieved evidence below:\nClaim: \"{clean_claim}\"\n\n"
        f"Evidence:\n{extracted['extracted_facts']}\n\nSources:\n{citations}\n\n"
        'Return ONLY valid JSON: {"verdict": "VERIFIED|PARTIALLY_TRUE|FALSE|UNVERIFIED", "confidence": "HIGH|MEDIUM|LOW", "summary": "concise explanation with [1] citations"}',
        json_mode=True,
    )
    parsed: dict[str, Any] = {}
    try:
        m = re.search(r"\{.*\}", verdict_raw, flags=re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        parsed = {}

    return {
        "status": "SUCCESS",
        "claim": clean_claim,
        "verdict": parsed.get("verdict") or "UNVERIFIED",
        "confidence": parsed.get("confidence") or "MEDIUM",
        "explanation": parsed.get("summary") or verdict_raw or extracted["extracted_facts"][:800],
        "sources": sources,
        "model_used": model_used,
    }


def save_finding_to_knowledge(
    title: str,
    content: str,
    *,
    sources: list[str] | None = None,
    tags: str = "research",
    project: str = "global",
) -> dict[str, Any]:
    """Save useful findings as a Markdown note, index into LocalKnowledgeBase FTS5, and store key takeaway in memory."""
    _KNOWLEDGE_NOTES_DIR.mkdir(parents=True, exist_ok=True)
    slug = (
        re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "finding").strip().lower()).strip("_")[:60]
        or f"note_{int(time.time())}"
    )
    note_path = _KNOWLEDGE_NOTES_DIR / f"{slug}_{int(time.time()) % 100000}.md"
    src_lines = "\n".join(f"- {s}" for s in (sources or []) if str(s).strip())
    md_text = (
        f"# {title.strip()}\n\n*Saved: {dt.datetime.now().isoformat(timespec='minutes')} | "
        f"Tags: {tags} | Project: {project}*\n\n{content.strip()}\n"
    )
    if src_lines:
        md_text += f"\n## Citations\n{src_lines}\n"
    note_path.write_text(md_text, encoding="utf-8")

    kb = LocalKnowledgeBase()
    try:
        kb_res = kb.index_folder(_KNOWLEDGE_NOTES_DIR)
    finally:
        kb.close()

    store = PersistentMemoryStore(db_path=get_settings().MEMORY_DB_PATH)
    try:
        summary_snippet = re.sub(r"\s+", " ", content.strip())[:240]
        store.upsert_fact(
            f"finding_{slug[:40]}",
            summary_snippet,
            category="knowledge",
            project=project,
            compute_embedding=True,
        )
    finally:
        store.close()

    return {
        "status": "SUCCESS",
        "note_path": str(note_path),
        "total_indexed_files": kb_res.get("total_indexed_files", 0),
        "memory_key": f"finding_{slug[:40]}",
    }


_RELOAD_DELAY_SEC = 3.0
_COUNTED_THINGS = (
    r"(?:page ?)?views?|visits?|visitors?|hits|users?(?: online)?|online|people|watching|viewers?|likes?|followers?|"
    r"subscribers?|comments?|replies|shares?|downloads?|reads?|votes?|points"
)
_CHANGING_BITS_RE = re.compile(
    rf"""
    \b\d{{1,2}}:\d{{2}}(?::\d{{2}})?(?:\s?[ap]\.?m\b\.?)?                                     # 14:05:09, 2:05 pm
    | \b(?:\d+|an?|one|a\ few)\s(?:sec(?:ond)?|min(?:ute)?|hour|hr|day|week|month)s?\sago\b   # 5 minutes ago
    | \bjust\snow\b
    | \b\d[\d,.]*\s?[km]?\+?\s(?:{_COUNTED_THINGS})\b                                        # 1,204 views
    | \b(?:{_COUNTED_THINGS})\s?:\s?\d[\d,.]*[km]?                                           # Visitors: 1,204
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)


def _hide_changing_bits(text: str, today: dt.date | None = None) -> str:
    """Blank out clocks, counters and the current date, which change without the page having any news."""
    out = _CHANGING_BITS_RE.sub("…", text)
    if today is not None:
        for day in (today, today - dt.timedelta(days=1)):
            d, month, year = day.day, day.strftime("%B"), day.year
            short = day.strftime("%b")
            forms = [
                day.isoformat(), f"{d:02}/{day.month:02}/{year}", f"{day.month:02}/{d:02}/{year}",
                *(f"{d} {m} {year}" for m in (month, short)), *(f"{m} {d}, {year}" for m in (month, short)),
                *(f"{d:02} {m} {year}" for m in (month, short)), *(f"{m} {d:02}, {year}" for m in (month, short)),
            ]  # fmt: skip
            weekday = rf"(?:(?:{day.strftime('%A')}|{day.strftime('%a')}),?\s)?"
            out = re.sub(rf"\b{weekday}(?:{'|'.join(map(re.escape, forms))})\b", "…", out, flags=re.IGNORECASE)
    return out


def _real_changes(old: str, new: str, reloaded: str | None = None) -> list[tuple[str, str]]:
    """List (before, after) for each changed passage, skipping what differs between two loads of the same page."""
    a, b = old.split(), new.split()
    unstable: set[int] = set()
    vanishing: set[int] = set()
    if reloaded is not None:
        again = reloaded.split()
        for tag, b1, b2, _c1, _c2 in difflib.SequenceMatcher(None, b, again, autojunk=False).get_opcodes():
            if tag == "insert":
                vanishing.add(b1)
            elif tag != "equal":
                unstable.update(range(b1, b2))
                vanishing.update((b1, b2))
    changes: list[tuple[str, str]] = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if b1 == b2 and b1 in vanishing:
            continue
        if b1 < b2 and all(i in unstable for i in range(b1, b2)):
            continue
        lead = " ".join(b[max(0, b1 - 8) : b1])
        changes.append((f"{lead} {' '.join(a[a1:a2])}".strip(), f"{lead} {' '.join(b[b1:b2])}".strip()))
    return changes


class WebMonitorStore:
    """SQLite-backed watcher for monitoring specific websites and competitor pages for changes."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or _MONITOR_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS monitors (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'website',
                    focus TEXT NOT NULL DEFAULT '',
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    last_hash TEXT NOT NULL DEFAULT '',
                    last_snapshot TEXT NOT NULL DEFAULT '',
                    last_checked REAL NOT NULL DEFAULT 0,
                    last_changed REAL NOT NULL DEFAULT 0,
                    last_diff_summary TEXT NOT NULL DEFAULT ''
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS monitor_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    monitor_id TEXT NOT NULL,
                    monitor_name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    diff_summary TEXT NOT NULL,
                    detected_at REAL NOT NULL
                );
                """
            )

    def add_monitor(
        self,
        name: str,
        url: str,
        *,
        category: str = "website",
        focus: str = "",
        interval_minutes: int = 60,
    ) -> dict[str, Any]:
        clean_url = (url or "").strip()
        if not clean_url:
            return {"status": "ERROR", "error": "URL must not be empty."}
        if not clean_url.startswith(("http://", "https://")):
            clean_url = f"https://{clean_url}"
        mon_id = (
            re.sub(r"[^a-z0-9_-]+", "_", (name or clean_url).lower()).strip("_")[:48]
            or f"mon_{int(time.time())}"
        )
        cat = "competitor" if "competitor" in (category or "").lower() else "website"
        interval = max(5, min(10080, int(interval_minutes)))
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO monitors (id, name, url, category, focus, interval_minutes)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    url = excluded.url,
                    category = excluded.category,
                    focus = excluded.focus,
                    interval_minutes = excluded.interval_minutes;
                """,
                (mon_id, name.strip() or mon_id, clean_url, cat, focus.strip(), interval),
            )
        return {
            "status": "SUCCESS",
            "monitor_id": mon_id,
            "name": name.strip() or mon_id,
            "url": clean_url,
            "category": cat,
            "interval_minutes": interval,
        }

    def list_monitors(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM monitors ORDER BY category ASC, name ASC;").fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "url": r["url"],
                "category": r["category"],
                "focus": r["focus"],
                "interval_minutes": int(r["interval_minutes"]),
                "last_checked": float(r["last_checked"]),
                "last_changed": float(r["last_changed"]),
                "last_diff_summary": r["last_diff_summary"],
            }
            for r in rows
        ]

    def recent_events(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, monitor_id, monitor_name, url, diff_summary, detected_at FROM monitor_events ORDER BY id DESC LIMIT ?;",
                (max(1, int(limit)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def remove_monitor(self, monitor_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM monitors WHERE id = ?;", (monitor_id.strip(),))
            return cur.rowcount > 0

    async def check_monitor(self, monitor_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM monitors WHERE id = ?;", (monitor_id.strip(),)).fetchone()
        if row is None:
            return {"status": "ERROR", "error": f"Monitor '{monitor_id}' not found."}

        page = await fetch_webpage_clean(row["url"], max_chars=12000)
        now = round(time.time(), 3)
        if page.get("status") != "SUCCESS":
            with self._lock, self._conn:
                self._conn.execute("UPDATE monitors SET last_checked = ? WHERE id = ?;", (now, row["id"]))
            return {"status": "ERROR", "monitor_id": row["id"], "error": page.get("error", "Fetch failed")}

        today = dt.date.today()
        new_hash = str(page["text_hash"])
        new_text = _hide_changing_bits(str(page["text"]), today)
        old_hash = str(row["last_hash"] or "")
        old_text = _hide_changing_bits(str(row["last_snapshot"] or ""))

        if not old_hash:
            with self._lock, self._conn:
                self._conn.execute(
                    "UPDATE monitors SET last_hash = ?, last_snapshot = ?, last_checked = ?, last_diff_summary = ? WHERE id = ?;",
                    (new_hash, new_text[:12000], now, "Baseline snapshot captured.", row["id"]),
                )
            return {
                "status": "SUCCESS",
                "monitor_id": row["id"],
                "name": row["name"],
                "changed": False,
                "baseline_captured": True,
            }

        changes = [] if new_hash == old_hash else _real_changes(old_text, new_text)
        if changes:
            # Rotating quotes, ads and unusual counters differ on every load, so load it once more to spot them
            await asyncio.sleep(_RELOAD_DELAY_SEC)
            second = await fetch_webpage_clean(row["url"], max_chars=12000)
            if second.get("status") == "SUCCESS":
                changes = _real_changes(old_text, new_text, _hide_changing_bits(str(second["text"]), today))
        if not changes:
            with self._lock, self._conn:
                self._conn.execute("UPDATE monitors SET last_checked = ? WHERE id = ?;", (now, row["id"]))
            return {"status": "SUCCESS", "monitor_id": row["id"], "name": row["name"], "changed": False}

        focus_hint = f"Focus on: {row['focus']}." if row["focus"] else ""
        listed = "\n".join(f"- BEFORE: {before[:400] or '(nothing)'}\n  AFTER: {after[:400]}" for before, after in changes[:15])
        diff_summary, _ = await llm_generate_with_fallback(
            f"These passages changed on monitored {row['category']} '{row['name']}' ({row['url']}). "
            f"Summarize concrete changes (pricing, new announcements, features, dates) in 2-4 bullet points. {focus_hint}\n\n"
            f"{listed}"
        )
        summary = diff_summary or f"Changed on {row['name']}: {changes[0][1][:300]}"
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE monitors SET last_hash = ?, last_snapshot = ?, last_checked = ?, last_changed = ?, last_diff_summary = ? WHERE id = ?;",
                (new_hash, new_text[:12000], now, now, summary, row["id"]),
            )
            self._conn.execute(
                "INSERT INTO monitor_events (monitor_id, monitor_name, url, diff_summary, detected_at) VALUES (?, ?, ?, ?, ?);",
                (row["id"], row["name"], row["url"], summary, now),
            )
        return {
            "status": "SUCCESS",
            "monitor_id": row["id"],
            "name": row["name"],
            "url": row["url"],
            "category": row["category"],
            "changed": True,
            "diff_summary": summary,
        }

    async def check_due_monitors(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            rows = self._conn.execute("SELECT id, last_checked, interval_minutes FROM monitors;").fetchall()
        due_ids = [
            str(r["id"])
            for r in rows
            if (now - float(r["last_checked"])) >= (int(r["interval_minutes"]) * 60)
        ]
        results: list[dict[str, Any]] = []
        for mid in due_ids:
            results.append(await self.check_monitor(mid))
        return results

    def close(self) -> None:
        with self._lock:
            self._conn.close()
