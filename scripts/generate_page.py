#!/usr/bin/env python3
"""Render digests using NEWSROOM template layout (uiuxlabz/news-portal-html-template)."""

from __future__ import annotations

import html as html_lib
import json
import re
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).parent.parent
CONFIG_PATH = Path(__file__).with_name("config.json")
DATE_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")

from fetch_thumbs import attach_thumbs  # noqa: E402


def esc(s: str) -> str:
    return html_lib.escape(s or "")


def thumb_tag(it: dict, cls: str = "digest-story__img") -> str:
    t = it.get("thumb") or ""
    if t:
        return f'<img class="{cls}" src="{esc(t)}" alt="" loading="lazy"/>'
    return f'<div class="{cls} {cls}--ph" aria-hidden="true"></div>'


def load_config() -> dict:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def list_digest_files(digests_dir: Path) -> List[Tuple[str, Path]]:
    items: List[Tuple[str, Path]] = []
    for path in digests_dir.glob("*.md"):
        match = DATE_PATTERN.match(path.name)
        if not match:
            continue
        items.append((match.group(1), path))
    return items


def _parse_item_body(body: str) -> dict:
    """Extract 发生了什么 / 意味着什么 / 认知点 / 怎么看 / 看点 / plain dek."""
    what = so_what = insight = cognition = takeaway = ""
    plain: list[str] = []
    for raw in body.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("> **今日主线**") or s.startswith(">**今日主线**"):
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
    dek_parts = []
    if what:
        dek_parts.append(what)
    if so_what:
        dek_parts.append(f"意味着什么：{so_what}")
    if cognition:
        dek_parts.append(f"认知点：{cognition}")
    if takeaway:
        dek_parts.append(f"怎么看：{takeaway}")
    if plain:
        dek_parts.append(" ".join(plain))
    return {
        "what": what,
        "so_what": so_what,
        "insight": insight,
        "cognition": cognition,
        "takeaway": takeaway,
        "dek": re.sub(r"\s+", " ", " ".join(dek_parts)).strip(),
    }


def parse_digest_md(md_text: str) -> dict:
    """Parse new early-brief structure: 主线 / 头条 / 速览 / 领域 / 金句 / 互动."""
    lines = md_text.replace("\r\n", "\n").split("\n")
    title = ""
    tagline = ""
    lead = ""
    sections: list[dict] = []
    quote = ""
    ask = ""
    i = 0
    while i < len(lines) and not lines[i].startswith("# "):
        i += 1
    if i < len(lines):
        title = lines[i][2:].strip()
        i += 1

    lead_parts: list[str] = []
    while i < len(lines) and not lines[i].startswith("## "):
        s = lines[i].strip()
        if s.startswith(">"):
            t = s.lstrip("> ").strip()
            t = re.sub(r"^\*\*今日主线\*\*[：:]\s*", "", t)
            if t:
                tagline = t
        elif s:
            lead_parts.append(s)
        i += 1
    lead = " ".join(lead_parts)

    while i < len(lines):
        if not lines[i].startswith("## "):
            i += 1
            continue
        sec_title = re.sub(r"^\d+\.\s*", "", lines[i][3:].strip())
        i += 1
        if sec_title in ("今日一句", "聊两句"):
            buf: list[str] = []
            while i < len(lines) and not lines[i].startswith("## "):
                s = lines[i].strip()
                if s:
                    buf.append(s.lstrip("> ").strip())
                i += 1
            text = " ".join(buf).strip()
            if sec_title == "今日一句":
                quote = text
            else:
                ask = text
            continue

        items: list[dict] = []
        while i < len(lines) and not lines[i].startswith("## "):
            if lines[i].startswith("- "):
                head = lines[i][2:]
                i += 1
                body_lines: list[str] = []
                while i < len(lines) and lines[i] and not lines[i].startswith(
                    ("- ", "## ", "# ")
                ):
                    body_lines.append(lines[i])
                    i += 1
                m = re.match(
                    r"\[([^\]]+)\]\(([^)]+)\)\s*(?:\(([^)]*)\))?\s*(.*)$",
                    head.strip(),
                    re.DOTALL,
                )
                if m:
                    extra = _parse_item_body("\n".join(body_lines))
                    if (m.group(4) or "").strip() and not extra["dek"]:
                        extra["dek"] = re.sub(r"\s+", " ", m.group(4).strip())
                    items.append(
                        {
                            "title": m.group(1).strip(),
                            "url": m.group(2).strip(),
                            "source": (m.group(3) or "").strip(),
                            **extra,
                        }
                    )
            else:
                i += 1
        sections.append({"title": sec_title, "items": items})

    return {
        "title": title,
        "tagline": tagline,
        "lead": lead,
        "quote": quote,
        "ask": ask,
        "sections": sections,
    }


