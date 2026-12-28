# 每日 AI 简报生成器 / ai-daily-digest

简体中文 · [English](README.en.md)

**汇集 RSS、Hacker News 和 V2EX 的候选文章，生成中文简报、HTML 归档和可选的公众号草稿。**

Generate Chinese AI briefings from selected feeds, with an HTML archive and optional WeChat drafts.

内容团队可以用示例新闻预览版式，再按自己的信息源和模型配置采集、编辑和投递流程。

## 快速开始

运行预览脚本、打开 \`preview/index.html\`，即可查看虚构新闻的归档页和详情页。

~~~sh
python -m pip install -r requirements.txt
python preview.py
~~~

## 项目入口

[preview.py](preview.py)

## 当前范围

交接版带虚构新闻预览。模型联调和真实公众号投递按原文档另行配置。

---

<!-- catalog-intro-end -->
## AI Daily Digest · 每日 AI 简报

从 RSS、Hacker News 和 V2EX 收集候选新闻，用大模型整理成中文早晚报，输出 Markdown 和 HTML。

Build Chinese AI briefings from multiple feeds, render an HTML archive and optionally prepare WeChat drafts.

想先看看一份简报长什么样？用内置的两条虚构新闻就能生成首页和详情页，不需要账号。

## 本地预览

```sh
python -m pip install -r requirements.txt
python preview.py
```

打开 `preview/index.html`。模板、输入和输出各自独立，可以修改 [示例文章](examples/sample.md) 再生成。Python 建议 3.11 或 3.12。

## 生成当天的简报

1. 将 `.env.example` 复制为本地 `.env`。填写 `ANTHROPIC_API_KEY` 和 `ANTHROPIC_BASE_URL`。变量名沿用旧配置，客户端调用兼容 OpenAI 的 Chat Completions 接口。
2. 编辑 [配置文件](scripts/config.json)，把 `llm.model` 换成可用模型，检查来源和时区。网络请求可能产生费用。
3. 依次执行下列命令。内容和引用请人工复核，页面生成可能会请求外部缩略图。

```sh
python scripts/tech_digest.py --edition morning
python scripts/generate_page.py
python scripts/generate_html.py
```

要生成晚报可将 morning 改为 evening。网页归档按标准日期文件名收录早报。可选的 `scripts/publish_mp.py` 会操作真实公众号，只有配置好账号并确认内容后再手动运行。默认模式为草稿。交接版不带定时任务、私人素材或自动工作流。

[来源说明](NOTICE.md)
