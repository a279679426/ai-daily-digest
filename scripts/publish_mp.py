#!/usr/bin/env python3
"""Push today's digest into WeChat Official Account (公众号) draft / publish.

Personal 订阅号: API can only write 草稿箱 (draft). You open 公众平台 → 草稿箱 → 发布.
认证服务号 / 已认证企业订阅号: set mode=publish to auto freepublish.

Credentials (priority):
  1) env WECHAT_MP_APPID / WECHAT_MP_APPSECRET
  2) .env in repo root
  3) scripts/mp_secrets.json (optional local file, ignored by Git)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time
import zlib
from pathlib import Path

import requests
from dotenv import load_dotenv

import ai_editorial as editorial

ROOT = Path(__file__).resolve().parent.parent
DIGESTS = ROOT / "digests"
SCRIPTS = ROOT / "scripts"
TOKEN_CACHE = DIGESTS / ".mp-token.json"
COVER_CACHE = DIGESTS / "assets" / "mp-cover.png"
OA_FOOTER_IMG = DIGESTS / "assets" / "oa-contact-example.jpg"
OA_FOOTER_CDN_CACHE = DIGESTS / ".mp-footer-cdn.json"
SECRETS_FILE = SCRIPTS / "mp_secrets.json"

API = "https://api.weixin.qq.com/cgi-bin"


def _wx_json(resp: requests.Response) -> dict:
    """Parse WeChat JSON as UTF-8.

    ``requests.Response.json()`` often decodes as ISO-8859-1 when the response
    omits charset, which turns Chinese titles into mojibake in our logs only —
    the 公众平台草稿箱 itself was fine.
    """
    try:
        data = json.loads(resp.content.decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"微信接口非 JSON 响应: {resp.status_code} {resp.content[:300]!r}"
        ) from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"微信接口返回非对象: {type(data)}")
    return data


def load_creds() -> tuple[str, str]:
    load_dotenv(ROOT / ".env")
    appid = (os.getenv("WECHAT_MP_APPID") or "").strip()
    secret = (os.getenv("WECHAT_MP_APPSECRET") or "").strip()
    if not appid or not secret:
        if SECRETS_FILE.exists():
            data = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
            appid = appid or str(data.get("appid", "")).strip()
            secret = secret or str(data.get("appsecret", "")).strip()
    if not appid or not secret:
        raise SystemExit(
            "缺少公众号凭证。请在 .env 写 WECHAT_MP_APPID / WECHAT_MP_APPSECRET，"
            "或创建 scripts/mp_secrets.json。详见 README.md"
        )
    return appid, secret


def get_token(appid: str, secret: str) -> str:
    if TOKEN_CACHE.exists():
        try:
            cached = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            if (
                cached.get("appid") == appid
                and cached.get("expires_at", 0) > time.time() + 60
                and cached.get("access_token")
            ):
                return cached["access_token"]
        except Exception:
            pass
    # Prefer stable token — concurrent/refresh races invalidate the classic token.
    r = requests.post(
        f"{API}/stable_token",
        data=json.dumps(
            {
                "grant_type": "client_credential",
                "appid": appid,
                "secret": secret,
            },
            ensure_ascii=True,
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        timeout=30,
    )
    data = _wx_json(r)
    if "access_token" not in data:
        r = requests.get(
            f"{API}/token",
            params={
                "grant_type": "client_credential",
                "appid": appid,
                "secret": secret,
            },
            timeout=30,
        )
        data = _wx_json(r)
    if "access_token" not in data:
        raise RuntimeError(f"获取 access_token 失败: {data}")
    TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_CACHE.write_text(
        json.dumps(
            {
                "appid": appid,
                "access_token": data["access_token"],
                "expires_at": time.time() + int(data.get("expires_in", 7200)) - 120,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return data["access_token"]


def write_solid_png(path: Path, w: int, h: int, rgb: tuple[int, int, int]) -> None:
    """Minimal PNG writer (no Pillow)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    r, g, b = rgb
    row = b"\x00" + bytes([r, g, b]) * w
    raw = row * h

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(
        b"IDAT", zlib.compress(raw, 9)
    ) + chunk(b"IEND", b"")
    path.write_bytes(png)


def ensure_cover() -> Path:
    if COVER_CACHE.exists() and COVER_CACHE.stat().st_size > 100:
        return COVER_CACHE
    # 2.35:1-ish cover for OA thumb
    write_solid_png(COVER_CACHE, 900, 383, (24, 48, 88))
    return COVER_CACHE


# 领域兜底封面色板（抓不到 OG 图时，每篇必须不一样）
_SECTION_COVER_STYLE: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], str]] = {
    "头条速览": ((18, 42, 78), (36, 88, 140), (255, 186, 73), "早报主线"),
    "综合热点": ((34, 38, 48), (72, 78, 92), (210, 210, 220), "综合"),
    "金融": ((86, 26, 30), (140, 52, 42), (255, 168, 110), "金融"),
    "AI": ((10, 54, 74), (18, 118, 128), (110, 230, 220), "AI"),
    "自媒体 / 内容风向": ((98, 56, 20), (156, 92, 40), (255, 198, 120), "自媒体"),
    "加密货币 / Web3": ((38, 26, 86), (78, 48, 140), (196, 168, 255), "Web3"),
}


def _section_cover_fonts(size: int, bold: bool = False):
    from PIL import ImageFont

    reg = Path(r"C:\Windows\Fonts\msyh.ttc")
    bd = Path(r"C:\Windows\Fonts\msyhbd.ttc")
    path = bd if bold and bd.exists() else reg
    return ImageFont.truetype(str(path), size=size)


