# 每日 AI 简报

**简体中文** · [English](README.en.md)

把 RSS、Hacker News 和 V2EX 的候选文章整理为中文早晚报。可保留 Markdown、生成 HTML 归档，或把审定稿送到公众号草稿箱。

![内置虚构新闻生成的归档首页](docs/preview.png)

## 生成一份示例简报

建议使用 Python 3.11 或 3.12。先用两条虚构新闻预览版面，这一步无需模型密钥或公众号。

```sh
python -m pip install -r requirements.txt
python preview.py
```

打开 `preview/index.html`，点进 2025-01-06 的详情页。修改 `examples/sample.md` 后重新生成，就能检查标题、分区和正文排版。

## 生成当天的简报

复制 `.env.example` 为本地 `.env`，填写 `ANTHROPIC_API_KEY` 和 `ANTHROPIC_BASE_URL`。客户端使用兼容 OpenAI 的 Chat Completions 接口。在 [配置文件](scripts/config.json) 中设置 `llm.model`、来源和时区。

```sh
python scripts/tech_digest.py --edition morning
python scripts/generate_page.py
python scripts/generate_html.py
```

生成晚报时将 `morning` 改为 `evening`。

## 使用说明

真实采集会访问外部服务，模型调用可能收费。归档页按日期收录早报。公众号投递是独立操作，只在核对内容及账号后手动运行。

## 相关文件

[examples/sample.md](examples/sample.md) · [preview.py](preview.py) · [scripts/config.json](scripts/config.json) · [scripts/tech_digest.py](scripts/tech_digest.py) · [scripts/publish_mp.py](scripts/publish_mp.py) · [组件与许可](NOTICE.md)