def shell_header(css_href: str, active: str, date_label: str) -> str:
    navs = [
        ("index", "../index.html", "首页"),
        ("must", "#sec-1", "头条"),
        ("hot", "#sec-3", "综合热点"),
        ("fin", "#sec-4", "金融"),
        ("ai", "#sec-5", "AI"),
        ("creator", "#sec-5", "自媒体"),
        ("crypto", "#sec-6", "加密/Web3"),
    ]
    links = []
    for key, href, label in navs:
        cls = "nav__link active" if key == active else "nav__link"
        links.append(f'<li><a href="{href}" class="{cls}">{label}</a></li>')
    return f"""
  <div class="ticker" aria-label="今日头条滚动">
    <div class="ticker__label">Briefing</div>
    <div class="ticker__track" id="ticker-track"></div>
  </div>
  <header class="header">
    <div class="container">
      <div class="header__top">
        <span class="header__date">{esc(date_label)}</span>
        <div class="header__top-right">
          <a href="../index.html" class="text-blue fw-bold" style="font-size:var(--fs-xs)">Archive</a>
        </div>
      </div>
      <div class="header__main">
        <a href="../index.html" class="header__logo">
          <div>
            <span class="header__logo-text">SIGNAL</span>
            <span class="header__logo-tagline">每日热点简报 · NEWSROOM layout</span>
          </div>
        </a>
      </div>
    </div>
    <nav class="nav" aria-label="Main navigation">
      <div class="container">
        <ul class="nav__list">
          {''.join(links)}
          <span class="nav__spacer"></span>
          <li><a href="../index.html" class="nav__cta">全部日期</a></li>
        </ul>
      </div>
    </nav>
  </header>
"""


