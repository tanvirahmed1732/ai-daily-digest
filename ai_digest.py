"""Daily AI news digest.

Collects AI news from ~70 sources (official lab blogs, tech press, news
aggregators, expert newsletters, Hacker News, launch/trending trackers and the
top Hugging Face papers), lets an LLM pick the 10-15 stories that matter, and
emails the result via Gmail SMTP.

Reads config from config.env in the same directory.

Usage:
    py -3 ai_digest.py              normal run (one email per day)
    py -3 ai_digest.py --dry-run    build the digest, write preview.html, send nothing
    py -3 ai_digest.py --force      send even if today's digest already went out
"""

import html as html_lib
import json
import os
import re
import smtplib
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE / "config.env"
LOG_FILE = HERE / "last_run.log"
SENT_FILE = HERE / "last_sent.txt"
STATE_FILE = HERE / "digest_state.json"
PREVIEW_FILE = HERE / "preview.html"
PREVIEW_ITEMS_FILE = HERE / "preview_items.json"

DRY_RUN = "--dry-run" in sys.argv
FORCE = "--force" in sys.argv


def load_env():
    if not ENV_FILE.exists():
        sys.exit(f"Missing {ENV_FILE}. Copy config.env.example to config.env and fill in your values (see README.md).")
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

SENDER = os.environ["GMAIL_SENDER"]
APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "")
RECIPIENTS = [e.strip() for e in os.environ["GMAIL_RECIPIENTS"].split(",")]
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

TZ_OFFSET_HOURS = float(os.environ.get("TIMEZONE_OFFSET_HOURS", "6") or "6")
TZ_LABEL = os.environ.get("TIMEZONE_LABEL", "").strip() or f"UTC{TZ_OFFSET_HOURS:+g}"
LOCAL_TZ = timezone(timedelta(hours=TZ_OFFSET_HOURS))
TODAY = datetime.now(LOCAL_TZ)
TODAY_STR = TODAY.strftime("%Y-%m-%d")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

# ---------------------------------------------------------------------------
# Tuning
# ---------------------------------------------------------------------------
MAX_ITEMS_TO_LLM = 300      # best-ranked candidates handed to the LLM
MIN_WINDOW_HOURS = 30       # look back at least this far
MAX_WINDOW_HOURS = 96       # ... and at most this far (after days with no run)
HISTORY_DAYS = 7            # remember sent stories this long (repeat protection)
HN_MIN_POINTS = 40
MAX_PAPERS = 3              # only the most-upvoted Hugging Face papers reach the LLM

# Tried in order; the free tier often answers "busy" (503), so the list is deliberately long.
GEMINI_MODELS = ["gemini-flash-latest", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.5-flash",
                 "gemini-flash-lite-latest", "gemini-2.5-flash-lite"]
GEMINI_TIMEOUT = 240        # seconds per attempt before moving on to the next model
ANTHROPIC_MODEL = "claude-sonnet-5-6"

# ---------------------------------------------------------------------------
# Sources
# kinds: official = the company itself, press = journalists, aggregator = ranks
# what the whole press covers, newsletter = human-curated roundups,
# changelog = product release notes.
# Each feed: (name, url or [url, fallback_url], kind, max items, ai_filter)
# ai_filter=True keeps only AI-related items (for general tech/business feeds).
# ---------------------------------------------------------------------------
_MIRROR = "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_%s.xml"
_GNEWS = "https://news.google.com/rss/search?q=%s+when:2d&hl=en-US&gl=US&ceid=US:en"

