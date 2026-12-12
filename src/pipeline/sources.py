"""Collectors. Each returns list[Item]; a failing source never breaks the run (it is logged and skipped)."""
from __future__ import annotations

import hashlib
import html as htmllib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse

import feedparser
import requests

from . import config
from .models import Item

HEADERS = {"User-Agent": config.USER_AGENT, "Accept-Language": "en"}
AI_WORDS = re.compile(
    r"\b(ai|a\.i\.|llm|llms|gpt|claude|gemini|openai|anthropic|deepseek|mistral|llama|qwen|agent|agents|"
    r"model|models|neural|transformer|diffusion|copilot|chatbot|prompt|machine learning|inference|rag|mcp)\b", re.I)
BLOCK = re.compile(r"\b(crypto|bitcoin|nft|casino|porn|nsfw|giveaway|hiring|who is hiring)\b", re.I)

log = print


def _id(url: str) -> str:
    return hashlib.sha1(url.split("#")[0].rstrip("/").lower().encode()).hexdigest()[:12]


def _get(url: str, **kw) -> requests.Response:
    kw.setdefault("timeout", 20)
    headers = {**HEADERS, **kw.pop("headers", {})}
    r = requests.get(url, headers=headers, **kw)
    r.raise_for_status()
    return r


def _is_ai(text: str) -> bool:
    return bool(AI_WORDS.search(text)) and not BLOCK.search(text)