def ensure_section_cover(label: str, hook: str = "", *, edition: str = "morning") -> Path:
    """Generate a distinct landscape brand cover per OA section (cache by label+hook)."""
    from PIL import Image, ImageDraw, ImageFilter

    style = _SECTION_COVER_STYLE.get(label) or _SECTION_COVER_STYLE["头条速览"]
    c1, c2, accent, short = style
    slot = "晚报" if edition == "evening" else "早报"
    safe = re.sub(r"[^\w\u4e00-\u9fff]+", "_", f"{label}_{hook}")[:48] or "section"
    out = DIGESTS / "assets" / "section-covers" / f"{safe}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_size > 800:
        return out

    W, H = 900, 383
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(H):
        ty = y / max(H - 1, 1)
        for x in range(W):
            tx = x / max(W - 1, 1)
            t = min(1.0, max(0.0, ty * 0.7 + tx * 0.3))
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))

    base = im.convert("RGBA")
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-80, -120, 420, 300), fill=(*accent, 50))
    gd.ellipse((520, 180, 980, 520), fill=(255, 255, 255, 28))
    base = Image.alpha_composite(base, glow.filter(ImageFilter.GaussianBlur(36)))

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rectangle((36, 48, 48, 330), fill=(*accent, 230))
    od.rectangle((0, 320, W, H), fill=(0, 0, 0, 55))
    base = Image.alpha_composite(base, overlay)
    draw = ImageDraw.Draw(base)

    draw.text((68, 42), "AI Daily Digest", font=_section_cover_fonts(26, True), fill=(255, 255, 255))
    draw.text((68, 78), f"{slot} · {short}", font=_section_cover_fonts(20), fill=(255, 255, 255, 210))
    title = (hook or short).strip()
    if len(title) > 22:
        title = title[:21] + "…"
    draw.text((68, 160), title, font=_section_cover_fonts(40, True), fill=(255, 255, 255))
    draw.rectangle((68, 230, 260, 238), fill=accent)
    draw.text((68, 260), label if label != "头条速览" else "头条 · 今日速览", font=_section_cover_fonts(22), fill=(255, 255, 255))

    base.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
    return out


def upload_permanent_image(token: str, path: Path) -> str:
    path = to_wechat_image(path) or ensure_cover()
    kind = detect_image_kind(path)
    if not kind:
        path = ensure_cover()
        kind = detect_image_kind(path)
    if not kind:
        raise RuntimeError(f"封面格式不受支持: {path}")
    ext, mime = kind
    with path.open("rb") as f:
        r = requests.post(
            f"{API}/material/add_material",
            params={"access_token": token, "type": "image"},
            files={"media": (path.stem + ext, f, mime)},
            timeout=60,
        )
    data = _wx_json(r)
    mid = data.get("media_id")
    if not mid:
        raise RuntimeError(f"上传封面失败: {data}")
    return mid


def find_md(date_str: str, edition: str = "morning") -> Path:
    if edition == "evening":
        names = (
            f"{date_str}-evening.md",
            f"每日热点晚报-{date_str}.md",
            "latest-evening.md",
        )
    else:
        names = (f"{date_str}.md", f"每日热点简报-{date_str}.md", "latest.md")
    for name in names:
        p = DIGESTS / name
        if p.exists():
            return p
    raise FileNotFoundError(f"找不到简报 markdown: {date_str} ({edition})")


# 排版参考：SoulChildTc/wxmp-workflow card-style + Greatbeing 极简商务
# 微信剥 class / 破坏 flex；正文图必须走 media/uploadimg CDN
_PRIMARY = "#1a1a2e"
_ACCENT = "#e94560"
_LINK = "#3a5a8a"
_TEXT = "#3f3f3f"
_MUTED = "#888888"
_SOFT = "#f5f7fa"
_BORDER = "#e0e0e0"
_FONT = (
    "-apple-system-font,BlinkMacSystemFont,Helvetica Neue,PingFang SC,"
    "Hiragino Sans GB,Microsoft YaHei UI,Microsoft YaHei,Arial,sans-serif"
)
_SEC_COLORS = (
    "#1a1a2e",
    "#3a5a8a",
    "#0f766e",
    "#7c3aed",
    "#c2410c",
    "#b45309",
)
CDN_CACHE = DIGESTS / ".mp-img-cdn.json"


def _esc(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def norm_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    # drop common tracking query for matching
    u = re.sub(r"[?#].*$", "", u)
    return u.rstrip("/").lower()


def format_pub_time(iso: str) -> str:
    """2026-11-27T10:50:05+08:00 → 11-27 10:50"""
    if not iso:
        return ""
    m = re.match(
        r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})",
        iso.strip(),
    )
    if not m:
        return iso[:16]
    return f"{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}"


def load_published_map(date_str: str, edition: str = "morning") -> dict[str, str]:
    """url(norm) / title → published iso."""
    path = DIGESTS / (
        f"{date_str}-evening.sources.json"
        if edition == "evening"
        else f"{date_str}.sources.json"
    )
    out: dict[str, str] = {}
    if not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    for key in ("v2ex", "hackernews", "rss"):
        for it in data.get(key) or []:
            pub = (it.get("published") or "").strip()
            if not pub:
                continue
            u = norm_url(it.get("url") or "")
            if u:
                out[u] = pub
            t = (it.get("title") or "").strip()
            if t:
                out[f"title:{t}"] = pub
    return out


def detect_image_kind(path: Path) -> tuple[str, str] | None:
    """Return (ext_with_dot, mime) from magic bytes; None if WeChat-unsupported (e.g. webp)."""
    if not path.exists() or path.stat().st_size < 200:
        return None
    head = path.read_bytes()[:16]
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif", "image/gif"
    # RIFF....WEBP — convert later
    if head[:4] == b"RIFF" and b"WEBP" in head:
        return None
    return None


def to_wechat_image(path: Path) -> Path | None:
    """Return a local jpeg/png path WeChat accepts; convert WebP via Pillow when needed."""
    if detect_image_kind(path):
        return path
    if not path.exists():
        return None
    head = path.read_bytes()[:16]
    if not (head[:4] == b"RIFF" and b"WEBP" in head):
        return None
    out = path.with_suffix(".wx.jpg")
    if out.exists() and out.stat().st_mtime >= path.stat().st_mtime:
        return out if detect_image_kind(out) else None
    try:
        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGB")
            im.save(out, "JPEG", quality=85)
        return out if detect_image_kind(out) else None
    except Exception:
        return None