FEEDS = [
    # --- Official company blogs ---
    ("OpenAI", ["https://openai.com/news/rss.xml", _MIRROR % "openai_main"], "official", 8, False),
    ("OpenAI Developers", _MIRROR % "openai_developer", "official", 3, False),
    # Anthropic has no official feed; community mirrors of anthropic.com / claude.com
    ("Anthropic", _MIRROR % "anthropic_news", "official", 6, False),
    ("Claude Blog", _MIRROR % "claude", "official", 4, False),
    ("Anthropic Research", _MIRROR % "anthropic_research", "official", 2, False),
    ("Claude Release Notes", _MIRROR % "claude_changelog", "changelog", 4, False),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/", "official", 5, False),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml", "official", 4, False),
    ("Google Research", "https://research.google/blog/rss/", "official", 2, False),
    ("Google Developers AI", _MIRROR % "google_ai", "official", 2, False),
    ("Google Cloud AI", "https://cloudblog.withgoogle.com/products/ai-machine-learning/rss/", "official", 2, False),
    ("Microsoft AI", ["https://news.microsoft.com/source/topics/ai/feed/", "https://blogs.microsoft.com/feed/"], "official", 4, False),
    ("Microsoft Azure AI", "https://azure.microsoft.com/en-us/blog/category/ai-machine-learning/feed/", "official", 2, False),
    ("Meta Newsroom", "https://about.fb.com/news/feed/", "official", 3, True),
    ("Meta Engineering", "https://engineering.fb.com/category/ml-applications/feed/", "official", 2, False),
    ("Mistral AI", ["https://mistral.ai/rss.xml", _MIRROR % "mistral"], "official", 4, False),
    ("Cohere", _MIRROR % "cohere", "official", 2, False),
    ("NVIDIA Blog", "https://blogs.nvidia.com/feed/", "official", 3, False),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml", "official", 4, False),
    ("AWS ML Blog", "https://aws.amazon.com/blogs/machine-learning/feed/", "official", 3, False),
    ("Apple ML Research", "https://machinelearning.apple.com/rss.xml", "official", 2, False),
    ("BAIR Blog", "https://bair.berkeley.edu/blog/feed.xml", "official", 2, False),
    ("GitHub AI Blog", "https://github.blog/ai-and-ml/feed/", "official", 3, False),
    ("GitHub Copilot Changelog", "https://github.blog/changelog/label/copilot/feed/", "changelog", 4, False),
    ("Together AI", "https://www.together.ai/blog/rss.xml", "official", 2, False),
    ("Databricks", "https://www.databricks.com/feed", "official", 2, True),
    ("Windsurf", _MIRROR % "windsurf_blog", "official", 2, False),
    # --- Tech and business press ---
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", "press", 15, False),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "press", 10, False),
    ("Ars Technica AI", "https://arstechnica.com/ai/feed/", "press", 8, False),
    ("MIT Tech Review AI", "https://www.technologyreview.com/topic/artificial-intelligence/feed", "press", 5, False),
    ("Wired AI", "https://www.wired.com/feed/tag/ai/latest/rss", "press", 8, False),
    ("VentureBeat AI", "https://feeds.feedburner.com/venturebeat/SZYF", "press", 8, False),
    ("The Decoder", "https://the-decoder.com/feed/", "press", 10, False),
    ("SiliconANGLE AI", "https://siliconangle.com/category/ai/feed/", "press", 8, False),
    ("Financial Times AI", "https://www.ft.com/artificial-intelligence?format=rss", "press", 8, False),
    ("Bloomberg Technology", "https://feeds.bloomberg.com/technology/news.rss", "press", 8, True),
    ("CNBC Technology", "https://www.cnbc.com/id/19854910/device/rss/rss.html", "press", 8, True),
    ("NYT Technology", "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml", "press", 6, True),
    ("Axios", "https://api.axios.com/feed/", "press", 6, True),
    ("ZDNet AI", "https://www.zdnet.com/topic/artificial-intelligence/rss.xml", "press", 5, True),
    ("TestingCatalog", "https://www.testingcatalog.com/rss/", "press", 6, False),
    ("404 Media", "https://www.404media.co/rss/", "press", 3, True),
    ("Crunchbase News", "https://news.crunchbase.com/feed/", "press", 3, True),
    ("Sifted", "https://sifted.eu/feed", "press", 3, True),
    ("Tech in Asia", "https://www.techinasia.com/feed", "press", 3, True),
    ("Rest of World", "https://restofworld.org/feed/latest/", "press", 2, True),
    ("IEEE Spectrum AI", "https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss", "press", 3, False),
    ("MIT News AI", "https://news.mit.edu/rss/topic/artificial-intelligence2", "press", 2, False),
    ("Marktechpost", "https://www.marktechpost.com/feed/", "press", 4, False),
    ("InfoQ AI", "https://feed.infoq.com/ai-ml-data-eng/", "press", 3, False),
    ("KDnuggets", "https://www.kdnuggets.com/feed", "press", 2, False),
    # --- Aggregators (rank what the whole press is covering) ---
    ("Techmeme", "https://www.techmeme.com/feed.xml", "aggregator", 15, True),
    ("AlphaSignal", "https://alphasignal.ai/feed", "aggregator", 10, False),
    ("Google News", _GNEWS % "(OpenAI+OR+Anthropic+OR+DeepMind+OR+Nvidia+OR+Mistral+OR+xAI+OR+%22Meta+AI%22)", "aggregator", 20, True),
    ("Google News", _GNEWS % "AI+(launches+OR+releases+OR+unveils+OR+announces)+model", "aggregator", 15, True),
    ("Google News", _GNEWS % "AI+(funding+OR+acquisition+OR+raises+OR+regulation+OR+lawsuit)", "aggregator", 15, True),
    # --- Expert newsletters ---
    ("Simon Willison", "https://simonwillison.net/atom/everything/", "newsletter", 5, False),
    ("Latent Space / AINews", "https://www.latent.space/feed", "newsletter", 3, False),
    ("TLDR AI", "https://tldr.tech/api/rss/ai", "newsletter", 2, False),
    ("Import AI", "https://importai.substack.com/feed", "newsletter", 1, False),
    ("Last Week in AI", "https://lastweekin.ai/feed", "newsletter", 1, False),
    ("The Rundown AI", "https://rss.beehiiv.com/feeds/2R3C6Bt5wj.xml", "newsletter", 2, False),
    ("The Neuron", "https://rss.beehiiv.com/feeds/N4eCstxvgX.xml", "newsletter", 2, False),
    ("Superhuman AI", "https://rss.beehiiv.com/feeds/GcFiF2T4I5.xml", "newsletter", 2, False),
    ("Ben's Bites", "https://www.bensbites.com/feed", "newsletter", 1, False),
    ("One Useful Thing", "https://www.oneusefulthing.org/feed", "newsletter", 1, False),
    ("Interconnects", "https://www.interconnects.ai/feed", "newsletter", 1, False),
    ("Understanding AI", "https://www.understandingai.org/feed", "newsletter", 1, False),
    ("Ahead of AI", "https://magazine.sebastianraschka.com/feed", "newsletter", 1, False),
    ("Zvi Mowshowitz", "https://thezvi.substack.com/feed", "newsletter", 2, False),
    ("Exponential View", "https://www.exponentialview.co/feed", "newsletter", 1, True),
    ("Stratechery", "https://stratechery.com/feed/", "newsletter", 1, True),
    ("Platformer", "https://www.platformer.news/rss/", "newsletter", 1, True),
]

_AI_RE = re.compile(
    r"\b(a\.?i\.?|agi|llms?|gpt[\w.\-]*|chatgpt|openai|anthropic|claude|gemini|deepmind|copilot|mistral|llama|"
    r"qwen|deepseek|grok|xai|nvidia|hugging ?face|perplexity|midjourney|sora|machine learning|deep learning|"
    r"neural|artificial intelligence|generative|chatbots?|language models?|foundation models?|transformers?|"
    r"diffusion|agentic|fine[- ]?tun\w+|rag|embeddings?|gpus?|data ?cent(?:er|re)s?|humanoids?|robotics|robotaxis?|"
    r"self-driving|waymo|cursor|codex|open[- ]weights?|multimodal|superintelligence|moonshot|minimax|cohere|"
    r"ollama|vllm|mcp|text-to-\w+|speech-to-\w+|vision-language)\b",
    re.I,
)

