# AI Daily Digest

[简体中文](README.md) · **English** · [Inspect sample output](https://a279679426.github.io/en/ai-daily-digest.html#demo) · [Read the guide](https://a279679426.github.io/en/guide-ai-daily-digest.html)

## How do I turn RSS feeds into a Chinese AI newsletter and a WeChat draft?

Build Chinese morning and evening briefings from RSS, Hacker News and V2EX. Keep the Markdown, render a browsable archive or prepare a WeChat draft after review.

Python 3.11 produced an archive and two stories in separate sections from fictional Markdown. No WeChat draft was sent.

![Archive generated from the fictional sample](docs/preview.png)

## Render a sample issue

Use Python 3.11 or 3.12. Preview two fictional stories without a model key or WeChat account.

```sh
python -m pip install -r requirements.txt
python preview.py
```

Open `preview/index.html` and follow the entry for 2025-01-06. Edit `examples/sample.md` and rebuild to check headlines, sections and article layout.

## Generate a live edition

Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY` and `ANTHROPIC_BASE_URL`. Despite the variable names, the client uses an OpenAI-compatible Chat Completions endpoint. Set `llm.model`, feeds and time zone in [config.json](scripts/config.json).

```sh
python scripts/tech_digest.py --edition morning
python scripts/generate_page.py
python scripts/generate_html.py
```

Replace `morning` with `evening` for the evening edition.

## Usage notes

Live collection contacts external sources and model calls may incur charges. The archive indexes morning editions by date. WeChat delivery is a separate manual action after editorial and account checks.

## Files and resources

[examples/sample.md](examples/sample.md) · [preview.py](preview.py) · [scripts/config.json](scripts/config.json) · [scripts/tech_digest.py](scripts/tech_digest.py) · [scripts/publish_mp.py](scripts/publish_mp.py) · [Notices](NOTICE.md)
