#!/usr/bin/env python3
"""Fetch Open Graph / related news images for digest article URLs and cache locally.

Fallback chain per URL / query:
  1) page og/twitter image (reject logos/icons)
  2) outbound news URLs found in page body → their og images
  3) related news search (Baidu/Bing news) → article og photos
  4) Wikipedia entity photo / Baidu images / Bing images
"""

from __future__ import annotations

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
TIMEOUT = 12
MAX_WORKERS = 8
MIN_BYTES = 8000  # skip tiny icons / topic badges

_BAD_IMG_HINTS = (
    "avatar",
    "logo",
    "icon",
    "sprite",
    "1x1",
    "pixel",
    "badge",
    "button",
    "favicon",
    "emoji",
    "topic_",
    "/topics/",
    "solidot-s",
    "btn/",
    "sparker_small",
    "default_share",
    "share_default",
    "placeholder",
)


def url_key(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def ensure_dirs(thumbs_dir: Path) -> Path:
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    return thumbs_dir


def _meta_content(soup: BeautifulSoup, *attrs_list: dict) -> str | None:
    for attrs in attrs_list:
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def _looks_like_junk_image(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in _BAD_IMG_HINTS)


def extract_image_url(page_url: str, html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    cand = _meta_content(
        soup,
        {"property": "og:image"},
        {"property": "og:image:url"},
        {"name": "twitter:image"},
        {"name": "twitter:image:src"},
        {"itemprop": "image"},
    )
    if cand and not _looks_like_junk_image(cand):
        return urljoin(page_url, cand)

    link = soup.find("link", attrs={"rel": re.compile(r"image_src", re.I)})
    if link and link.get("href"):
        href = link["href"].strip()
        if not _looks_like_junk_image(href):
            return urljoin(page_url, href)

    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-original") or ""
        if not src or src.startswith("data:") or _looks_like_junk_image(src):
            continue
        w = img.get("width")
        try:
            if w and int(str(w).replace("px", "")) < 120:
                continue
        except ValueError:
            pass
        return urljoin(page_url, src)
    return None


def extract_outbound_urls(page_url: str, html: str, limit: int = 6) -> list[str]:
    """Pull likely original-story URLs from aggregators (e.g. Solidot plain-text links)."""
    host = urlparse(page_url).netloc.lower()
    found: list[str] = []
    seen = set()

    def _add(u: str) -> None:
        u = u.strip().rstrip(").,;\"'")
        if not u.startswith("http"):
            return
        if u.lower().endswith(".pdf"):
            return
        h = urlparse(u).netloc.lower()
        if not h or h == host or "solidot.org" in h:
            return
        if any(
            x in h
            for x in (
                "twitter.com",
                "x.com",
                "facebook.com",
                "instagram.com",
                "zhiding.cn",
                "12377.cn",
                "miit.gov.cn",
                "apache.org",
                "php.net",
                "mysql.com",
            )
        ):
            return
        if u in seen:
            return
        seen.add(u)
        found.append(u)

    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a"):
        href = a.get("href") or ""
        if href.startswith("http"):
            _add(href)
    for m in re.findall(r"https?://[^\s<>\"']+", html):
        _add(m)
    # Prefer news-ish hosts first
    news_hint = (
        "cnbc",
        "reuters",
        "apnews",
        "bbc",
        "nytimes",
        "wsj",
        "bloomberg",
        "theverge",
        "techcrunch",
        "coindesk",
        "cointelegraph",
        "decrypt",
        "slashdot",
        "arxiv",
        "github",
        "gov",
        "berkshire",
    )

    def score(u: str) -> int:
        h = urlparse(u).netloc.lower()
        return 0 if any(n in h for n in news_hint) else 1

    found.sort(key=score)
    return found[:limit]


def _ext_from_url(img_url: str, content_type: str | None) -> str:
    path = urlparse(img_url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    if content_type:
        if "png" in content_type:
            return ".png"
        if "webp" in content_type:
            return ".webp"
        if "gif" in content_type:
            return ".gif"
    return ".jpg"


def _unwrap_img_proxy(img_url: str) -> str:
    """Unwrap decrypt/imgix-style proxies: .../plain/https://cdn...@webp → real URL."""
    u = img_url or ""
    m = re.search(r"/plain/(https?://.+)$", u)
    if m:
        u = m.group(1)
        u = re.sub(r"@(?:webp|avif|jpeg|jpg|png)$", "", u, flags=re.I)
    return u


def _download_image(
    session: requests.Session, img_url: str, thumbs_dir: Path, key: str
) -> str | None:
    img_url = _unwrap_img_proxy(img_url)
    if _looks_like_junk_image(img_url):
        return None
    try:
        ir = session.get(img_url, timeout=TIMEOUT, allow_redirects=True)
        ir.raise_for_status()
    except Exception:
        return None
    if not ir.content or len(ir.content) < MIN_BYTES:
        return None
    ctype = ir.headers.get("Content-Type", "")
    if "svg" in ctype or "html" in ctype or "text/" in ctype:
        return None
    ext = _ext_from_url(img_url, ctype)
    out = thumbs_dir / f"{key}{ext}"
    out.write_bytes(ir.content)
    return f"assets/thumbs/{out.name}"


def _cached_rel(thumbs_dir: Path, key: str) -> str | None:
    for ext in (".jpg", ".png", ".webp", ".gif"):
        existing = thumbs_dir / f"{key}{ext}"
        if existing.exists() and existing.stat().st_size > MIN_BYTES:
            return f"assets/thumbs/{existing.name}"
    return None


_NEWS_PHOTO_HOSTS = (
    "cnbcfm.com",
    "reutersmedia.com",
    "reuters.com",
    "apnews.com",
    "bbc.co.uk",
    "bbci.co.uk",
    "nytimes.com",
    "wsj.net",
    "bloomberg.com",
    "theverge.com",
    "techcrunch.com",
    "cloudfront.net",
    "fbcdn.net",
    "sstatic.net",
    "wikimedia.org",
    "wikipedia.org",
    "gov",
    "berkshirehathaway.com",
    "awsstatic.com",
    "googleusercontent.com",
    "upload.wikimedia.org",
    "npr.org",
    "ft.com",
    "forbesimg.com",
    "coindesk.com",
    "cointelegraph.com",
    "gtimg.com",
    "ifengimg.com",
    "inews.gtimg.com",
)


def _score_photo_url(url: str) -> int:
    """Lower is better — prefer wire/news photo CDNs over random stock art."""
    h = urlparse(url).netloc.lower()
    if any(n in h for n in _NEWS_PHOTO_HOSTS):
        return 0
    if any(x in h for x in ("shutterstock", "gettyimages", "alamy", "istock", "depositphotos")):
        return 1
    if any(x in url.lower() for x in ("cartoon", "clipart", "mascot", "sticker", "emoji")):
        return 5
    return 2


def bing_image_candidates(session: requests.Session, query: str, limit: int = 8) -> list[str]:
    q = (query or "").strip()
    if len(q) < 2:
        return []
    # Bias Bing toward news photography, not random illustrations
    q_news = q if re.search(r"\b(news|photo|dies|announces|releases)\b", q, re.I) else f"{q} news photo"
    try:
        r = session.get(
            "https://www.bing.com/images/search",
            params={"q": q_news, "form": "HDRSC2", "first": 1, "qft": '+filterui:photo-photo'},
            timeout=TIMEOUT,
            allow_redirects=True,
        )
        r.raise_for_status()
    except Exception:
        return []
    murls = re.findall(r"murl&quot;:&quot;(https?://[^&]+?)&quot;", r.text)
    cands: list[str] = []
    seen = set()
    for u in murls:
        u = unquote(u).replace("\\u0026", "&").strip()
        if not u.startswith("http") or u in seen or _looks_like_junk_image(u):
            continue
        seen.add(u)
        cands.append(u)
    cands.sort(key=_score_photo_url)
    return cands[:limit]


_WIKI_ENTITIES: list[tuple[str, str]] = [
    # (regex on query/title/what, Wikipedia page title)
    (r"Buffett|巴菲特", "Warren_Buffett"),
    (r"post-?quantum|后量子|CNSA", "Post-quantum_cryptography"),
    (r"\bNSA\b", "National_Security_Agency"),
    (r"Amazon|Ergo|亚马逊", "Amazon_(company)"),
    (r"Gemini|谷歌.*语音", "Gemini_(language_model)"),
    (r"Meta|Zuckerberg|IRL", "Meta_Platforms"),
    (r"Twitch", "Twitch_(service)"),
    (r"Bitcoin|比特币|BTC", "Bitcoin"),
    (r"temperature|warming|气候|升温|2\s*℃|2\s*°C", "Global_warming"),
    (r"population|移民|人口", "Demographics_of_the_United_States"),
]


def wikipedia_image_url(session: requests.Session, page_title: str) -> str | None:
    # Keep timeout short — Wikipedia is often blocked/slow on some networks.
    try:
        r = session.get(
            f"https://en.wikipedia.org/api/rest_v1/page/summary/{page_title}",
            timeout=5,
            headers={"User-Agent": UA + " daily-hot-digest/1.0"},
        )
        r.raise_for_status()
        data = r.json()
    except Exception:
        return None
    for key in ("originalimage", "thumbnail"):
        block = data.get(key) or {}
        src = block.get("source")
        if src and not _looks_like_junk_image(src):
            return src
    return None


def wikipedia_image_for_query(
    query: str, thumbs_dir: Path, session: requests.Session, *, force: bool = False
) -> str | None:
    q = query or ""
    page = None
    for pat, title in _WIKI_ENTITIES:
        if re.search(pat, q, re.I):
            page = title
            break
    if not page:
        return None
    key = "wiki_" + hashlib.sha1(page.encode("utf-8")).hexdigest()[:14]
    if not force:
        hit = _cached_rel(thumbs_dir, key)
        if hit:
            return hit
    img_url = wikipedia_image_url(session, page)
    if not img_url:
        return None
    return _download_image(session, img_url, thumbs_dir, key)


def baidu_image_candidates(session: requests.Session, query: str, limit: int = 10) -> list[str]:
    """Baidu image search — usually reachable when Wikimedia/Bing news hosts are not."""
    q = (query or "").strip()
    if len(q) < 2:
        return []
    url = (
        "https://image.baidu.com/search/acjson"
        f"?tn=resultjson_com&logid=1&ipn=rj&ct=201326592"
        f"&fp=result&queryWord={quote(q)}&cl=2&lm=-1&ie=utf-8&oe=utf-8"
        f"&st=-1&word={quote(q)}&pn=0&rn={max(limit, 8)}"
    )
    try:
        r = session.get(
            url,
            timeout=TIMEOUT,
            headers={
                "User-Agent": UA,
                "Referer": "https://image.baidu.com/",
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
        )
        r.raise_for_status()
        text = r.text
    except Exception:
        return []
    found: list[str] = []
    seen = set()
    for pat in (
        r'"thumbURL"\s*:\s*"(https?://[^"]+)"',
        r'"middleURL"\s*:\s*"(https?://[^"]+)"',
        r'"objURL"\s*:\s*"(https?://[^"]+)"',
    ):
        for u in re.findall(pat, text):
            u = u.replace("\\/", "/")
            if "\\u" in u:
                try:
                    u = u.encode("utf-8").decode("unicode_escape")
                except Exception:
                    pass
            if not u.startswith("http") or u in seen or _looks_like_junk_image(u):
                continue
            seen.add(u)
            found.append(u)
            if len(found) >= limit:
                return found
    return found


def _og_from_html(page_url: str, html: str) -> str | None:
    return extract_image_url(page_url, html)


_WIRE_NEWS_HOSTS = (
    "cnbc.com",
    "reuters.com",
    "apnews.com",
    "bbc.",
    "nytimes.com",
    "bloomberg.com",
    "wsj.com",
    "ft.com",
    "theguardian.com",
    "npr.org",
    "theverge.com",
    "techcrunch.com",
    "coindesk.com",
    "cointelegraph.com",
    "decrypt.co",
    "thepaper.cn",
    "caixin.com",
    "cls.cn",
    "yicai.com",
    "36kr.com",
    "huxiu.com",
    "solidot.org",
    "sina.com",
    "163.com",
    "qq.com",
    "sohu.com",
    "xinhuanet.com",
    "people.com.cn",
    "ifeng.com",
    "baijiahao.baidu.com",
)


def related_news_article_urls(session: requests.Session, query: str, limit: int = 6) -> list[str]:
    """Search Bing/Baidu for related *news articles*, then we'll take those pages' photos.

    We deliberately do NOT rely on image-search relevance (hard to judge). News-page
    og:image is good enough for a digest cover.
    """
    q = (query or "").strip()
    if len(q) < 2:
        return []
    out: list[str] = []
    seen = set()

    def _score(u: str) -> int:
        h = urlparse(u).netloc.lower()
        if any(w in h for w in ("cnbc", "reuters", "apnews", "bbc.", "nytimes", "bloomberg")):
            return 0
        if any(w in h for w in _WIRE_NEWS_HOSTS):
            return 1
        return 2

    def _add(u: str) -> None:
        u = (u or "").strip().split("#")[0]
        if not u.startswith("http"):
            return
        host = urlparse(u).netloc.lower()
        if any(
            x in host
            for x in (
                "baidu.com",
                "bing.com",
                "google.",
                "youtube.",
                "douyin.",
                "tiktok.",
                "microsoft.com",
                "miit.gov.cn",
                "beian.",
            )
        ) and "baijiahao" not in host:
            return
        if u in seen:
            return
        seen.add(u)
        out.append(u)

    def _harvest_html(html: str) -> None:
        for href in re.findall(r'href="(https?://[^"]+)"', html):
            href = href.replace("&amp;", "&")
            host = urlparse(href).netloc.lower()
            if any(w in host for w in _WIRE_NEWS_HOSTS) or "baijiahao" in host:
                _add(href)
            elif re.search(r"/(news|article|story|rain/a/|20\d{2}/|/c/)", href, re.I):
                _add(href)

    # 1) Bing web search (works in CN; returns real news article links)
    for bing_host, q_extra in (
        ("https://cn.bing.com/search", q),
        ("https://cn.bing.com/search", f"{q} 新闻"),
        ("https://www.bing.com/search", f"{q} news"),
    ):
        if len(out) >= limit:
            break
        try:
            r = session.get(
                bing_host,
                params={"q": q_extra},
                timeout=TIMEOUT,
                headers={
                    "User-Agent": UA,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                },
            )
            if r.ok and len(r.text) > 5000:
                _harvest_html(r.text)
        except Exception:
            continue

    # 2) Baidu news/web — often captcha; keep as best-effort
    for params in (
        {"rtt": 1, "bsst": 1, "cl": 2, "tn": "news", "word": q},
        {"wd": f"{q} 新闻"},
    ):
        if len(out) >= limit:
            break
        try:
            r = session.get(
                "https://www.baidu.com/s",
                params=params,
                timeout=TIMEOUT,
                headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"},
            )
            if r.ok and "bioc-static" not in str(r.url) and len(r.text) > 5000:
                _harvest_html(r.text)
        except Exception:
            continue

    out.sort(key=_score)
    return out[:limit]


def fetch_related_news_photo(
    query: str,
    thumbs_dir: Path,
    session: requests.Session,
    *,
    key: str,
) -> str | None:
    """Bing/Baidu-search related news → open article → use that article's photo."""
    articles = related_news_article_urls(session, query, limit=8)
    for page in articles:
        try:
            r = session.get(page, timeout=TIMEOUT, allow_redirects=True)
            r.raise_for_status()
        except Exception:
            continue
        final = str(r.url)
        img = _og_from_html(final, r.text)
        if not img or _looks_like_junk_image(img):
            continue
        # Prefer larger news CDNs; skip tiny share icons
        rel = _download_image(session, img, thumbs_dir, key)
        if rel:
            return rel
    return None


def fetch_image_by_query(
    query: str,
    thumbs_dir: Path,
    session: requests.Session | None = None,
    *,
    force: bool = False,
) -> str | None:
    """Prefer photos from related news articles; image-search only as last resort."""
    ensure_dirs(thumbs_dir)
    q = re.sub(r"\s+", " ", (query or "").strip())
    if len(q) < 2:
        return None
    key = "q_" + hashlib.sha1(q.encode("utf-8")).hexdigest()[:14]
    if not force:
        hit = _cached_rel(thumbs_dir, key)
        if hit:
            return hit
    sess = session or requests.Session()
    if not session:
        sess.headers.update(
            {
                "User-Agent": UA,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
        )
    # 1) Related news article photos (Bing/Baidu news search → page og:image)
    news_photo = fetch_related_news_photo(q, thumbs_dir, sess, key=key)
    if news_photo:
        return news_photo
    # 2) Wikipedia entity photos (best-effort; often blocked in CN)
    wiki = wikipedia_image_for_query(q, thumbs_dir, sess, force=force)
    if wiki:
        src = thumbs_dir / Path(wiki).name
        if src.exists():
            dst = thumbs_dir / f"{key}{src.suffix}"
            if force or not dst.exists():
                dst.write_bytes(src.read_bytes())
            return f"assets/thumbs/{dst.name}"
        return wiki
    # 3) Last resort: image search (may be off-topic; used only if news pages fail)
    for img_url in baidu_image_candidates(sess, q, limit=8):
        rel = _download_image(sess, img_url, thumbs_dir, key)
        if rel:
            return rel
    for img_url in bing_image_candidates(sess, q, limit=8):
        rel = _download_image(sess, img_url, thumbs_dir, key)
        if rel:
            return rel
    return None


def fetch_one(
    url: str,
    thumbs_dir: Path,
    session: requests.Session,
    *,
    query: str | None = None,
) -> tuple[str, str | None]:
    """Return (article_url, relative_path_or_None)."""
    key = url_key(url)
    hit = _cached_rel(thumbs_dir, key)
    if hit:
        return url, hit

    html = ""
    page_url = url
    try:
        r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
        r.raise_for_status()
        html = r.text
        page_url = str(r.url)
        img_url = extract_image_url(page_url, html)
        if img_url:
            rel = _download_image(session, img_url, thumbs_dir, key)
            if rel:
                return url, rel
    except Exception:
        html = ""

    # Aggregator / bare page → chase outbound story URLs
    if html:
        for out_u in extract_outbound_urls(page_url, html, limit=5):
            try:
                rr = session.get(out_u, timeout=TIMEOUT, allow_redirects=True)
                rr.raise_for_status()
                img_url = extract_image_url(str(rr.url), rr.text)
                if not img_url:
                    continue
                rel = _download_image(session, img_url, thumbs_dir, key)
                if rel:
                    return url, rel
            except Exception:
                continue

    # Last resort: Bing by query / page title
    q = (query or "").strip()
    if not q and html:
        soup = BeautifulSoup(html, "html.parser")
        if soup.title and soup.title.string:
            q = soup.title.string.strip()
    if q:
        rel = fetch_image_by_query(q, thumbs_dir, session)
        if rel:
            # also alias under article key for stable lookup
            src = DIGESTS_JOIN(thumbs_dir, rel)
            if src and src.exists():
                dst = thumbs_dir / f"{key}{src.suffix}"
                if not dst.exists():
                    dst.write_bytes(src.read_bytes())
                return url, f"assets/thumbs/{dst.name}"
            return url, rel
    return url, None


def DIGESTS_JOIN(thumbs_dir: Path, rel: str) -> Path | None:
    # rel like assets/thumbs/xxx.jpg — resolve beside digests/
    name = Path(rel).name
    p = thumbs_dir / name
    return p if p.exists() else None


def collect_urls_from_digest(data: dict) -> list[str]:
    urls: list[str] = []
    seen = set()
    for sec in data.get("sections") or []:
        for it in sec.get("items") or []:
            u = (it.get("url") or "").strip()
            if u and u.startswith("http") and u not in seen:
                seen.add(u)
                urls.append(u)
    return urls


def fetch_thumbs_for_urls(
    urls: Iterable[str],
    thumbs_dir: Path,
    *,
    queries: dict[str, str] | None = None,
) -> dict[str, str]:
    ensure_dirs(thumbs_dir)
    urls = list(urls)
    queries = queries or {}
    mapping: dict[str, str] = {}
    if not urls:
        return mapping

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
    )

    pending = []
    for u in urls:
        key = url_key(u)
        hit = _cached_rel(thumbs_dir, key)
        if hit:
            mapping[u] = hit
        else:
            pending.append(u)

    if pending:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            futs = [
                ex.submit(fetch_one, u, thumbs_dir, session, query=queries.get(u))
                for u in pending
            ]
            for fut in as_completed(futs):
                u, rel = fut.result()
                if rel:
                    mapping[u] = rel

    index_path = thumbs_dir / "index.json"
    prev = {}
    if index_path.exists():
        try:
            prev = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    prev.update(mapping)
    index_path.write_text(json.dumps(prev, ensure_ascii=False, indent=2), encoding="utf-8")
    return mapping


def attach_thumbs(data: dict, thumbs_dir: Path) -> dict[str, str]:
    urls = collect_urls_from_digest(data)
    queries = {}
    for sec in data.get("sections") or []:
        for it in sec.get("items") or []:
            u = (it.get("url") or "").strip()
            if u:
                queries[u] = (it.get("title") or "").strip()
    mapping = fetch_thumbs_for_urls(urls, thumbs_dir, queries=queries)
    for sec in data.get("sections") or []:
        for it in sec.get("items") or []:
            u = it.get("url") or ""
            if u in mapping:
                it["thumb"] = mapping[u]
    return mapping