_STOP = set(
    "the and for with from that this has have had are was were will its into over after about amid says say said "
    "new now how why what who when not but can could may you your our their his her they them than then more most "
    "just out off all any one two first also via per get gets make makes made use uses using used launch launches "
    "launched release releases released announce announces announced unveils unveil introduces introducing report "
    "reports reported update updates today week year here there been being".split()
)


def log(msg):
    line = f"[{datetime.now().isoformat()}] {msg}"
    print(line.encode("ascii", "replace").decode())
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def strip_html(text):
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def is_ai_related(text):
    return bool(_AI_RE.search(text or ""))


def url_key(url):
    return (url or "").split("#")[0].split("?")[0].rstrip("/").lower()


def title_key(title):
    return "".join(c for c in (title or "").lower() if c.isalnum())[:80]


def title_tokens(title):
    words = re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*", (title or "").lower())
    words = [w for w in words if w not in _STOP and (len(w) > 2 or any(c.isdigit() for c in w))]
    # crude plural stripping so "agents" and "agent" count as the same word
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def similar(a, b):
    """Two headline token sets that very likely describe the same story."""
    common = len(a & b)
    return common >= 3 and common / min(len(a), len(b)) >= 0.5


def parse_ts(text):
    text = (text or "").strip()
    if not text:
        return 0
    try:
        return parsedate_to_datetime(text).timestamp()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


def make_item(source, kind, title, url, snippet="", ts=0, score=0, comments=0, extra_url=""):
    return {
        "source": source,
        "kind": kind,
        "title": " ".join((title or "").split()),
        "url": (url or "").strip(),
        "snippet": (snippet or "")[:400],
        "ts": float(ts or 0),          # 0 = undated; resolved via first-seen time
        "score": int(score or 0),
        "comments": int(comments or 0),
        "extra_url": extra_url,        # e.g. Hacker News discussion link
    }


# ---------------------------------------------------------------------------
# State: what was already sent + when undated items were first seen
# ---------------------------------------------------------------------------
def load_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    state.setdefault("last_run_ts", 0)
    state.setdefault("sent", [])
    state.setdefault("seen", {})
    return state


