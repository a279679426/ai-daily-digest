#!/usr/bin/env python3
"""Archive index using NEWSROOM template chrome (uiuxlabz/news-portal-html-template)."""

from __future__ import annotations

import html as html_lib
import json
import math
import re
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).parent.parent
CONFIG_PATH = Path(__file__).with_name("config.json")
DATE_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
PAGE_SIZE = 10


def esc(s: str) -> str:
    return html_lib.escape(s or "")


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
    items.sort(key=lambda x: x[0], reverse=True)
    return items


def page_filename(page: int) -> str:
    return "index.html" if page == 1 else f"page-{page}.html"


def first_lead(md_path: Path) -> str:
    text = md_path.read_text(encoding="utf-8")
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines) and not lines[i].startswith("# "):
        i += 1
    i += 1
    parts = []
    while i < len(lines) and not lines[i].startswith("## "):
        if lines[i].strip():
            parts.append(lines[i].strip())
        i += 1
    return " ".join(parts)[:160]


def build_page_links(current_page: int, total_pages: int) -> List[int | None]:
    if total_pages <= 7:
        return list(range(1, total_pages + 1))
    pages: List[int | None] = [1]
    if current_page > 4:
        pages.append(None)
    if current_page <= 4:
        start, end = 2, 4
    elif current_page >= total_pages - 3:
        start, end = total_pages - 3, total_pages - 1
    else:
        start, end = current_page - 1, current_page + 1
    pages.extend(range(start, end + 1))
    if current_page < total_pages - 3:
        pages.append(None)
    pages.append(total_pages)
    return pages


def build_pagination(current_page: int, total_pages: int) -> str:
    if total_pages <= 1:
        return ""
    prev_link = (
        f'<a href="{page_filename(current_page - 1)}" class="nav__cta" style="display:inline-block;margin-right:8px">上一页</a>'
        if current_page > 1
        else ""
    )
    next_link = (
        f'<a href="{page_filename(current_page + 1)}" class="nav__cta" style="display:inline-block">下一页</a>'
        if current_page < total_pages
        else ""
    )
    nums = []
    for page in build_page_links(current_page, total_pages):
        if page is None:
            nums.append('<span class="text-gray">…</span>')
            continue
        style = "font-weight:700;color:var(--c-blue)" if page == current_page else ""
        nums.append(f'<a href="{page_filename(page)}" style="padding:0 8px;{style}">{page}</a>')
    return f'<div style="display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap;padding:2rem 0">{prev_link}{"".join(nums)}{next_link}</div>'