def upload_content_image(token: str, path: Path) -> str | None:
    """Upload local image → WeChat CDN URL for article body (media/uploadimg)."""
    path = to_wechat_image(path) or path
    kind = detect_image_kind(path)
    if not kind:
        return None
    ext, mime = kind
    cache: dict[str, str] = {}
    if CDN_CACHE.exists():
        try:
            cache = json.loads(CDN_CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    key = f"{path.name}:{path.stat().st_size}"
    if key in cache and cache[key].startswith("http"):
        return cache[key]
    upload_name = path.stem + ext
    with path.open("rb") as f:
        r = requests.post(
            f"{API}/media/uploadimg",
            params={"access_token": token},
            files={"media": (upload_name, f, mime)},
            timeout=60,
        )
    data = _wx_json(r)
    url = data.get("url")
    if not url:
        return None
    cache[key] = url
    CDN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    CDN_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    return url


def ensure_oa_footer_cdn(token: str) -> str:
    """Upload the shared WeChat contact card and reuse its CDN URL."""
    if not OA_FOOTER_IMG.exists():
        raise RuntimeError(f"缺少文末联系名片: {OA_FOOTER_IMG}")
    st = OA_FOOTER_IMG.stat()
    key = f"{OA_FOOTER_IMG.name}:{st.st_mtime_ns}:{st.st_size}"
    cache: dict[str, str] = {}
    if OA_FOOTER_CDN_CACHE.exists():
        try:
            cache = json.loads(OA_FOOTER_CDN_CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    hit = cache.get(key) or ""
    if hit.startswith("http"):
        return hit
    url = upload_content_image(token, OA_FOOTER_IMG)
    if not url:
        raise RuntimeError(f"文末联系名片上传失败: {OA_FOOTER_IMG}")
    cache = {key: url}
    OA_FOOTER_CDN_CACHE.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return url


def _engagement_cta_html(*, edition: str = "morning", mid: bool = False) -> str:
    """星标/在看 conversion: mid-article nudge + end CTA share the same verbs."""
    slot = "晚报" if edition == "evening" else "早报"
    if mid:
        return (
            f'<section style="margin:16px 0 20px;padding:14px 12px;text-align:center;'
            f'background:{_SOFT};border-radius:8px;">'
            f'<p style="margin:0 0 6px;font-size:14px;color:{_PRIMARY};font-weight:600;'
            f'line-height:1.7;">读到这里 · 先点右上角'
            f'<strong style="color:{_ACCENT};">「★ 星标」</strong></p>'
            f'<p style="margin:0;font-size:13px;color:#666;line-height:1.7;">'
            f'再点底部<strong style="color:{_ACCENT};">「在看」</strong>，'
            f"明天{slot}会准时出现在订阅号最前</p>"
            f"</section>"
        )
    return (
        f'<p style="margin:12px 0 6px;font-size:12px;color:#aaa;letter-spacing:3px;">'
        f"AI Daily Digest</p>"
        f'<p style="margin:0 0 6px;font-size:15px;color:#333;line-height:1.85;'
        f'font-weight:600;">① 右上角点<strong style="color:{_ACCENT};">「★ 星标」</strong>'
        f"，不错过每天{slot}</p>"
        f'<p style="margin:0 0 6px;font-size:14px;color:#444;line-height:1.8;">'
        f'② 觉得值回打开时间，点<strong style="color:{_ACCENT};">「在看」</strong>'
        f"——这是订阅号里最硬的推荐信号</p>"
        f'<p style="margin:0 0 14px;font-size:13px;color:#888;line-height:1.7;">'
        f"③ 有不同判断就留言区杠两句 · 转发给同事也友好</p>"
    )


def brand_footer_html(
    cdn: str,
    *,
    edition: str | None = None,
    note: str = "",
) -> str:
    """Render the contact card after any engagement or editorial note."""
    parts: list[str] = [
        f'<section style="margin-top:28px;padding:8px 0 0;text-align:center;'
        f'border-top:1px solid {_BORDER};">'
    ]
    if edition is not None:
        parts.append(_engagement_cta_html(edition=edition, mid=False))
    elif note:
        parts.append(
            f'<p style="margin:12px 0 14px;font-size:12px;color:{_MUTED};'
            f'line-height:1.7;">{_esc(note)}</p>'
        )
    else:
        parts.append('<p style="margin:8px 0 0;font-size:1px;line-height:1;">&nbsp;</p>')
    parts.append(
        f'<img src="{_esc(cdn)}" alt="AI Daily Digest · 联系名片" '
        f'style="width:100%;max-width:100%;height:auto;display:block;'
        f'margin:0 auto;border:0;background:#f8f5f0;" />'
        f"</section>"
    )
    return "".join(parts)


def resolve_thumb_cdn(
    token: str, article_url: str, thumb_map: dict[str, str]
) -> str | None:
    rel = thumb_map.get(article_url) or thumb_map.get(norm_url(article_url))
    if not rel:
        # fuzzy: any key that norm-matches
        nu = norm_url(article_url)
        for k, v in thumb_map.items():
            if norm_url(k) == nu:
                rel = v
                break
    if not rel:
        return None
    local = DIGESTS / rel.replace("\\", "/")
    if not local.exists():
        # rel may be assets/thumbs/x.jpg relative to digests
        local = ROOT / "digests" / rel
    if not local.exists():
        return None
    return upload_content_image(token, local)


def collect_md_urls(md: str) -> list[str]:
    return re.findall(r"\]\((https?://[^)]+)\)", md)


def ensure_thumbs_for_md(md: str) -> dict[str, str]:
    sys.path.insert(0, str(SCRIPTS))
    from fetch_thumbs import fetch_thumbs_for_urls  # noqa: WPS433

    urls = collect_md_urls(md)
    queries: dict[str, str] = {}
    for m in re.finditer(r"\[([^\]]+)\]\((https?://[^)]+)\)", md):
        title = re.sub(r"\s*\([^)]*\)\s*$", "", m.group(1)).strip()
        if title:
            queries[m.group(2)] = title
    thumbs_dir = DIGESTS / "assets" / "thumbs"
    mapping = fetch_thumbs_for_urls(urls, thumbs_dir, queries=queries)
    # also load index for previously cached
    index_path = thumbs_dir / "index.json"
    if index_path.exists():
        try:
            prev = json.loads(index_path.read_text(encoding="utf-8"))
            for k, v in prev.items():
                mapping.setdefault(k, v)
        except Exception:
            pass
    return mapping


def lookup_time(
    published_map: dict[str, str], item_title: str, url: str
) -> str:
    pub = published_map.get(norm_url(url)) or published_map.get(f"title:{item_title}")
    if not pub:
        for k, v in published_map.items():
            if k.startswith("title:") and (item_title in k[6:] or k[6:] in item_title):
                pub = v
                break
    return format_pub_time(pub) if pub else ""


def _parse_item_fields(body_lines: list[str]) -> dict:
    what = so_what = insight = cognition = takeaway = summary = ""
    plain: list[str] = []
    for raw in body_lines:
        s = raw.strip()
        if not s:
            continue
        m = re.match(r"^\*\*发生了什么\*\*[：:]\s*(.*)$", s)
        if m:
            what = m.group(1).strip()
            continue
        m = re.match(r"^\*\*意味着什么\*\*[：:]\s*(.*)$", s)
        if m:
            so_what = m.group(1).strip()
            continue
        m = re.match(r"^\*\*认知点\*\*[：:]\s*(.*)$", s)
        if m:
            cognition = m.group(1).strip()
            continue
        m = re.match(r"^\*\*怎么看\*\*[：:]\s*(.*)$", s)
        if m:
            takeaway = m.group(1).strip()
            continue
        m = re.match(r"^>\s*(?:看点|认知点)[：:]\s*(.*)$", s)
        if m:
            insight = m.group(1).strip()
            continue
        if s.startswith(">"):
            insight = s.lstrip("> ").strip()
            continue
        plain.append(s)
    if not cognition and insight:
        cognition = insight
    if plain:
        summary = " ".join(plain)
    elif what and so_what:
        summary = f"{what} {so_what}"
    elif what:
        summary = what
    return {
        "what": what,
        "so_what": so_what,
        "insight": insight,
        "cognition": cognition,
        "takeaway": takeaway,
        "summary": summary,
    }


def normalize_digest_md(md: str) -> str:
    """Ensure news items are markdown list items.

    LLM sometimes emits bare ``[title](url)`` without the leading ``- ``,
    which older parsers treated as prose and dropped — OA then only got 1 cover.
    """
    out: list[str] = []
    for line in md.splitlines():
        s = line.strip()
        if re.match(r"^\[[^\]]+\]\([^)]+\)(?:\s*\([^)]*\))?\s*$", s):
            out.append(f"- {s}")
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if md.endswith("\n") else "")


def parse_digest_sections(md: str) -> dict:
    """Parse early-brief MD → date_tag/tagline/lead/sections/quote/ask."""
    md = normalize_digest_md(md)
    lines = md.splitlines()
    date_tag = ""
    body_start = 0
    if lines and lines[0].startswith("#"):
        raw = lines[0].lstrip("#").strip()
        m = re.search(r"(\d{4}-\d{2}-\d{2})", raw)
        if m:
            date_tag = m.group(1)[5:]
        body_start = 1

    tagline = ""
    lead_parts: list[str] = []
    i = body_start
    while i < len(lines) and not lines[i].startswith("## "):
        s = lines[i].strip()
        if s.startswith(">"):
            t = s.lstrip("> ").strip()
            t = re.sub(r"^\*\*今日主线\*\*[：:]\s*", "", t)
            if t:
                tagline = t
        elif s:
            s = re.sub(r"^\*\*导语\*\*[：:]\s*", "", s)
            if s:
                lead_parts.append(s)
        i += 1
    lead = " ".join(lead_parts)

    sections: list[dict] = []
    quote = ""
    ask = ""
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("## "):
            label = re.sub(r"^\d+\.\s*", "", stripped[3:].strip())
            i += 1
            if label in ("今日一句", "聊两句"):
                buf: list[str] = []
                while i < len(lines) and not lines[i].startswith("## "):
                    s = lines[i].strip()
                    if s:
                        buf.append(s.lstrip("> ").strip())
                    i += 1
                text = " ".join(buf).strip()
                if label == "今日一句":
                    quote = text
                else:
                    ask = text
                continue
            cur: dict = {"label": label, "items": []}
            while i < len(lines) and not lines[i].startswith("## "):
                line = lines[i]
                # Accept both "- [t](u)" and bare "[t](u)" (LLM sometimes drops the dash)
                m = re.match(
                    r"^(?:-\s+)?\[([^\]]+)\]\(([^)]+)\)(?:\s*\(([^)]*)\))?\s*$",
                    line.strip(),
                )
                if m:
                    item_title, url = m.group(1), m.group(2)
                    i += 1
                    body: list[str] = []
                    while i < len(lines) and not lines[i].startswith("## "):
                        nxt = lines[i]
                        # stop at next item (dash or bare markdown link)
                        if re.match(
                            r"^(?:-\s+)?\[[^\]]+\]\([^)]+\)",
                            nxt.strip(),
                        ):
                            break
                        if nxt.startswith("# "):
                            break
                        if nxt.strip():
                            body.append(nxt)
                        i += 1
                    fields = _parse_item_fields(body)
                    cur["items"].append(
                        {"title": item_title, "url": url, **fields}
                    )
                else:
                    i += 1
            sections.append(cur)
            continue
        i += 1
    return {
        "date_tag": date_tag,
        "tagline": tagline,
        "lead": lead,
        "sections": sections,
        "quote": quote,
        "ask": ask,
    }


def _wrap_article_html(inner: str) -> str:
    return (
        f'<section style="margin:0;padding:0;box-sizing:border-box;font-family:{_FONT};'
        f'color:{_TEXT};font-size:15px;line-height:1.75;word-wrap:break-word;'
        f'-webkit-text-size-adjust:100%;">'
        f'<section style="padding:0 12px;text-align:justify;">'
        f"{inner}"
        f"</section></section>"
    )


def _is_mostly_english(title: str) -> bool:
    t = re.sub(r"\s+", "", title or "")
    if not t:
        return True
    ascii_n = sum(1 for c in t if ord(c) < 128)
    return ascii_n / len(t) >= 0.55


def _cjk_ratio(text: str) -> float:
    t = re.sub(r"\s+", "", text or "")
    if not t:
        return 0.0
    cjk = sum(1 for c in t if "\u4e00" <= c <= "\u9fff")
    return cjk / len(t)


def _looks_chinese_hard_title(title: str) -> bool:
    """Feed title must read as a Chinese news sentence, not truncated English nouns."""
    t = (title or "").strip()
    if len(t) < 6:
        return False
    if _is_mostly_english(t):
        return False
    if _cjk_ratio(t) < 0.45:
        return False
    # Reject stubs like "Amazon Ergo…" / "NSA …" left after bad truncation
    letters = re.sub(r"[^A-Za-z]", "", t)
    if len(letters) >= 12 and _cjk_ratio(t) < 0.6:
        return False
    return True


def _zh_hook(title: str, max_len: int = 20) -> str:
    """Strip trailing English paren / noise; keep a scannable Chinese hook for OA titles."""
    t = (title or "").strip()
    t = re.sub(r"\s*\([^)]*\)\s*$", "", t).strip()
    t = re.sub(r"\s+", " ", t)
    if len(t) > max_len:
        for sep in ("：", ":", "——", "—", "｜", "|", "，", ","):
            if sep in t:
                left = t.split(sep, 1)[0].strip()
                # 避免切成「…流出中」「…显示」这种半截话
                if left.endswith(("中", "时", "后", "上", "下", "内", "的", "地", "得", "与", "和")):
                    continue
                if 6 <= len(left) <= max_len:
                    t = left
                    break
    if len(t) > max_len:
        cut = t[:max_len]
        broke = False
        for i in range(len(cut) - 1, max(6, max_len - 10), -1):
            if cut[i] in " 　，、；;：:｜|—-/":
                cut = cut[:i]
                broke = True
                break
        if not broke and cut and cut[-1].isascii() and cut[-1].isalnum():
            j = len(cut) - 1
            while j > 6 and cut[j].isascii() and (cut[j].isalnum() or cut[j] in "._"):
                j -= 1
            if j > 6:
                cut = cut[: j + 1].rstrip()
        t = cut.rstrip("，、；; /-") + "…"
    return t or "今日热点"


def _hook_from_what(what: str, max_len: int = 26) -> str:
    """Turn「发生了什么」into a Chinese news-headline style hook."""
    t = (what or "").strip()
    t = re.sub(r"^据[^，。]{0,16}(?:报道|称|显示)[，,]?", "", t)
    t = re.sub(r"（[^）]*[A-Za-z][^）]*）", "", t)
    t = re.sub(r"\([^)]*\)", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = t.replace(" ", "")
    for sep in ("。", "；", "！", "？"):
        if sep in t:
            t = t.split(sep, 1)[0]
            break
    soft_ends = ("指出", "称", "表示", "认为", "显示", "声明", "报道")
    if "，" in t:
        left, right = t.split("，", 1)
        left, right = left.strip(), right.strip()
        if any(left.endswith(s) for s in soft_ends) or len(left) < 10:
            # 「XX指出，实质内容…」→ 优先实质内容；分析师/英文机构名不硬拼前缀
            parts = re.split(r"(发布|宣布|指出|称|表示|认为|显示|声明)", left, maxsplit=1)
            subj = (parts[0] if parts else "").strip()
            body = re.sub(r"^(强烈)?建议", "要求", right)
            if (
                subj
                and not _is_mostly_english(subj)
                and "分析师" not in left
                and "研究" not in left
                and subj not in body[:12]
            ):
                if len(subj) > 10:
                    subj = subj[:8]
                t = subj + body
            else:
                t = body
        elif 8 <= len(left) <= max_len + 4:
            t = left
    # Common agency shorteners / noise compression for feed titles
    t = t.replace("美国国家安全局", "NSA")
    t = re.sub(r"要求美国国家安全系统立即过渡到", "要求立即迁移", t)
    t = re.sub(r"约?(\d+)\s*%反映了", r"近\1%实为", t)
    t = t.replace("市场中性基差交易", "基差去杠杆")
    t = t.replace("的机械去杠杆", "")
    t = t.replace("“", "").replace("”", "").replace('"', "")
    t = re.sub(
        r"近期创纪录的比特币ETF流出中，近(\d+)%实为基金进行基差去杠杆.*",
        r"比特币ETF创纪录流出近\1%属基差去杠杆",
        t,
    )
    return _zh_hook(t, max_len)


def _oa_item_hook(item: dict | None, max_len: int = 26) -> str:
    """OA feed title hook: Chinese news sentence. Never leave truncated English nouns."""
    if not item:
        return "今日热点速览"
    title = (item.get("title") or "").strip()
    what = (item.get("what") or "").strip()
    if title and _looks_chinese_hard_title(title):
        hook = _zh_hook(title, max_len)
        if _looks_chinese_hard_title(hook) or _cjk_ratio(hook) >= 0.5:
            return hook
    if what:
        hook = _hook_from_what(what, max_len)
        if hook and (_looks_chinese_hard_title(hook) or _cjk_ratio(hook) >= 0.45):
            return hook
    # Last resort: strip Latin tokens from title; never ship English stubs to OA list
    if title:
        zh_only = re.sub(r"[A-Za-z][A-Za-z0-9+._/\-]{1,}", "", title)
        zh_only = re.sub(r"\s+", " ", zh_only).strip(" -—|/·")
        if _cjk_ratio(zh_only) >= 0.55 and len(zh_only) >= 6:
            return _zh_hook(zh_only, max_len)
    return "今日硬核热点"


def _english_search_queries(item: dict | None) -> list[str]:
    """English / news-photo search strings so Bing returns wire photos, not random art."""
    if not item:
        return []
    out: list[str] = []
    title = (item.get("title") or "").strip()
    what = (item.get("what") or "").strip()
    blob = f"{title} {what}"
    m = re.search(r"\(([^)]*[A-Za-z]{4,}[^)]*)\)\s*$", title)
    if m:
        out.append(m.group(1).strip())
    if title and _is_mostly_english(title):
        out.append(re.sub(r"\s*\([^)]*\)\s*$", "", title).strip())
    # Entity hints for Chinese-only headlines
    rules = (
        (r"巴菲特", "Warren Buffett dies"),
        (r"后量子|CNSA", "NSA post-quantum cryptography"),
        (r"NSA", "NSA post-quantum cryptography advisory"),
        (r"亚马逊|Ergo", "Amazon Ergo open weights model"),
        (r"升温|2\s*℃|2\s*°C|哥白尼", "global temperature 2C November record"),
        (r"人口.*减少|移民", "US population decline immigration"),
        (r"Meta|IRL", "Meta IRL app announce"),
        (r"Twitch", "Twitch CEO Dan Clancy stepping down"),
        (r"比特币\s*ETF|ETF.*流出", "Bitcoin ETF record outflows"),
        (r"Gemini\s*4", "Google Gemini 4 Live voice"),
    )
    for pat, en in rules:
        if re.search(pat, blob, re.I):
            out.append(en)
    # de-dupe
    seen = set()
    uniq = []
    for q in out:
        q = re.sub(r"\s+", " ", q).strip()
        if q and q.lower() not in seen:
            seen.add(q.lower())
            uniq.append(q)
    return uniq


_DOMAIN_SHORT = {
    "综合热点": "综合",
    "金融": "金融",
    "AI": "AI",
    "自媒体 / 内容风向": "自媒体",
    "加密货币 / Web3": "Web3",
}


def _feed_title(item: dict) -> str:
    title = " ".join((item.get("title") or "").split())
    if len(re.findall(r"[\u4e00-\u9fff]", title)) >= 6:
        if len(title) <= 64:
            return title
        return _zh_hook(title, 63)
    return _oa_item_hook(item, 63)


def _cover_digest(tagline: str, lead: str, head_items: list[dict]) -> str:
    if tagline:
        return tagline[:120]
    if lead:
        return lead[:120]
    if head_items:
        it = head_items[0]
        return (it.get("so_what") or it.get("what") or it["title"])[:120]
    return "AI Daily Digest · 今日热点速览"


def _item_digest(it: dict) -> str:
    return (
        it.get("cognition")
        or it.get("insight")
        or it.get("so_what")
        or it.get("what")
        or it.get("summary")
        or it["title"]
    )[:120]


def _footer_html(edition: str = "morning", footer_cdn: str = "") -> str:
    if footer_cdn:
        return brand_footer_html(footer_cdn, edition=edition)
    return (
        f'<section style="margin-top:28px;padding:18px 10px;text-align:center;'
        f'border-top:1px solid {_BORDER};">'
        f"{_engagement_cta_html(edition=edition, mid=False)}"
        f"</section>"
    )


def _item_body_html(it: dict, *, deep: bool = False) -> str:
    bits: list[str] = []
    body_size = "14px" if deep else "13.5px"
    gap = "10px" if deep else "8px"

    def block(label: str, text: str, *, accent: bool = False, box: bool = False) -> str:
        color = _ACCENT if accent else _PRIMARY
        if box:
            return (
                f'<section style="margin:{gap} 0 0;padding:10px 12px;background:{_SOFT};'
                f'border-left:3px solid {color};">'
                f'<p style="margin:0 0 4px;font-size:12px;font-weight:bold;color:{color};'
                f'letter-spacing:1px;">{_esc(label)}</p>'
                f'<p style="margin:0;font-size:{body_size};color:#333;line-height:1.75;'
                f'text-align:justify;">{_esc(text)}</p></section>'
            )
        return (
            f'<p style="margin:0 0 {gap};font-size:{body_size};color:#555;line-height:1.8;'
            f'text-align:justify;">'
            f'<strong style="color:{color};">{_esc(label)}</strong> {_esc(text)}</p>'
        )

    if it.get("what"):
        bits.append(block("发生了什么", it["what"]))
    if it.get("so_what"):
        bits.append(block("意味着什么", it["so_what"], accent=True))
    cognition = it.get("cognition") or it.get("insight") or ""
    if cognition:
        bits.append(block("认知点", cognition, accent=True, box=True))
    if it.get("takeaway"):
        bits.append(block("怎么看", it["takeaway"], accent=True, box=True))
    if not bits and it.get("summary"):
        bits.append(
            f'<p style="margin:0;font-size:{body_size};color:#666;line-height:1.75;'
            f'text-align:justify;">{_esc(it["summary"])}</p>'
        )
    return "".join(bits)


def render_section_html(
    *,
    sec_label: str,
    sec_index: int,
    items: list[dict],
    date_tag: str,
    published_map: dict[str, str],
    cdn_by_url: dict[str, str],
    tagline: str = "",
    lead: str = "",
    quote: str = "",
    ask: str = "",
    deep_first: bool = False,
    mid_cta: bool = False,
    edition: str = "morning",
    footer_cdn: str = "",
    include_footer: bool = True,
) -> str:
    sec_color = _SEC_COLORS[(sec_index - 1) % len(_SEC_COLORS)]
    slot = "晚报" if edition == "evening" else "早报"
    parts: list[str] = []
    parts.append(
        f'<section style="text-align:center;padding:6px 0 16px;margin:0 0 6px;'
        f'border-bottom:1px solid {_BORDER};">'
        f'<p style="margin:0 0 6px;font-size:11px;letter-spacing:4px;color:{_MUTED};">'
        f"AI Daily Digest</p>"
        f'<section style="display:inline-block;padding:5px 14px;background:{_SOFT};'
        f'border-radius:14px;font-size:12px;color:{_PRIMARY};font-weight:600;">'
        f"{slot}{' · ' + date_tag if date_tag else ''}"
        f"</section></section>"
    )
    if tagline:
        parts.append(
            f'<p style="margin:0 0 12px;font-size:16px;font-weight:700;color:{_PRIMARY};'
            f'line-height:1.55;text-align:center;">{_esc(tagline)}</p>'
        )
    if lead:
        parts.append(
            f'<section style="margin:0 0 18px;padding:12px 14px;background:{_SOFT};'
            f'border-left:4px solid {_PRIMARY};">'
            f'<p style="margin:0 0 4px;font-size:12px;font-weight:bold;color:{_PRIMARY};'
            f'letter-spacing:2px;">导读</p>'
            f'<p style="margin:0;font-size:14px;color:#555;line-height:1.85;'
            f'text-align:justify;">{_esc(lead)}</p></section>'
        )
    parts.append(
        f'<h2 style="font-size:18px;font-weight:bold;color:{sec_color};'
        f'margin:8px 0 8px;padding:4px 0 4px 12px;border-left:4px solid {sec_color};'
        f'line-height:1.4;">{_esc(sec_label)}</h2>'
    )
    lens_hint = {
        "AI综合": "产业格局 · 规则与生态",
        "AI技术": "方法 · 证据 · 能力边界",
        "AI商业落地": "使用场景 · 部署成本 · 实际效果",
    }.get(sec_label, "")
    if lens_hint and sec_label not in {"头条", "今日速览", "今日必读"}:
        parts.append(
            f'<p style="margin:0 0 14px;font-size:12px;color:{_MUTED};line-height:1.6;">'
            f"{_esc(lens_hint)}</p>"
        )

    for n, it in enumerate(items, 1):
        item_title = it["title"]
        url = it["url"]
        when = lookup_time(published_map, item_title, url)
        time_html = ""
        if when:
            time_html = (
                f'<span style="display:inline-block;margin-left:6px;padding:1px 7px;'
                f'font-size:11px;color:{sec_color};border:1px solid {sec_color};'
                f'border-radius:3px;vertical-align:middle;">{_esc(when)}</span>'
            )
        img_cdn = cdn_by_url.get(url) or cdn_by_url.get(norm_url(url)) or ""
        # 通栏大图在上：小左图在长摘要旁会显得又小又空
        if deep_first and n == 1:
            img_block = ""
            if img_cdn:
                img_block = (
                    f'<img src="{_esc(img_cdn)}" style="width:100%;max-width:100%;'
                    f'display:block;border-radius:6px;margin:0 0 12px;background:#eee;" />'
                )
            parts.append(
                f'<section style="margin:0 0 18px;">'
                f"{img_block}"
                f'<p style="margin:0 0 8px;font-size:17px;font-weight:bold;color:{_PRIMARY};'
                f'line-height:1.45;">'
                f'<a href="{_esc(url)}" style="color:{_PRIMARY};text-decoration:none;">'
                f"{_esc(item_title)}</a>{time_html}</p>"
                f"{_item_body_html(it, deep=True)}</section>"
            )
            continue

        img_block = ""
        if img_cdn:
            img_block = (
                f'<img src="{_esc(img_cdn)}" style="width:100%;max-width:100%;height:auto;'
                f'max-height:220px;object-fit:cover;display:block;border-radius:6px;'
                f'margin:0 0 10px;background:#eee;" />'
            )
        parts.append(
            f'<section style="margin:0 0 14px;padding:12px;border:1px solid {_BORDER};'
            f'border-left:4px solid {sec_color};border-radius:0 6px 6px 0;">'
            f"{img_block}"
            f'<p style="margin:0 0 6px;font-size:15px;font-weight:bold;color:{_PRIMARY};'
            f'line-height:1.5;">'
            f'<span style="color:{sec_color};margin-right:6px;">{n:02d}</span>'
            f'<a href="{_esc(url)}" style="color:{_PRIMARY};text-decoration:none;">'
            f"{_esc(item_title)}</a>{time_html}</p>"
            f"{_item_body_html(it)}</section>"
        )

    if quote:
        parts.append(
            f'<section style="margin:22px 0 12px;padding:14px 16px;text-align:center;'
            f'border-top:1px dashed #d0d8e4;">'
            f'<p style="margin:0 0 6px;font-size:12px;color:{_MUTED};letter-spacing:2px;">今日一句</p>'
            f'<p style="margin:0;font-size:15px;font-weight:600;color:{_PRIMARY};'
            f'line-height:1.7;">{_esc(quote)}</p></section>'
        )
    if ask:
        parts.append(
            f'<p style="margin:12px 0 0;font-size:14px;color:#555;line-height:1.7;">'
            f'<strong>聊两句</strong> {_esc(ask)}</p>'
        )

    if include_footer:
        parts.append(_footer_html(edition, footer_cdn=footer_cdn))
    return _wrap_article_html("".join(parts))


def digest_stories(parsed):
    for section in parsed["sections"]:
        topic = editorial.topic_label(section["label"])
        if topic == "AI":
            topic = "AI综合"
        if topic in editorial.TOPICS:
            for item in section["items"]:
                yield {**item, "topic": topic,
                       "text": item["what"] or item["summary"]}


def build_oa_articles(
    md: str,
    *,
    published_map: dict[str, str] | None = None,
    cdn_by_url: dict[str, str] | None = None,
    edition: str = "morning",
    footer_cdn: str = "",
    stories: list[dict] | None = None,
) -> list[dict]:
    parsed = parse_digest_sections(md)
    selected = list(editorial.unique_stories(digest_stories(parsed) if stories is None else stories))
    articles = []
    for index, topic in enumerate(editorial.TOPICS, 1):
        items = [item for item in selected if item["topic"] == topic][:3]
        if not items:
            continue
        first = items[0]
        title = _feed_title(first)
        articles.append({
            "title": title,
            "digest": _item_digest(first),
            "content": render_section_html(
                sec_label=topic, sec_index=index, items=items, date_tag=parsed["date_tag"],
                published_map=published_map or {}, cdn_by_url=cdn_by_url or {},
                deep_first=index == 1, edition=edition, footer_cdn=footer_cdn,
            ),
            "first_url": first["url"],
            "candidate_urls": [first["url"]],
            "cover_hook": title,
            "search_queries": _english_search_queries(first),
            "label": topic,
            "items": items,
        })
    return articles


def _wx_json_post(url: str, token: str, payload: dict, timeout: int = 90) -> dict:
    """POST JSON to WeChat CGI as UTF-8 bytes."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    r = requests.post(
        url,
        params={"access_token": token},
        data=body,
        headers={"Content-Type": "application/json"},
        timeout=timeout,
    )
    return _wx_json(r)


class DraftRejected(RuntimeError):
    """WeChat confirmed it did not accept the draft."""


def draft_add_multi(token: str, articles_payload: list[dict]) -> str:
    data = _wx_json_post(f"{API}/draft/add", token, {"articles": articles_payload}, timeout=90)
    mid = data.get("media_id")
    if not mid:
        if data.get("errcode"):
            raise DraftRejected(f"创建草稿失败: {data}")
        raise RuntimeError(f"草稿提交结果未知: {data}")
    return mid


def draft_add_one(token: str, article: dict) -> str:
    """Create a single-article draft (required for menu / keyword binding)."""
    return draft_add_multi(token, [article])


def draft_delete(token: str, media_id: str) -> dict:
    return _wx_json_post(f"{API}/draft/delete", token, {"media_id": media_id}, timeout=30)


def freepublish(token: str, media_id: str) -> dict:
    return _wx_json_post(f"{API}/freepublish/submit", token, {"media_id": media_id}, timeout=60)


def _resolve_rel_thumb(url: str, thumb_map: dict[str, str]) -> str | None:
    if not url:
        return None
    rel = thumb_map.get(url)
    if rel:
        return rel
    nu = norm_url(url)
    for k, v in thumb_map.items():
        if norm_url(k) == nu:
            return v
    return None


def _thumb_path_for_query(query: str) -> Path | None:
    """Search related hot-topic images (Bing); never use domain brand art."""
    q = (query or "").strip()
    if len(q) < 2:
        return None
    sys.path.insert(0, str(SCRIPTS))
    from fetch_thumbs import fetch_image_by_query  # noqa: WPS433

    rel = fetch_image_by_query(q, DIGESTS / "assets" / "thumbs")
    if not rel:
        return None
    return to_wechat_image(DIGESTS / rel)


def _thumb_for_section(
    token: str,
    art: dict,
    thumb_map: dict[str, str],
    *,
    used_images: set[bytes],
    edition: str = "morning",
) -> str:
    """Prefer unique related news photos; keep searching more queries if needed.

    Domain brand covers are intentionally NOT used as OA thumbs.
    """
    del edition  # reserved for future slot-aware search
    candidates = list(art.get("candidate_urls") or [])
    first = art.get("first_url") or ""
    if first and first not in candidates:
        candidates.insert(0, first)

    def _try_upload(path: Path | None) -> str | None:
        if not path:
            return None
        try:
            key = hashlib.sha256(path.read_bytes()).digest()
            if key in used_images:
                return None
            mid = upload_permanent_image(token, path)
            used_images.add(key)
            return mid
        except Exception:
            return None

    # 优先用该篇自己的完整新闻标题查图，再尝试英文关键词。
    queries: list[str] = []
    for q in [art.get("cover_hook") or ""] + list(art.get("search_queries") or []):
        q = (q or "").strip()
        q = re.sub(r"[｜|].*$", "", q).strip()
        if not q or q in _DOMAIN_SHORT.values() or q in _SECTION_COVER_STYLE:
            continue
        if len(q) < 4:
            continue
        if q not in queries:
            queries.append(q)
    for q in queries:
        mid = _try_upload(_thumb_path_for_query(q))
        if mid:
            return mid
        q2 = re.sub(r"[，、：:].*$", "", q).strip()
        if q2 and q2 != q and len(q2) >= 4:
            mid = _try_upload(_thumb_path_for_query(q2))
            if mid:
                return mid

    # 2) article URL thumbs (after outbound/Bing refresh in ensure_thumbs_for_md)
    for u in candidates:
        rel = _resolve_rel_thumb(u, thumb_map)
        if not rel:
            continue
        mid = _try_upload(to_wechat_image(DIGESTS / rel))
        if mid:
            return mid

    # Absolute last fallback: solid navy (better than wrong domain art)
    return upload_permanent_image(token, ensure_cover())


def publish_digest(
    date_str: str, mode: str = "draft", *, edition: str = "morning"
) -> dict:
    with editorial.publication_lock(DIGESTS):
        return _publish_digest(date_str, mode, edition)


def _publish_digest(date_str: str, mode: str, edition: str) -> dict:
    md_path = find_md(date_str, edition=edition)
    md_text = normalize_digest_md(md_path.read_text(encoding="utf-8"))
    record = editorial.manifest(DIGESTS, date_str, edition)
    if record.exists():
        return {"article_count": 0, "publish_note": "本期已有投递记录，已跳过重复投递。"}
    history = editorial.load_history(DIGESTS, date_str)
    stories = editorial.review(digest_stories(parse_digest_sections(md_text)), history)
    if not stories:
        return {"article_count": 0, "publish_note": "查重后没有符合三栏范围的新题，本期跳过。"}

    token = get_token(*load_creds())
    published_map = load_published_map(date_str, edition=edition)
    used_markdown = "\n".join(f"- [{item['title']}]({item['url']})" for item in stories)
    thumb_map = ensure_thumbs_for_md(used_markdown)
    cdn_by_url: dict[str, str] = {}
    img_ok = 0
    for u in collect_md_urls(used_markdown):
        cdn = resolve_thumb_cdn(token, u, thumb_map)
        if cdn:
            cdn_by_url[u] = cdn
            cdn_by_url[norm_url(u)] = cdn
            img_ok += 1

    footer_cdn = ensure_oa_footer_cdn(token) if OA_FOOTER_IMG.exists() else ""
    arts = build_oa_articles(
        md_text, published_map=published_map, cdn_by_url=cdn_by_url,
        edition=edition, footer_cdn=footer_cdn, stories=stories,
    )
    used_images: set[bytes] = set()
    cover_sources: list[str] = []

    wx_articles = []
    for art in arts:
        mid = _thumb_for_section(
            token, art, thumb_map, used_images=used_images, edition=edition
        )
        cover_sources.append(art.get("label") or "")
        wx_articles.append(
            {
                "article_type": "news",
                "title": art["title"],
                "author": "AI Digest",
                "digest": art["digest"],
                "content": art["content"],
                "thumb_media_id": mid,
                "need_open_comment": 0,
                "only_fans_can_comment": 0,
            }
        )

    sent_stories = [
        {key: item[key] for key in ("url", "title", "event")}
        for art in arts for item in art["items"]
    ]
    editorial.write_json(record, sent_stories)
    try:
        media_id = draft_add_multi(token, wx_articles)
    except DraftRejected:
        record.unlink()
        raise
    result = {
        "date": date_str,
        "titles": [a["title"] for a in arts],
        "sections": [a["label"] for a in arts],
        "article_count": len(arts),
        "media_id": media_id,
        "mode": mode,
        "md": str(md_path),
        "images_uploaded": img_ok,
        "images_total": len(collect_md_urls(used_markdown)),
        "content_lens": [len(a["content"]) for a in arts],
        "cover_sections": cover_sources,
        "unique_covers": len(used_images),
    }
    if mode == "publish":
        pub = freepublish(token, media_id)
        result["publish"] = pub
        if pub.get("errcode", 0) not in (0, None):
            result["publish_note"] = (
                "自动发布失败（个人号/未认证常见）。草稿已写入，请到公众平台草稿箱手动点发布。"
            )
    else:
        result["publish_note"] = (
            f"已写入草稿箱（共 {len(arts)} 篇，每领域一篇）。"
            "打开 https://mp.weixin.qq.com → 草稿箱 → 发表。"
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="推送简报到微信公众号")
    parser.add_argument("--date", default="", help="YYYY-MM-DD，默认今天(上海)")
    parser.add_argument(
        "--edition",
        choices=("morning", "evening"),
        default="morning",
        help="morning=早报(默认); evening=晚报",
    )
    parser.add_argument(
        "--mode",
        choices=("draft", "publish"),
        default="draft",
        help="draft=仅草稿(默认，个人号可用); publish=尝试正式发布(需认证)",
    )
    args = parser.parse_args()
    if args.date:
        date_str = args.date
    else:
        import pytz
        from datetime import datetime

        date_str = datetime.now(pytz.timezone("Asia/Shanghai")).strftime("%Y-%m-%d")

    try:
        result = publish_digest(date_str, mode=args.mode, edition=args.edition)
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    note = result.get("publish_note")
    if note:
        print(note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