def save_state(state):
    now = time.time()
    keep_after = (TODAY - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    state["sent"] = [s for s in state["sent"] if s.get("d", "") >= keep_after]
    state["seen"] = {k: v for k, v in state["seen"].items() if now - v < 21 * 86400}
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def window_hours(state):
    last = state.get("last_run_ts") or 0
    if not last:
        return 36.0
    gap = (time.time() - last) / 3600
    return max(MIN_WINDOW_HOURS, min(MAX_WINDOW_HOURS, gap + 6))


# ---------------------------------------------------------------------------
# Fetchers
# ---------------------------------------------------------------------------
def http_get(url, timeout=20, **kw):
    last_err = None
    for attempt in range(2):
        try:
            return requests.get(url, headers={"User-Agent": UA}, timeout=timeout, **kw)
        except Exception as e:
            last_err = e
            time.sleep(1.5)
    raise last_err


_ATOM = "{http://www.w3.org/2005/Atom}"
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
_DCDATE = "{http://purl.org/dc/elements/1.1/}date"


def _text(el):
    return (el.text or "").strip() if el is not None else ""


def parse_feed(name, kind, content):
    root = ET.fromstring(content)
    items = []
    for it in root.iter("item"):
        title = _text(it.find("title"))
        link = _text(it.find("link"))
        raw_desc = _text(it.find("description")) or _text(it.find(_CONTENT))
        ts = parse_ts(_text(it.find("pubDate")) or _text(it.find(_DCDATE)))
        source = name
        snippet = strip_html(raw_desc)
        if name == "Google News":
            publisher = _text(it.find("source"))
            if publisher and title.endswith(" - " + publisher):
                title = title[: -len(publisher) - 3]
            source = f"{publisher} (via Google News)" if publisher else name
            snippet = ""  # description is only a repeat of the headline
        elif name == "Techmeme":
            # Techmeme links to its own page; the description holds the original article
            m = re.search(r'HREF="(https?://(?!www\.techmeme\.com)[^"]+)"', raw_desc, flags=re.I)
            if m:
                link = html_lib.unescape(m.group(1))
            pub = re.search(r"\(([^()]+)\)\s*$", title)
            if pub:
                source = f"{pub.group(1)} (via Techmeme)"
                title = title[: pub.start()].strip()
            snippet = snippet.split("\u2014", 1)[-1].strip()
        if title and link:
            items.append(make_item(source, kind, title, link, snippet, ts))
    for e in root.iter(_ATOM + "entry"):
        title = _text(e.find(_ATOM + "title"))
        link = ""
        for l in e.findall(_ATOM + "link"):
            if l.attrib.get("rel", "alternate") == "alternate" and l.attrib.get("href"):
                link = l.attrib["href"].strip()
                break
        raw_desc = _text(e.find(_ATOM + "summary")) or _text(e.find(_ATOM + "content"))
        ts = parse_ts(_text(e.find(_ATOM + "published")) or _text(e.find(_ATOM + "updated")))
        if title and link:
            items.append(make_item(name, kind, strip_html(title), link, strip_html(raw_desc), ts))
    return items


def fetch_feed(feed, cutoff):
    """Returns (items, error_or_None). Undated items are kept (resolved later)."""
    name, urls, kind, cap, ai_filter = feed
    urls = [urls] if isinstance(urls, str) else urls
    err = None
    for url in urls:
        try:
            r = http_get(url)
            if r.status_code != 200:
                err = f"HTTP {r.status_code}"
                continue
            items = parse_feed(name, kind, r.content)
        except Exception as e:
            err = str(e)[:120]
            continue
        items = [it for it in items if not it["ts"] or it["ts"] >= cutoff]
        if ai_filter:
            items = [it for it in items if is_ai_related(it["title"] + " " + it["snippet"][:200])]
        # Aggregators are already ordered by importance; everything else newest first
        if kind != "aggregator":
            items.sort(key=lambda it: it["ts"], reverse=True)
        return items[:cap], None
    return [], err


def fetch_hn(cutoff):
    """AI stories from Hacker News with real traction (one Algolia request)."""
    try:
        r = http_get(
            "https://hn.algolia.com/api/v1/search",
            params={
                "tags": "story",
                "numericFilters": f"created_at_i>{int(cutoff)},points>{HN_MIN_POINTS}",
                "hitsPerPage": 500,
            },
        )
        if r.status_code != 200:
            log(f"[hn] HTTP {r.status_code}")
            return []
        items = []
        for h in r.json().get("hits", []):
            title = h.get("title") or ""
            if not is_ai_related(title):
                continue
            discussion = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            points, comments = h.get("points") or 0, h.get("num_comments") or 0
            items.append(make_item(
                "Hacker News", "community", title, h.get("url") or discussion,
                f"{points} points and {comments} comments on Hacker News.",
                h.get("created_at_i") or 0, points, comments, extra_url=discussion,
            ))
        items.sort(key=lambda it: it["score"], reverse=True)
        return items[:30]
    except Exception as e:
        log(f"[hn] error: {e}")
        return []


def fetch_hf_papers():
    """Only the most-upvoted Hugging Face Daily Papers (research kept deliberately small)."""
    try:
        r = http_get("https://huggingface.co/api/daily_papers")
        if r.status_code != 200:
            log(f"[hf_papers] HTTP {r.status_code}")
            return []
        items = []
        for p in r.json():
            paper = p.get("paper", {}) or {}
            pid = paper.get("id") or ""
            if not pid:
                continue
            upvotes = paper.get("upvotes") or 0
            items.append(make_item(
                "Hugging Face Papers", "paper", paper.get("title") or p.get("title", ""),
                f"https://huggingface.co/papers/{pid}",
                f"({upvotes} upvotes) " + " ".join((paper.get("summary") or "").split()),
                0, upvotes,
            ))
        items.sort(key=lambda it: it["score"], reverse=True)
        return items[: MAX_PAPERS * 3]
    except Exception as e:
        log(f"[hf_papers] error: {e}")
        return []


def fetch_hf_models():
    """Newly released models that are trending on Hugging Face."""
    try:
        r = http_get("https://huggingface.co/api/models", params={"sort": "trendingScore", "limit": 30})
        if r.status_code != 200:
            log(f"[hf_models] HTTP {r.status_code}")
            return []
        items = []
        newest_allowed = time.time() - 14 * 86400
        for m in r.json():
            mid = m.get("id") or ""
            if not mid or parse_ts(m.get("createdAt")) < newest_allowed:
                continue
            if re.search(r"gguf|uncensored|abliterated|-mlx|quantized|awq|exl2", mid, flags=re.I):
                continue  # re-uploads/conversions of someone else's model
            likes, downloads = m.get("likes") or 0, m.get("downloads") or 0
            items.append(make_item(
                "Hugging Face Trending Models", "tracker", f"{mid} (open model trending on Hugging Face)",
                f"https://huggingface.co/{mid}",
                f"Type: {m.get('pipeline_tag') or 'unknown'}. {likes} likes, {downloads} downloads. "
                f"First published {str(m.get('createdAt'))[:10]}.",
                0, likes,
            ))
        return items[:8]
    except Exception as e:
        log(f"[hf_models] error: {e}")
        return []


def fetch_github_trending():
    """AI repositories on GitHub's daily trending page."""
    try:
        r = http_get("https://github.com/trending?since=daily")
        if r.status_code != 200:
            log(f"[github_trending] HTTP {r.status_code}")
            return []
        items = []
        for art in re.findall(r'<article class="Box-row">(.*?)</article>', r.text, flags=re.S):
            m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([^"/]+/[^"/]+)"', art, flags=re.S)
            if not m:
                continue
            repo = m.group(1)
            d = re.search(r'<p class="[^"]*col-9[^"]*"[^>]*>(.*?)</p>', art, flags=re.S)
            desc = strip_html(d.group(1)) if d else ""
            if not is_ai_related(repo.replace("-", " ").replace("/", " ") + " " + desc):
                continue
            s = re.search(r"([\d,]+)\s+stars today", art)
            stars = int(s.group(1).replace(",", "")) if s else 0
            items.append(make_item(
                "GitHub Trending", "tracker", f"{repo} (trending open-source project on GitHub)",
                f"https://github.com/{repo}", f"{desc} ({stars} new stars today)", 0, stars,
            ))
        items.sort(key=lambda it: it["score"], reverse=True)
        return items[:8]
    except Exception as e:
        log(f"[github_trending] error: {e}")
        return []


def fetch_product_hunt():
    """AI product launches featured on Product Hunt."""
    try:
        r = http_get("https://www.producthunt.com/feed")
        if r.status_code != 200:
            log(f"[product_hunt] HTTP {r.status_code}")
            return []
        items = []
        for it in parse_feed("Product Hunt", "tracker", r.content):
            tagline = it["snippet"].split("Discussion", 1)[0].strip()
            if not is_ai_related(it["title"] + " " + tagline):
                continue
            it["snippet"] = tagline
            it["title"] = f"{it['title']} (new product launch on Product Hunt)"
            it["ts"] = 0  # the feed is ordered by featured rank, not by date
            items.append(it)
        return items[:8]
    except Exception as e:
        log(f"[product_hunt] error: {e}")
        return []


def collect(cutoff):
    items = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda f: fetch_feed(f, cutoff), FEEDS))
    working = set()
    for feed, (feed_items, err) in zip(FEEDS, results):
        if err:
            log(f"[feed {feed[0]}] error: {err}")
        else:
            working.add(feed[0])
        log(f"{feed[0]}: {len(feed_items)} items")
        items.extend(feed_items)
    for label, fn in (
        ("Hacker News", lambda: fetch_hn(cutoff)),
        ("HF Papers", fetch_hf_papers),
        ("HF Trending Models", fetch_hf_models),
        ("GitHub Trending", fetch_github_trending),
        ("Product Hunt", fetch_product_hunt),
    ):
        got = fn()
        if got:
            working.add(label)
        log(f"{label}: {len(got)} items")
        items.extend(got)
    return items, len(working)