def render_index(
    page_entries: List[Tuple[str, Path]],
    page: int,
    total_pages: int,
    latest: Tuple[str, Path] | None = None,
) -> str:
    latest_date, latest_path = latest if latest else (("", None))
    lead = first_lead(latest_path) if latest_path else "每日热点简报归档"

    archive_items = []
    # On page 1, skip duplicating the latest issue in the archive list
    source = page_entries[1:] if page == 1 and page_entries else page_entries
    for date_str, path in source:
        dek = first_lead(path)
        archive_items.append(
            f"""
            <a class="archive-item reveal" href="digests/{date_str}.html">
              <div>
                <div class="label label--blue" style="margin-bottom:8px">ISSUE</div>
                <div class="archive-item__title">每日热点简报 · {esc(date_str)}</div>
                <p class="text-gray" style="margin-top:8px;max-width:40rem">{esc(dek)}…</p>
              </div>
              <div class="archive-item__date">{esc(date_str)}</div>
            </a>"""
        )

    hero = ""
    if page == 1 and latest_date:
        hero = f"""
  <section class="hero reveal">
    <div class="container">
      <div class="hero__grid">
        <a class="digest-hero-panel" href="digests/{latest_date}.html" style="text-decoration:none;color:inherit">
          <div class="hero__featured-meta">
            <span class="label label--red">Latest</span>
            <span class="label label--ghost">{esc(latest_date)}</span>
          </div>
          <h1 class="hero__featured-title">每日热点简报</h1>
          <p class="hero__featured-excerpt">{esc(lead)}</p>
          <span class="hero__featured-link">打开今日简报 &rarr;</span>
        </a>
        <aside class="hero__sidebar">
          <h2 class="hero__sidebar-title">Sections</h2>
          <div class="hero__side-item"><div class="hero__side-body"><span class="hero__side-cat">01</span><span class="hero__side-title">今日必读</span></div></div>
          <div class="hero__side-item"><div class="hero__side-body"><span class="hero__side-cat">02</span><span class="hero__side-title">综合热点</span></div></div>
          <div class="hero__side-item"><div class="hero__side-body"><span class="hero__side-cat">03</span><span class="hero__side-title">金融 / AI</span></div></div>
          <div class="hero__side-item"><div class="hero__side-body"><span class="hero__side-cat">04</span><span class="hero__side-title">自媒体 / 加密</span></div></div>
        </aside>
      </div>
    </div>
  </section>
"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>SIGNAL BRIEFING · 每日热点简报</title>
  <link rel="stylesheet" href="digests/assets/css/newsroom.css"/>
</head>
<body>
  <div class="ticker" aria-label="Briefing">
    <div class="ticker__label">SIGNAL</div>
    <div class="ticker__track">
      <span class="ticker__item">综合热点</span>
      <span class="ticker__item">金融</span>
      <span class="ticker__item">AI</span>
      <span class="ticker__item">自媒体</span>
      <span class="ticker__item">加密 / Web3</span>
      <span class="ticker__item">综合热点</span>
      <span class="ticker__item">金融</span>
      <span class="ticker__item">AI</span>
      <span class="ticker__item">自媒体</span>
      <span class="ticker__item">加密 / Web3</span>
    </div>
  </div>
  <header class="header">
    <div class="container">
      <div class="header__top">
        <span class="header__date">Daily Hot Digest Archive</span>
        <div class="header__top-right"><span class="text-gray">NEWSROOM layout</span></div>
      </div>
      <div class="header__main">
        <a href="index.html" class="header__logo">
          <div>
            <span class="header__logo-text">SIGNAL</span>
            <span class="header__logo-tagline">Truth in Every Headline · 每日热点</span>
          </div>
        </a>
      </div>
    </div>
    <nav class="nav" aria-label="Main">
      <div class="container">
        <ul class="nav__list">
          <li><a href="index.html" class="nav__link active">首页</a></li>
          <li><a href="digests/{latest_date}.html" class="nav__link">今日</a></li>
          <span class="nav__spacer"></span>
          <li><a href="digests/{latest_date}.html" class="nav__cta">打开最新</a></li>
        </ul>
      </div>
    </nav>
  </header>

  {hero}

  <section class="container" style="padding:2rem 0 3rem">
    <div class="section-heading"><h2>Archive</h2></div>
    {''.join(archive_items) if archive_items else '<p class="text-gray">暂无简报</p>'}
    {build_pagination(page, total_pages)}
  </section>

  <footer class="footer">
    <div class="container">
      <div style="padding:1.5rem 0;border-top:1px solid var(--c-gray-m);font-size:var(--fs-sm);color:var(--c-gray-d);display:flex;justify-content:space-between;gap:1rem;flex-wrap:wrap">
        <div>SIGNAL · adapted from <a class="text-blue" href="https://github.com/uiuxlabz/news-portal-html-template" target="_blank" rel="noopener">NEWSROOM</a></div>
        <div>Agnes 管线自动生成</div>
      </div>
    </div>
  </footer>
  <script>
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
    entries = list_digest_files(digests_dir)
    total_pages = max(1, math.ceil(len(entries) / PAGE_SIZE) if entries else 1)
    latest = entries[0] if entries else None

    for page in range(1, total_pages + 1):
        start = (page - 1) * PAGE_SIZE
        page_entries = entries[start : start + PAGE_SIZE]
        html = render_index(page_entries, page, total_pages, latest=latest)
        out = PROJECT_ROOT / page_filename(page)
        out.write_text(html, encoding="utf-8")
        print(f"已生成首页列表: {out}")


if __name__ == "__main__":
    main()
