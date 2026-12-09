# resume-contract

> **Extract your layout DNA from past resumes, enforce hard factual & typographic boundaries, and auto-heal every JD-tailored PDF at the glyph level.**

[English](#why-resume-contract) · [中文说明](#中文简介)

---

## Why `resume-contract`?

Most AI resume builders prompt an LLM to "rewrite your resume for this JD" and hope the output doesn't hallucinate metrics, break into 2 pages, leave ugly 3-character orphan tail lines, or drift away from your preferred aesthetic.

`resume-contract` treats resume tailoring as a **contract-verified engineering pipeline**:

1. **Reverse-Engineered Style Contract (`extract-style`)** — Upload 1–N past PDF resumes. Instead of forcing you into generic SaaS templates, `resume-contract` measures real margins, font hierarchy, divider geometry, color palette, bullet indent, and section order via `pdfplumber` + `pypdf` into an editable `style-contract.yaml`.
2. **Chronological Fact Governance (`extract-facts`)** — Merge multiple historical resumes into a single `fact-bank.md`. When numbers evolve across versions, the **latest resume always overrides older claims**, and superseded metrics are logged into `rules.yaml` (`banned_terms`) so the AI never regresses to outdated numbers.
3. **Self-Healing JD Tailoring (`tailor`)** — Target any JD via any OpenAI-compatible API (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`) or via AI Coding Agents ([SKILL.md](skills/resume-contract/SKILL.md)). Every rendered PDF goes through a **glyph-level hard QA gate (`verify_pdf.py`)**; any failure (`short_body_lines < 55%`, `overflowPx > 0`, `banned_terms`, `wrapped >1 line`) is fed back to the LLM for surgical repair until `errors == []`.

### How It Differs from Existing Open-Source Tools

| Project | Core Focus | Where `resume-contract` Is Different |
|---|---|---|
| **Reactive Resume** | Drag-and-drop Web GUI editor | Contract-driven CLI + Agent Skill; zero manual layout fiddling per JD |
| **RenderCV** | Static YAML → LaTeX/Typst compiler | Reverse-engineers `style-contract.yaml` from your own past PDFs & audits rendered glyph ratios |
| **Resume-Matcher / TailorCV / CVTailor** | ATS keyword matching & LLM rewriting | Machine-enforced `required_terms` / `banned_terms` + vector/pixel grayscale + orphan-line healing |
| **da-luce/cvlint** | Basic PDF metadata/spell linting | Full render + QA feedback loop (`validation.json`) for both humans and AI agents |

---

## Pipeline Architecture

```mermaid
flowchart LR
  A["Past PDF Resumes"] --> B["extract-style (pdfplumber + pypdf)"]
  A --> C["extract-facts (Latest Overrides Older)"]
  B --> D["style-contract.yaml"]
  C --> E["fact-bank.md + rules.yaml"]
  F["Target JD"] --> G["tailor / Agent Skill"]
  D --> G
  E --> G
  G --> H["build.mjs (Playwright A4 PDF)"]
  H --> I["verify_pdf.py (Glyph & Pixel QA)"]
  I -- "errors / short tail lines" --> G
  I -- "errors == []" --> J["Final PDF + qa/render-1.png"]
```

---

## Quickstart

### 1. Install Dependencies
- **Python 3.10+**
  ```bash
  pip install -r requirements.txt
  ```
- **Node.js 18+** (with Playwright Chromium)
  ```bash
  npm install
  ```
  *(If Playwright is already installed elsewhere, set `PLAYWRIGHT_PATH=/path/to/node_modules/playwright`.)*

### 2. Try the Offline Demo (No API Key Required)
```bash
python src/cli.py build \
  --md examples/demo-product-marketing/resume.md \
  --rules examples/demo-product-marketing/rules.yaml \
  --style templates/strict-bw-single-page/style-contract.yaml \
  --out output/demo-product-marketing.pdf
```
This builds `output/demo-product-marketing.pdf`, verifies every glyph line-width ratio (`>= 55%`), font embedding, grayscale compliance, and CJK copy-paste order, and writes `output/qa/validation.json` + `output/qa/render-1.png`.

### 3. Onboard Your Own Past Resumes
Put your historical resumes under `profiles/me/uploads/` (gitignored):
```bash
# 1) Reverse-engineer your layout DNA
python src/cli.py extract-style \
  --pdfs profiles/me/uploads/*.pdf \
  --out-dir profiles/me \
  --name my-style

# 2) Merge chronological facts (latest overrides older)
python src/cli.py extract-facts \
  --inputs profiles/me/uploads/* \
  --out-dir profiles/me \
  --rules profiles/me/rules.yaml
```
Review and customize `profiles/me/style-contract.yaml`, `profiles/me/rules.yaml` (`required_terms`, `banned_terms`, `section_order`, `min_body_line_ratio`), and `profiles/me/fact-bank.md`.

### 4. Tailor to a JD with OpenAI Self-Healing Loop
Copy `.env.example` to `.env` or export `OPENAI_API_KEY` (supports OpenAI, DeepSeek, OpenRouter, Ollama, or any OpenAI-compatible `/v1/chat/completions` endpoint):
```bash
python src/cli.py tailor \
  --fact-bank profiles/me/fact-bank.md \
  --jd path/to/target-jd.md \
  --style profiles/me/style-contract.yaml \
  --rules profiles/me/rules.yaml \
  --out output/target-company-role.pdf \
  --max-retries 3
```

### 5. Use with AI Coding Agents (Antigravity / Claude Code / Codex)
Load [`skills/resume-contract/SKILL.md`](skills/resume-contract/SKILL.md) as a skill so your agent automatically follows the extract → tailor → verify → visual-inspect workflow.

---

## What `verify_pdf.py` Enforces

- **Page & Clipping**: Exact page count (`max_pages`), A4/Letter dimensions, vertical clipping margins.
- **Glyph-Level Line Fill (`min_body_line_ratio >= 0.55`)**: Measures real rendered character bounding boxes per line (`width / usable_width`)—eliminating awkward orphan tail lines without cheating via spaces or `nowrap`.
- **Color & Print Fidelity**: Checks both vector objects (`chars`, `lines`) and rasterized PNG pixels (`R=G=B` within `grayscale_max_delta`) when `grayscale_only: true`.
- **Font & ATS Safety**: Verifies font embedding, expected font family, clickable hyperlinks, and 100% CJK character order match between source Markdown and PDF text extraction.
- **Fact & Micro-Copy Guardrails**: Enforces `required_terms`, `banned_terms`, section ordering, bold lead-in label length/conjunction limits, 2-line education entries, and single-line constraints on designated sections (e.g., internships).

---

## Repository Layout

```text
resume-contract/
├── src/
│   ├── cli.py                   # Unified CLI (extract-style, extract-facts, tailor, build, verify)
│   ├── llm/openai_client.py     # Minimal OpenAI-compatible client
│   ├── profiler/
│   │   ├── extract_style.py     # Historical PDF layout & typography DNA extractor
│   │   └── extract_facts.py     # Chronological fact merger (latest overrides older)
│   ├── matcher/tailor.py        # JD matcher + self-healing build/QA loop
│   ├── renderer/build.mjs       # Config-driven Markdown -> HTML -> Playwright PDF
│   └── validator/verify_pdf.py  # Glyph-level PDF QA validator
├── skills/resume-contract/
│   └── SKILL.md                 # Agent-native skill workflow
├── templates/strict-bw-single-page/
│   ├── style-contract.yaml      # Page, typography, spacing, grayscale contract
│   └── rules.yaml               # Fact guardrails, label rules, line-width rules
├── examples/demo-product-marketing/
│   ├── resume.md                # Fictional demo resume
│   └── rules.yaml
├── tests/test_pipeline.py       # Offline tests for fact merge & self-healing QA loop
├── .env.example
├── .gitignore                   # Ignores .env, profiles/, output/, **/qa/
└── LICENSE
```

---

## 中文简介

**`resume-contract`** 是一个以“**样式契约 + 口径边界 + 字形级硬验收**”为核心的定向简历生成引擎，解决 AI 改简历常见的三大痛点：**排版飘移、数据幻觉、难看的折行短尾行**。

1. **历史简历风格提取（`extract-style`）**：上传你过往的若干份 PDF 简历，程序用 `pdfplumber` 与 `pypdf` 实测页边距、字体层级、色板、分隔线、栏目顺序与缩进，自动生成 `style-contract.yaml`。
2. **多版本事实合并（`extract-facts`）**：按时间顺序合并历史经历，**默认以最新简历口径覆盖旧版数字**，并把旧口径列入 `banned_terms` 防止大模型回退写错。
3. **JD 定向生成与自愈闭环（`tailor` / `build`）**：支持接入任意 OpenAI 兼容接口或直接配合 [SKILL.md](skills/resume-contract/SKILL.md) 由编码 Agent 执笔；每次出 PDF 后自动运行 `verify_pdf.py`（检查页数、字体嵌入、黑白灰度、禁用词、中文字序、**所有正文行实际字形宽度 ≥ 55%**），不通过则把精确报错喂回模型局部重写，直到 `errors == []`。

> 隐私保护：`profiles/`、`output/`、`.env` 与 `qa/` 均已加入 `.gitignore`，个人历史简历与投递产物不会被提交至代码仓库。