# ---------------------------------------------------------------------------
# Cleaning, repeat protection, ranking
# ---------------------------------------------------------------------------
def resolve_undated(items, state, cutoff):
    """Undated items (trending lists, date-less feeds) count as new only when first seen."""
    now = time.time()
    out = []
    for it in items:
        if it["ts"]:
            out.append(it)
            continue
        key = url_key(it["url"])
        first_seen = state["seen"].setdefault(key, now)
        if first_seen >= cutoff:
            it["ts"] = first_seen
            out.append(it)
    return out


def dedupe(items):
    seen_urls, seen_titles, out = set(), set(), []
    for it in items:
        uk, tk = url_key(it["url"]), title_key(it["title"])
        if not it["title"] or uk in seen_urls or tk in seen_titles:
            continue
        seen_urls.add(uk)
        seen_titles.add(tk)
        out.append(it)
    return out


def drop_already_sent(items, state):
    sent_urls = {s.get("u") for s in state["sent"]}
    sent_titles = {s.get("t") for s in state["sent"]}
    past = [title_tokens(s.get("title", "")) | title_tokens(s.get("h", "")) for s in state["sent"]]
    out = []
    for it in items:
        if url_key(it["url"]) in sent_urls or title_key(it["title"]) in sent_titles:
            continue
        toks = title_tokens(it["title"])
        it["maybe_repeat"] = bool(toks) and any(p and similar(toks, p) for p in past)
        out.append(it)
    return out


def cluster(items):
    """Group items about the same story; 'coverage' = how many outlets carry it."""
    clusters = []  # list of (list of token sets, list of items)
    for it in items:
        toks = title_tokens(it["title"])
        home = None
        if len(toks) >= 3:
            for c in clusters:
                if any(similar(toks, t) for t in c[0]):
                    home = c
                    break
        if home is None:
            home = ([], [])
            clusters.append(home)
        home[0].append(toks)
        home[1].append(it)
    for n, (_, members) in enumerate(clusters, 1):
        outlets = {m["source"].split(" (via")[0] for m in members}
        for m in members:
            m["story"] = n
            m["coverage"] = len(outlets)


_KIND_WEIGHT = {"official": 60, "aggregator": 50, "press": 40, "newsletter": 35, "community": 30,
                "tracker": 30, "changelog": 25, "paper": 15}


def rank(items):
    now = time.time()
    for it in items:
        score = _KIND_WEIGHT.get(it["kind"], 30)
        score += min(100, 25 * (it.get("coverage", 1) - 1))
        if it["kind"] == "community":
            score += min(60, it["score"] / 10)
        if now - it["ts"] < 12 * 3600:
            score += 10
        it["_rank"] = score
    return sorted(items, key=lambda x: x["_rank"], reverse=True)


def limit_papers(items):
    papers = [it for it in items if it["kind"] == "paper"]
    keep = {id(p) for p in sorted(papers, key=lambda p: p["score"], reverse=True)[:MAX_PAPERS]}
    return [it for it in items if it["kind"] != "paper" or id(it) in keep]


# ---------------------------------------------------------------------------
# LLM curation (returns structured JSON; the email HTML is rendered locally so
# every link is guaranteed to be a real fetched URL)
# ---------------------------------------------------------------------------
SECTIONS = ["Models & Releases", "Tools & Products", "Industry & Business", "Research"]


def build_prompt(items, state):
    rows = []
    for i, it in enumerate(items):
        row = {
            "id": i,
            "source": it["source"],
            "kind": it["kind"],
            "title": it["title"][:220],
            "snippet": it["snippet"][:320],
            "story": it.get("story", 0),
            "coverage": it.get("coverage", 1),
            "age_h": int(max(0, time.time() - it["ts"]) / 3600),
        }
        if it["kind"] == "community":
            row["hn_points"] = it["score"]
        if it.get("maybe_repeat"):
            row["maybe_repeat"] = True
        rows.append(row)

    covered_text = sent_headlines(state)

    return f"""You are the editor of a daily AI news email for a busy reader. Today is {TODAY_STR}.

THE READER cares most about:
1. New AI models and tools they can actually try or use (releases, new features, price changes, open models).
2. AI industry and business news (funding, acquisitions, company moves, lawsuits, government policy and regulation).
They care much less about academic research: include at most 2-3 papers, and only ones with a clear practical result.

YOUR JOB: from the candidate items below, choose the 10 to 15 stories that matter most. Quality over quantity: on a slow day return fewer, never pad.

HOW TO JUDGE IMPORTANCE:
- "coverage" = number of different outlets reporting the same story; items sharing a "story" number are probably the same story. High coverage means a big story. Never leave out a story with coverage of 4 or more unless it is clearly not about AI.
- kind "official" = the company itself announcing something (the most reliable source). "press" = journalists. "aggregator" = sites ranking what the press covers. "newsletter" = expert roundups (a good hint about what matters; prefer linking the original story when it is also in the list). "community" = Hacker News (hn_points shows traction). "tracker" = trending open models, GitHub projects and product launches. "changelog" = product release notes. "paper" = research.
- Cover each story ONCE. Merge items about the same story: put the best source in "id" (prefer the official announcement, then the strongest press article) and up to 3 other items in "also".

DROP: opinion pieces and predictions with no news in them, tutorials and how-to posts, listicles, year-in-review pieces, stock-price chatter, marketing fluff, vendor case studies, gadget reviews, minor version bumps, anything not really about AI, and anything where you cannot tell what actually happened.

NO REPEATS: the stories under ALREADY SENT went out in earlier emails. Do not include them again (items flagged "maybe_repeat" deserve a careful check). Only exception: a major new development, and then the headline and summary must be about what is new.

ACCURACY RULES (strict):
- Use ONLY facts found in an item's title and snippet. Never add numbers, names, dates, prices, benchmark results or claims from your own memory.
- If the snippet is thin, write a shorter summary rather than guessing.
- Do not turn rumours, leaks or plans into facts: keep words like "reportedly" or "plans to".
- Model names, version numbers, company names and money amounts must be copied exactly as written.

WRITING STYLE: plain English for a smart non-expert.
- headline: clear and specific, at most 14 words, says what happened.
- summary: 1-2 sentences on what happened. If a technical term is unavoidable, explain it in a few words.
- why_it_matters (top stories only): one sentence on why the reader should care.

OUTPUT: return ONLY a JSON object, no markdown, in exactly this shape:
{{
  "top_stories": [
    {{"id": 0, "also": [1, 2], "headline": "...", "summary": "...", "why_it_matters": "..."}}
  ],
  "sections": [
    {{"name": "Models & Releases", "items": [{{"id": 0, "also": [], "headline": "...", "summary": "..."}}]}}
  ]
}}
- "top_stories": the 3 biggest stories of the day (fewer on a slow day).
- "sections": allowed names, in this order: {json.dumps(SECTIONS)}. Leave out empty sections. "Research" holds at most 3 items.
- A story appears in top_stories OR in one section, never both. Every "id" and "also" value must be an id from the candidate list.

ALREADY SENT (last 5 days):
{covered_text}

CANDIDATE ITEMS (JSON):
{json.dumps(rows, ensure_ascii=False)}
"""