def _domain(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.")


# ---------------------------------------------------------------- page text
class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside"}

    def __init__(self):
        super().__init__()
        self.skip = 0
        self.in_p = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in ("p", "li", "h1", "h2", "h3"):
            self.in_p += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in ("p", "li", "h1", "h2", "h3") and self.in_p:
            self.in_p -= 1
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip and self.in_p and data.strip():
            self.parts.append(data.strip() + " ")


def page_text(url: str, limit: int = config.SOURCE_TEXT_CHARS) -> str:
    """Readable text of a web page (paragraphs only). Empty string if unreachable."""
    try:
        r = _get(url, timeout=20)
        if "html" not in r.headers.get("content-type", ""):
            return ""
        p = _Text()
        p.feed(r.text)
        txt = re.sub(r"[ \t]+", " ", "".join(p.parts))
        txt = re.sub(r"\n\s*\n+", "\n", txt).strip()
        return txt[:limit]
    except Exception as e:  # noqa: BLE001
        log(f"  page_text failed for {url}: {e}")
        return ""


# ---------------------------------------------------------------- collectors
def hacker_news() -> list[Item]:
    since = int((datetime.now(timezone.utc) - timedelta(hours=config.LOOKBACK_HOURS)).timestamp())
    queries = ("AI", "LLM", "GPT", "Claude", "open source model", "AI agent")

    def one(q: str) -> list[dict]:
        try:
            r = _get("https://hn.algolia.com/api/v1/search_by_date", timeout=10, params={
                "tags": "story", "query": q, "numericFilters": f"points>25,created_at_i>{since}", "hitsPerPage": 30})
            return r.json().get("hits", [])
        except Exception as e:  # noqa: BLE001  one slow query must not stall the run
            log(f"  hn query '{q}' skipped: {e}")
            return []

    with ThreadPoolExecutor(max_workers=len(queries)) as ex:
        results = list(ex.map(one, queries))
    out: dict[str, Item] = {}
    for hits in results:
        for h in hits:
            url = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
            title = h.get("title") or ""
            if not _is_ai(title):
                continue
            extra = {"hn_id": h["objectID"]}
            m = re.fullmatch(r"https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
            if m:                                     # a plain owner/name page = a repo we can fetch metadata for
                kind, extra["full_name"] = "repo", m.group(1)
            else:
                kind = "tool" if title.lower().startswith("show hn") else "news"
            out[url] = Item(id=_id(url), kind=kind, title=re.sub(r"^Show HN:\s*", "", title), url=url,
                            source="Hacker News", published=h.get("created_at", ""),
                            score=float(h.get("points") or 0) + 0.5 * float(h.get("num_comments") or 0),
                            extra=extra)
    return list(out.values())


def github_trending() -> list[Item]:
    """Proxy for 'trending': AI repos created recently with the most stars, plus older repos pushed lately."""
    token = config.env("GITHUB_TOKEN")
    hdr = {"Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    out: dict[str, Item] = {}
    day = lambda d: (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%d")  # noqa: E731
    # Established projects only: brand-new repos with sudden star counts are too often farmed or unsafe.
    queries = [f"topic:llm pushed:>{day(7)} stars:>3000", f"topic:ai pushed:>{day(7)} stars:>8000",
               f"topic:ai-tools pushed:>{day(14)} stars:>1000", f"topic:chatgpt pushed:>{day(14)} stars:>3000",
               f"topic:generative-ai pushed:>{day(7)} stars:>2000",
               f"topic:prompt-engineering pushed:>{day(7)} stars:>1500",
               f"topic:ai-agents created:{day(400)}..{day(60)} stars:>2000",
               f"topic:mcp created:{day(400)}..{day(60)} stars:>2000"]
    for q in queries:
        try:
            r = _get("https://api.github.com/search/repositories", headers=hdr,
                     params={"q": q, "sort": "stars", "order": "desc", "per_page": 15})
        except Exception as e:  # noqa: BLE001  rate limit on one query must not drop the rest
            log(f"  github query skipped ({q[:30]}...): {e}")
            continue
        for repo in r.json().get("items", []):
            url = repo["html_url"]
            desc = repo.get("description") or ""
            ascii_share = sum(c.isascii() for c in desc) / max(1, len(desc))
            if (repo.get("fork") or re.search(r"fork|mirror|clone of", desc, re.I) or ascii_share < 0.9
                    or len(desc) < 25 or repo.get("archived")):
                continue                              # forks, mirrors, farmed clones and non-English blurbs
            age_days = max(1, (datetime.now(timezone.utc) - datetime.fromisoformat(
                repo["created_at"].replace("Z", "+00:00"))).days)
            out[url] = Item(
                id=_id(url), kind="repo", title=repo["full_name"], url=url, source="GitHub",
                published=repo["created_at"], score=repo["stargazers_count"] / min(age_days, 60) + 0.002 * repo["stargazers_count"],
                text=(repo.get("description") or ""),
                extra={"stars": repo["stargazers_count"], "license": (repo.get("license") or {}).get("spdx_id"),
                       "language": repo.get("language"), "topics": repo.get("topics", []),
                       "full_name": repo["full_name"], "pushed_at": repo.get("pushed_at")})
    return list(out.values())


def github_meta(item: Item) -> None:
    """Fill stars/license/language for repos that came from somewhere other than GitHub search."""
    token = config.env("GITHUB_TOKEN")
    hdr = {"Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    try:
        r = _get(f"https://api.github.com/repos/{item.extra['full_name']}", headers=hdr).json()
        item.text = item.text or (r.get("description") or "")
        item.extra.update(stars=r["stargazers_count"], license=(r.get("license") or {}).get("spdx_id"),
                          language=r.get("language"), topics=r.get("topics", []))
    except Exception as e:  # noqa: BLE001
        log(f"  repo meta failed for {item.title}: {e}")


MIN_REPO_AGE_DAYS, MIN_REPO_STARS, MIN_OWNER_AGE_DAYS = 60, 500, 180


def _days_since(iso: str) -> int:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days


def repo_distrust(item: Item) -> str:
    """Why this repo should not be recommended to followers, or "" if it looks trustworthy. Fails closed."""
    token = config.env("GITHUB_TOKEN")
    hdr = {"Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    try:
        repo = _get(f"https://api.github.com/repos/{item.extra['full_name']}", headers=hdr).json()
        owner = _get(f"https://api.github.com/users/{repo['owner']['login']}", headers=hdr).json()
        if repo.get("fork") or repo.get("archived"):
            return "fork or archived"
        if _days_since(repo["created_at"]) < MIN_REPO_AGE_DAYS:
            return f"repo is younger than {MIN_REPO_AGE_DAYS} days"
        if repo["stargazers_count"] < MIN_REPO_STARS:
            return f"fewer than {MIN_REPO_STARS} stars"
        if _days_since(owner["created_at"]) < MIN_OWNER_AGE_DAYS:
            return "owner account is very new"
        if not repo.get("license"):
            return "no license"
    except Exception as e:  # noqa: BLE001
        return f"could not check the repo: {e}"
    return ""


def github_readme(item: Item) -> str:
    token = config.env("GITHUB_TOKEN")
    hdr = {"Accept": "application/vnd.github.raw+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    try:
        r = _get(f"https://api.github.com/repos/{item.extra['full_name']}/readme", headers=hdr)
        txt = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)", "", r.text)       # strip html tags and images
        return re.sub(r"\n{3,}", "\n\n", txt)[:config.SOURCE_TEXT_CHARS]
    except Exception as e:  # noqa: BLE001
        log(f"  readme failed for {item.title}: {e}")
        return ""


def hf_papers() -> list[Item]:
    r = _get("https://huggingface.co/api/daily_papers", params={"limit": 25})
    out = []
    for row in r.json():
        p = row.get("paper", {})
        pid = p.get("id")
        if not pid:
            continue
        url = f"https://huggingface.co/papers/{pid}"
        out.append(Item(id=_id(url), kind="paper", title=p.get("title", ""), url=url, source="Hugging Face Papers",
                        published=p.get("publishedAt", ""), score=float(p.get("upvotes") or 0) * 2,
                        text=p.get("summary", ""), extra={"upvotes": p.get("upvotes")}))
    return out


RSS_FEEDS = [
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml", "news", 40),
    ("Google AI", "https://blog.google/technology/ai/rss/", "news", 60),
    ("OpenAI", "https://openai.com/news/rss.xml", "news", 80),
    ("Product Hunt", "https://www.producthunt.com/feed?category=artificial-intelligence", "tool", 30),
    ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "news", 70),
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/", "news", 60),
    ("Wired", "https://www.wired.com/feed/tag/ai/latest/rss", "news", 55),
    ("The Decoder", "https://the-decoder.com/feed/", "news", 50),
    ("Ars Technica", "https://arstechnica.com/ai/feed/", "news", 45),
    ("MIT Technology Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed", "news", 40),
]


def rss() -> list[Item]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.LOOKBACK_HOURS * 2)
    out: list[Item] = []
    for name, url, kind, base in RSS_FEEDS:
        try:
            resp = _get(url)
            feed = feedparser.parse(resp.content)
            for i, e in enumerate(feed.entries[:15]):
                ts = e.get("published_parsed") or e.get("updated_parsed")
                dt = datetime.fromtimestamp(time.mktime(ts), timezone.utc) if ts else datetime.now(timezone.utc)
                if dt < cutoff:
                    continue
                link = e.get("link", "")
                title = htmllib.unescape(e.get("title", ""))
                summary = re.sub(r"<[^>]+>", " ", htmllib.unescape(e.get("summary", "")))
                if not link or not _is_ai(title + " " + summary):
                    continue
                out.append(Item(id=_id(link), kind=kind, title=title, url=link, source=name,
                                published=dt.isoformat(), score=float(base - i), text=re.sub(r"\s+", " ", summary)[:1500]))
        except Exception as ex:  # noqa: BLE001
            log(f"  rss {name} skipped: {ex}")
    return out


COLLECTORS = {"Hacker News": hacker_news, "GitHub": github_trending, "HF Papers": hf_papers, "RSS": rss}


def collect() -> list[Item]:
    items: list[Item] = []
    for name, fn in COLLECTORS.items():
        try:
            got = fn()
            log(f"  {name}: {len(got)} items")
            items += got
        except Exception as ex:  # noqa: BLE001
            log(f"  {name} FAILED: {ex}")
    return items


def hydrate(item: Item) -> Item:
    """Fetch the full source text the writer may use. A post without enough source text is not written."""
    if item.kind == "repo" and "full_name" in item.extra:
        if "stars" not in item.extra:
            github_meta(item)
        readme = github_readme(item)
        item.text = (f"Repository: {item.extra['full_name']}\nDescription: {item.text}\n"
                     f"Stars: {item.extra.get('stars')}\nLicense: {item.extra.get('license')}\n"
                     f"Main language: {item.extra.get('language')}\nTopics: {', '.join(item.extra.get('topics', []))}\n\n"
                     f"README:\n{readme}")
    elif item.source == "Hacker News" or len(item.text) < 800:
        body = page_text(item.url)
        item.text = (item.text + "\n\n" + body).strip()[:config.SOURCE_TEXT_CHARS]
    return item