def render_page(date_str: str, data: dict) -> str:
    lead = data.get("lead") or ""
    tagline = data.get("tagline") or ""
    quote = data.get("quote") or ""
    ask = data.get("ask") or ""
    sections = data.get("sections") or []
    by_title = {s["title"]: s for s in sections}
    headline_sec = by_title.get("头条")
    speed_sec = by_title.get("今日速览") or by_title.get("今日必读")
    featured = (
        (headline_sec or {}).get("items") or [{}]
    )[0] or {"title": "每日热点简报", "url": "", "dek": lead, "source": ""}
    if not featured.get("title"):
        featured = {"title": "每日热点简报", "url": "", "dek": lead, "source": ""}
    side = ((speed_sec or {}).get("items") or [])[:4]

    ticker_titles = [it["title"] for sec in sections for it in sec.get("items", [])][:8]
    if tagline:
        ticker_titles = [tagline] + ticker_titles[:7]
    elif not ticker_titles and lead:
        ticker_titles = [lead[:40]]

    side_html = []
    for it in side:
        href = esc(it["url"]) if it.get("url") else "#"
        side_html.append(
            f"""
            <a href="{href}" class="hero__side-item" target="_blank" rel="noopener">
              {thumb_tag(it, "hero__side-img")}
              <div class="hero__side-body">
                <span class="hero__side-cat">{esc(it.get('source') or '今日速览')}</span>
                <span class="hero__side-title">{esc(it['title'])}</span>
              </div>
            </a>"""
        )

    feat_href = esc(featured.get("url") or "#")
    feat_title = esc(featured.get("title") or "今日头条")
    feat_dek = esc(
        featured.get("so_what")
        or featured.get("what")
        or featured.get("dek")
        or lead
    )
    feat_bg = ""
    if featured.get("thumb"):
        feat_bg = (
            f'style="background-image:linear-gradient(to top,rgba(0,0,0,.82),rgba(0,0,0,.25)),'
            f'url(\'{esc(featured["thumb"])}\');background-size:cover;background-position:center"'
        )

    sections_html = []
    for idx, sec in enumerate(sections, 1):
        stories = []
        for n, it in enumerate(sec.get("items") or [], 1):
            href = esc(it["url"]) if it.get("url") else "#"
            body_bits = []
            if it.get("what"):
                body_bits.append(
                    f'<p class="digest-story__dek"><strong>发生了什么</strong> {esc(it["what"])}</p>'
                )
            if it.get("so_what"):
                body_bits.append(
                    f'<p class="digest-story__dek"><strong>意味着什么</strong> {esc(it["so_what"])}</p>'
                )
            cognition = it.get("cognition") or it.get("insight") or ""
            if cognition:
                body_bits.append(
                    f'<p class="digest-story__dek" style="color:var(--c-accent,#c45)">'
                    f'<strong>认知点</strong> {esc(cognition)}</p>'
                )
            if it.get("takeaway"):
                body_bits.append(
                    f'<p class="digest-story__dek" style="color:var(--c-accent,#c45)">'
                    f'<strong>怎么看</strong> {esc(it["takeaway"])}</p>'
                )
            if not body_bits and it.get("dek"):
                body_bits.append(f'<p class="digest-story__dek">{esc(it["dek"])}</p>')
            stories.append(
                f"""
                <article class="digest-story reveal">
                  {thumb_tag(it)}
                  <div class="digest-story__body">
                    <div class="digest-story__num">{n:02d}</div>
                    <div>
                      <a class="digest-story__title" href="{href}" target="_blank" rel="noopener">{esc(it['title'])}</a>
                      {f'<div class="digest-story__meta">{esc(it.get("source") or "")}</div>' if it.get("source") else ''}
                      {''.join(body_bits)}
                    </div>
                  </div>
                </article>"""
            )
        sections_html.append(
            f"""
            <section class="digest-section container" id="sec-{idx}">
              <div class="section-heading"><h2>{esc(sec['title'])}</h2></div>
              {''.join(stories) if stories else '<p class="digest-story__dek">（本板块无条目）</p>'}
            </section>"""
        )

    if quote or ask:
        sections_html.append(
            f"""
            <section class="digest-section container" id="sec-end">
              <div class="section-heading"><h2>收束</h2></div>
              {f'<blockquote style="margin:0 0 1rem;padding:1rem 1.2rem;border-left:4px solid #1a1a2e;background:#f5f7fa;font-size:1.05rem;">{esc(quote)}</blockquote>' if quote else ''}
              {f'<p style="color:var(--c-gray-d);">聊两句：{esc(ask)}</p>' if ask else ''}
            </section>"""
        )

    ticker_js = json.dumps(ticker_titles, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>SIGNAL · {esc(date_str)}</title>
  <meta name="description" content="{esc(lead[:120])}"/>
  <link rel="stylesheet" href="assets/css/newsroom.css"/>
</head>
<body>
{shell_header('assets/css/newsroom.css', 'must', date_str)}

  <div class="breadcrumb">
    <div class="container">
      <a href="../index.html">Home</a>
      <span>/</span>
      <span>{esc(date_str)}</span>
    </div>
  </div>

  <section class="hero reveal">
    <div class="container">
      <div class="hero__grid">
        <div class="digest-hero-panel" {feat_bg}>
          <div class="hero__featured-meta">
            <span class="label label--red">头条</span>
            <span class="label label--ghost">{esc(date_str)}</span>
          </div>
          <h1 class="hero__featured-title">{feat_title}</h1>
          <p class="hero__featured-excerpt">{feat_dek}</p>
          <a href="{feat_href}" class="hero__featured-link" target="_blank" rel="noopener">阅读原文 &rarr;</a>
        </div>
        <aside class="hero__sidebar">
          <h2 class="hero__sidebar-title">今日速览</h2>
          {''.join(side_html) if side_html else '<p class="text-gray">暂无速览</p>'}
        </aside>
      </div>
    </div>
  </section>

  {f'<section class="container reveal" style="padding:2rem 0 0"><p style="font-size:1.15rem;font-weight:700;color:#1a1a2e;margin:0 0 .75rem;max-width:48rem">{esc(tagline)}</p><p style="font-size:1.05rem;color:var(--c-gray-d);line-height:1.7;max-width:48rem;margin:0">{esc(lead)}</p></section>' if (tagline or lead) else ''}

  {''.join(sections_html)}

  <footer class="footer">
    <div class="container">
      <div class="footer__bottom" style="display:flex;justify-content:space-between;gap:1rem;flex-wrap:wrap;padding:2rem 0;border-top:1px solid var(--c-gray-m);margin-top:2rem">
        <div>SIGNAL BRIEFING · layout adapted from <a class="text-blue" href="https://github.com/uiuxlabz/news-portal-html-template" target="_blank" rel="noopener">NEWSROOM</a></div>
        <div><a href="../index.html">全部日期 →</a></div>
      </div>
    </div>
  </footer>

  <script>
    const titles = {ticker_js};
    const track = document.getElementById('ticker-track');
    if (track && titles.length) {{
      const items = titles.concat(titles).map(t => '<span class="ticker__item">' + t.replace(/</g,'&lt;') + '</span>').join('');
      track.innerHTML = items;
    }}
    const io = new IntersectionObserver((entries) => {{
      entries.forEach(e => {{ if (e.isIntersecting) e.target.classList.add('visible'); }});
    }}, {{threshold: 0.12}});
    document.querySelectorAll('.reveal').forEach(el => io.observe(el));
  </script>
</body>
</html>
"""


def main() -> None:
    config = load_config()
    digests_dir = PROJECT_ROOT / config["output"]["output_dir"]
    digests_dir.mkdir(parents=True, exist_ok=True)
    entries = sorted(list_digest_files(digests_dir), key=lambda x: x[0])
    latest_html: str | None = None

    thumbs_dir = digests_dir / "assets" / "thumbs"
    # Only enrich the latest few days with network fetches; older keep cache hits
    recent = set(date for date, _ in entries[-5:])

    for date_str, path in entries:
        data = parse_digest_md(path.read_text(encoding="utf-8"))
        if date_str in recent:
            mapping = attach_thumbs(data, thumbs_dir)
            print(f"缩略图 {date_str}: {len(mapping)}/{sum(len(s.get('items') or []) for s in data.get('sections') or [])}")
        else:
            # still attach from cache index if present
            attach_thumbs(data, thumbs_dir)
        page_html = render_page(date_str, data)
        out = digests_dir / f"{date_str}.html"
        out.write_text(page_html, encoding="utf-8")
        print(f"已生成详情页: {out}")
        latest_html = page_html

    if latest_html is not None:
        (digests_dir / "latest.html").write_text(latest_html, encoding="utf-8")
        print(f"已更新: {digests_dir / 'latest.html'}")

    for date_str, _ in entries:
        src = digests_dir / f"{date_str}.html"
        if src.exists():
            named = digests_dir / f"每日热点简报-{date_str}.html"
            named.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"已生成: {named}")


if __name__ == "__main__":
    main()