def parse_digest(text, items):
    """Validate the LLM's JSON. Returns a clean digest dict or None."""
    text = (text or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    used = set()

    def clean(entry, top):
        if not isinstance(entry, dict):
            return None
        i = entry.get("id")
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(items) or i in used:
            return None
        headline = str(entry.get("headline") or "").strip()
        summary = str(entry.get("summary") or "").strip()
        if not headline or not summary:
            return None
        used.add(i)
        also = []
        main_toks = title_tokens(items[i]["title"]) | title_tokens(headline)
        for a in entry.get("also") or []:
            if not (isinstance(a, int) and not isinstance(a, bool) and 0 <= a < len(items)) or a in used:
                continue
            same_story = items[a].get("story") == items[i].get("story")
            if not same_story and len(title_tokens(items[a]["title"]) & main_toks) < 2:
                continue  # the model linked an unrelated article; leave it out
            used.add(a)
            also.append(a)
        return {
            "id": i,
            "also": also[:3],
            "headline": headline,
            "summary": summary,
            "why": str(entry.get("why_it_matters") or "").strip() if top else "",
        }

    top = [c for c in (clean(e, True) for e in (data.get("top_stories") or [])[:4]) if c]
    sections = []
    for sec in data.get("sections") or []:
        if not isinstance(sec, dict) or sec.get("name") not in SECTIONS:
            continue
        entries = [c for c in (clean(e, False) for e in sec.get("items") or []) if c]
        if sec["name"] == "Research":
            entries = entries[:3]
        if entries:
            sections.append({"name": sec["name"], "items": entries})
    sections.sort(key=lambda s: SECTIONS.index(s["name"]))
    total = len(top) + sum(len(s["items"]) for s in sections)
    if total < 4:
        return None
    return {"top": top, "sections": sections, "mode": "llm"}


def gemini_call(prompt, parse, label):
    """Try each Gemini model until one gives an answer that `parse` accepts."""
    if not GEMINI_KEY:
        return None
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 32768, "responseMimeType": "application/json"},
    }
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_KEY}"
        for attempt in range(3):
            try:
                r = requests.post(url, json=payload, timeout=GEMINI_TIMEOUT)
                if r.status_code == 200:
                    result = parse(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                    if result is not None:
                        log(f"[gemini {label}] success via {model} attempt {attempt + 1}")
                        return result
                    log(f"[gemini {label} {model}] unusable answer on attempt {attempt + 1}")
                    continue
                if r.status_code in (429, 500, 503):
                    wait = 2 ** attempt * 5
                    log(f"[gemini {label} {model}] HTTP {r.status_code} attempt {attempt + 1}, retry in {wait}s")
                    time.sleep(wait)
                    continue
                log(f"[gemini {label} {model}] HTTP {r.status_code}: {r.text[:300]}")
                break
            except Exception as e:
                log(f"[gemini {label} {model}] error: {str(e).replace(GEMINI_KEY, '***')}")
                break  # timeout or network problem: try the next model instead of waiting again
    log(f"[gemini {label}] all models exhausted")
    return None


def anthropic_call(prompt, parse, label):
    if not ANTHROPIC_KEY:
        return None
    try:
        import anthropic
    except ImportError:
        log("anthropic package not installed; skipping")
        return None
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
        resp = client.messages.create(
            model=ANTHROPIC_MODEL,
            max_tokens=8000,
            messages=[{"role": "user", "content": prompt}],
        )
        result = parse(resp.content[0].text)
        log(f"[anthropic {label}] {'success via ' + ANTHROPIC_MODEL if result is not None else 'unusable answer'}")
        return result
    except Exception as e:
        log(f"[anthropic {label}] error: {e}")
        return None


def llm_call(prompt, parse, label):
    result = gemini_call(prompt, parse, label)
    return result if result is not None else anthropic_call(prompt, parse, label)


# ---------------------------------------------------------------------------
# Second pass: fact-check every story against its sources and catch repeats
# ---------------------------------------------------------------------------
def all_entries(digest):
    return list(digest["top"]) + [e for sec in digest["sections"] for e in sec["items"]]


def sent_headlines(state, days=5):
    cut = (TODAY - timedelta(days=days)).strftime("%Y-%m-%d")
    lines = [f"- {s['d']}: {s['h']}" for s in state["sent"] if s.get("d", "") >= cut and s.get("h")]
    return "\n".join(lines[-80:]) or "- (nothing yet)"


def build_review_prompt(digest, items, state):
    stories = []
    for n, e in enumerate(all_entries(digest)):
        stories.append({
            "n": n,
            "headline": e["headline"],
            "summary": e["summary"],
            "why_it_matters": e["why"],
            "sources": [
                {"source": items[i]["source"], "title": items[i]["title"], "snippet": items[i]["snippet"]}
                for i in [e["id"]] + e["also"]
            ],
        })
    return f"""You are the fact-checker for a daily AI news email. Today is {TODAY_STR}. Below are the stories chosen for today's email, each with the source material it was written from.

TASK 1 - REPEATS. The headlines under ALREADY SENT went out in earlier emails. For each story decide whether it is the same news as one of them.
- Same event, product, deal, study or announcement, even if reported by a different outlet or from a slightly different angle: "repeat": true.
- Only if the sources clearly show a significant NEW development since then (a new decision, a new release, new numbers): "repeat": false, and rewrite the headline and summary so they lead with what is new.

TASK 2 - ACCURACY. Compare each headline, summary and why_it_matters with that story's sources.
- Every fact must be supported by the source titles and snippets. Fix or remove anything that is not: wrong or invented numbers, names, dates and prices, mixing up who did what, and rumours or plans written as facts.
- Never add facts that are not in the sources. If the text is already accurate, return it unchanged.
- Keep the plain-English style, the headline at most 14 words and the summary at 1-2 sentences. Leave why_it_matters empty if it was empty.

OUTPUT: return ONLY a JSON object, one entry per story with the same "n":
{{"stories": [{{"n": 0, "repeat": false, "headline": "...", "summary": "...", "why_it_matters": "..."}}]}}

ALREADY SENT (last 5 days):
{sent_headlines(state)}

TODAY'S STORIES (JSON):
{json.dumps(stories, ensure_ascii=False)}
"""


def parse_review(text, count):
    text = (text or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        rows = json.loads(text[start:end + 1]).get("stories")
    except Exception:
        return None
    if not isinstance(rows, list):
        return None
    review = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("n"), int) and 0 <= row["n"] < count:
            review[row["n"]] = row
    return review if len(review) >= count * 0.8 else None


def review_digest(digest, items, state):
    """Fact-check pass. On any failure the digest is left exactly as it was."""
    entries = all_entries(digest)
    review = llm_call(build_review_prompt(digest, items, state), lambda t: parse_review(t, len(entries)), "review")
    if review is None:
        log("[review] unavailable; keeping the first-pass text")
        return digest
    repeats = {id(e) for n, e in enumerate(entries) if review.get(n, {}).get("repeat") is True}
    if len(entries) - len(repeats) < 3:
        log(f"[review] flagged {len(repeats)} of {len(entries)} stories as repeats; too many to trust, keeping all")
        repeats = set()
    corrected = 0
    for n, e in enumerate(entries):
        row = review.get(n)
        if not row or id(e) in repeats:
            continue
        headline, summary = str(row.get("headline") or "").strip(), str(row.get("summary") or "").strip()
        why = str(row.get("why_it_matters") or "").strip()
        if headline and summary and (headline, summary) != (e["headline"], e["summary"]):
            e["headline"], e["summary"] = headline, summary
            corrected += 1
        if e["why"] and why:
            e["why"] = why
    for e in entries:
        if id(e) in repeats:
            log(f"[review] dropped repeat: {e['headline']}")
    digest["top"] = [e for e in digest["top"] if id(e) not in repeats]
    for sec in digest["sections"]:
        sec["items"] = [e for e in sec["items"] if id(e) not in repeats]
    digest["sections"] = [sec for sec in digest["sections"] if sec["items"]]
    log(f"[review] {len(repeats)} repeats dropped, {corrected} stories reworded for accuracy")
    return digest


def heuristic_digest(items):
    """No LLM available: best-ranked item of each story, grouped by source type."""
    picked, stories = [], set()
    for i, it in enumerate(items):
        if it.get("story") in stories or it.get("maybe_repeat") or it["kind"] in ("newsletter", "changelog"):
            continue
        stories.add(it.get("story"))
        picked.append(i)
        if len(picked) == 15:
            break

    def entry(i):
        it = items[i]
        return {"id": i, "also": [], "headline": it["title"], "summary": it["snippet"][:220] or it["source"], "why": ""}

    groups = {name: [] for name in SECTIONS}
    for i in picked[3:]:
        it = items[i]
        t = it["title"].lower()
        if it["kind"] == "paper":
            groups["Research"].append(entry(i))
        elif it["kind"] == "tracker":
            groups["Tools & Products"].append(entry(i))
        elif re.search(r"\b(fund\w*|rais\w+|acqui\w+|ipo|lawsuit|sues?|regulat\w+|policy|billion|million|valuation|layoffs?)\b", t):
            groups["Industry & Business"].append(entry(i))
        elif re.search(r"\b(model|weights|gpt|claude|gemini|llama|mistral|open[- ]source)\b", t):
            groups["Models & Releases"].append(entry(i))
        else:
            groups["Tools & Products"].append(entry(i))
    return {
        "top": [entry(i) for i in picked[:3]],
        "sections": [{"name": n, "items": g[:3] if n == "Research" else g} for n, g in groups.items() if g],
        "mode": "heuristic",
    }


# ---------------------------------------------------------------------------
# Rendering + sending
# ---------------------------------------------------------------------------
_COLORS = {
    "Top Stories": ("#2c3e50", "#2c3e50"),
    "Models & Releases": ("#e74c3c", "#c0392b"),
    "Tools & Products": ("#2ecc71", "#27ae60"),
    "Industry & Business": ("#9b59b6", "#8e44ad"),
    "Research": ("#3498db", "#2980b9"),
}


def _link(it, label=None):
    return f'<a href="{html_lib.escape(it["url"], quote=True)}">{html_lib.escape(label or it["source"])}</a>'


def render_html(digest, items, stats):
    esc = html_lib.escape
    count = len(digest["top"]) + sum(len(s["items"]) for s in digest["sections"])
    parts = [
        f'<p style="color:#555;font-size:14px;">AI Daily Digest \u2014 <strong>{TODAY_STR}</strong> ({esc(TZ_LABEL)}) '
        f'\u2014 <strong>{count} stories</strong> picked from {stats["candidates"]} new items across '
        f'{stats["sources"]} sources.</p>'
    ]

    def block(name, entries):
        border, text = _COLORS[name]
        parts.append(f'<h2 style="border-bottom:2px solid {border};color:{text};">{esc(name)}</h2>')
        for e in entries:
            it = items[e["id"]]
            lines = [f'<b>{esc(e["headline"])}</b>', esc(e["summary"])]
            if e.get("why"):
                lines.append(f'<span style="color:#555;"><i>Why it matters:</i> {esc(e["why"])}</span>')
            links = ["Source \u2014 " + _link(it)]
            if it.get("extra_url") and it["extra_url"] != it["url"]:
                links.append(f'<a href="{esc(it["extra_url"], quote=True)}">Discussion</a>')
            extra = []
            for a in e["also"]:
                other = items[a]
                if other.get("extra_url"):  # Hacker News: link the discussion, not the article again
                    other = dict(other, url=other["extra_url"])
                extra.append(_link(other))
            if extra:
                links.append("Also: " + ", ".join(extra))
            lines.append('<span style="font-size:13px;">' + " &nbsp;|&nbsp; ".join(links) + "</span>")
            parts.append("<p>" + "<br>\n".join(lines) + "</p>")

    if digest["top"]:
        block("Top Stories", digest["top"])
    for sec in digest["sections"]:
        block(sec["name"], sec["items"])

    parts.append('<hr style="border:none;border-top:1px solid #ddd;margin:20px 0;">')
    mode = "" if digest["mode"] == "llm" else "Heuristic mode (AI curation was unavailable today). "
    parts.append(
        f'<p style="color:#888;font-size:12px;">{mode}Sources: official AI company blogs (OpenAI, Anthropic, Google, '
        "Microsoft, Meta, Mistral, NVIDIA and more), tech and business press, Techmeme and Google News, expert "
        "newsletters, Hacker News, GitHub Trending, Hugging Face trending models and top papers, Product Hunt. "
        "Stories already sent in the last week are not repeated.</p>"
    )
    return "\n".join(parts)


def record_sent(digest, items, state):
    for e in all_entries(digest):
        for n, i in enumerate([e["id"]] + e["also"]):
            it = items[i]
            state["sent"].append({
                "d": TODAY_STR,
                "u": url_key(it["url"]),
                "t": title_key(it["title"]),
                "title": it["title"][:200],
                "h": e["headline"] if n == 0 else "",
            })


def send_email(html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"AI Daily \u2014 {TODAY_STR}"
    msg["From"] = f"AI Daily Digest <{SENDER}>"
    msg["To"] = ", ".join(RECIPIENTS)
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls()
        server.login(SENDER, APP_PASSWORD)
        server.sendmail(SENDER, RECIPIENTS, msg.as_string())
    log(f"Sent to {RECIPIENTS}")


def already_sent_today():
    if not SENT_FILE.exists():
        return False
    return SENT_FILE.read_text(encoding="utf-8").strip() == TODAY_STR


def mark_sent():
    SENT_FILE.write_text(TODAY_STR, encoding="utf-8")


def main():
    if already_sent_today() and not (DRY_RUN or FORCE):
        log(f"Already sent today ({TODAY_STR}). Skipping.")
        return
    state = load_state()
    hours = window_hours(state)
    cutoff = time.time() - hours * 3600
    log(f"Starting digest for {TODAY_STR}{' (dry run)' if DRY_RUN else ''}; looking back {hours:.0f}h")

    raw, sources_ok = collect(cutoff)
    log(f"Collected {len(raw)} items from {sources_ok} working sources")

    items = resolve_undated(raw, state, cutoff)
    items = dedupe(items)
    before = len(items)
    items = drop_already_sent(items, state)
    items = limit_papers(items)
    cluster(items)
    items = rank(items)[:MAX_ITEMS_TO_LLM]
    log(f"After dedupe: {before} items; {before - len(items)} removed as already sent, extra papers or over the cap; {len(items)} candidates")
    if not items:
        log("No new items today. Nothing to send.")
        return

    prompt = build_prompt(items, state)
    digest = llm_call(prompt, lambda t: parse_digest(t, items), "select")
    if digest:
        log("Using LLM-curated digest")
        digest = review_digest(digest, items, state)
    else:
        log("Using heuristic digest")
        digest = heuristic_digest(items)

    html = render_html(digest, items, {"candidates": len(items), "sources": sources_ok})
    count = len(digest["top"]) + sum(len(s["items"]) for s in digest["sections"])
    log(f"Digest has {count} stories")

    if DRY_RUN:
        PREVIEW_FILE.write_text(f"<html><body style=\"font-family:Arial,sans-serif;max-width:720px;margin:20px auto;\">{html}</body></html>", encoding="utf-8")
        audit = []
        for e in all_entries(digest):
            audit.append({
                "headline": e["headline"], "summary": e["summary"], "why_it_matters": e["why"],
                "based_on": [{k: items[i][k] for k in ("source", "title", "snippet", "url")} for i in [e["id"]] + e["also"]],
            })
        PREVIEW_ITEMS_FILE.write_text(json.dumps(audit, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"Dry run: preview written to {PREVIEW_FILE}; no email sent, nothing recorded")
        return

    send_email(html)
    mark_sent()
    record_sent(digest, items, state)
    state["last_run_ts"] = time.time()
    save_state(state)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"FATAL: {e}")
        raise
