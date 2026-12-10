# 过往简历总结器（resume-contract）

![过往简历总结器 banner](docs/assets/banner.jpg)

> **给国内校招 / 社招初次跳槽准备的定向简历引擎：**
> 丢进去你以前攒的那几份 PDF 简历，自动总结你的排版样式特征，回答 10 个追问把干瘪的经历库挖深补全，再划好“绝对不能瞎写”的红线，按目标 JD 快速出单页 A4 简历——**顺便用代码卡死字号、黑白灰度和每一行的排版长度，彻底治好 AI 改简历的“多出两字换一行”强迫症。**

[中文说明（先看这个）](#为什么做这个东西) · [English Summary](#english-summary)

---

## 为什么做这个东西？

如果你正在国内找**校招**，或者工作一两年准备**第一次跳槽**，大概每天都在 BOSS 直聘 / 官网之间经历这些血压飙升的瞬间：

1. **一岗一改改到麻木**：投品牌、投 GTM、投用研、投运营，每次都要手动复制 Word/Markdown 改重点，改着改着不知道哪版才是最新的。
2. **AI 帮你改完，排版直接炸了**：原本漂漂亮亮的一页 A4，大模型热心帮你扩写完变成 **1.15 页**；或者某段话换行后，最后一行孤零零挂着**「与复盘。」**三个字，看着极其难受。
3. **AI 喜欢瞎编，还会把旧数据翻出来**：你上个月明明更新了最新项目数据，结果 AI 顺手又把半年前的老口径抄回去了，甚至替你吹出“行业第一”“精通全栈”这种面试一问就露馅的词。
4. **不想套花里胡哨的“硅谷模板”**：国内大厂 HR 和业务面试官每天刷几百份简历，**干净、克制、黑白单页 A4、一眼扫清重点**才是最稳的，根本不需要五颜六色的进度条和双栏卡片。

所以做了 **`过往简历总结器`（`resume-contract`）**——把改简历这件事从“跟大模型抽盲盒”，变成**有规矩、能验收、可复用**的自动化流水线：

- **① 先总结你自己的排版样式（`extract-style`）**：上传你之前做过的几份 PDF 简历，程序直接量出你习惯的页边距、字号层级、分隔线颜色和板块顺序，生成一份属于你自己的排版合同 `style-contract.yaml`（当然也自带一套实战打磨好的“国内大厂纯黑白单页 A4”默认模板）。
- **② 合并事实库 + 回答 10 个问题丰富经历（`extract-facts` + `interview`）**：先把你历史不同版本的简历合并成 `fact-bank.md`（同一个经历数字变了，**默认以最新那份为准**，旧数字顺手丢进黑名单 `banned_terms`）；如果以前写的太干瘪，跑一遍 `interview`，程序会针对性追问 **10 个问题**（缺啥指标/分母口径、哪些是你独立主导的、有哪些被一页纸删掉的好经历、有哪些工具与 AI 实践等），把你的回答直接补进事实库！
- **③ 按 JD 改稿 + 代码级“监工”打回重写（`tailor` / `build`）**：接入 OpenAI 兼容接口（或直接配合 Claude Code / Antigravity / Codex 用 [SKILL.md](skills/resume-contract/SKILL.md) 跑），每次导出 PDF 后，脚本会拿显微镜逐字验收：
  - 超出 1 页？**打回重写！**
  - 某行结尾只剩几个字（实测字形宽度 `< 55%`）？**打回重写！**（而且防作弊：不靠塞空格糊弄，逼它精炼句子或补真实细节）
  - 混进了禁用词、旧数字、或者实习经历折成了两行？**打回重写！**
  - 偷偷带了彩色、字体没嵌入、或者复制粘贴出来中文乱码/错序？**打回重写！**
  - 直到所有红线全部过关（`errors: []`），同时生成高清渲染图 `qa/render-1.png` 让你扫一眼就能直接投递。

---

## 和 GitHub 上其他热门简历工具有啥不一样？

做之前专门查了一圈重，尽量不重复造轮子：

| 已有热门项目 | 它们主要解决什么 | `resume-contract` 的不一样 |
|---|---|---|
| **Reactive Resume** | 在线拖拽画简历，像 Canva 一样做页面 | 不用每次对着 UI 手动拖，纯文本 + 规则驱动，专攻多 JD 批量定向 |
| **RenderCV** | 写 YAML 编译成英文学术/工程风 LaTeX/Typst | 能直接从你过往 PDF 反推样式合同，更贴合中文单页排版和“逐行过半”审美 |
| **Resume-Matcher / TailorCV** | 帮简历凑 ATS 关键词、让 LLM 改写 | 不靠嘴上嘱咐“别乱编”，而是用代码硬卡**必含词/禁用词/字形行宽/纯黑白** |
| **da-luce/cvlint** | 给 LaTeX 简历做基础拼写和元数据检查 | 不只是检查，而是把报错 JSON 喂回大模型**自动修稿循环**，修到全绿才交付 |

---

## 整体怎么跑的？

![resume-contract pipeline](docs/assets/pipeline.jpg)

```mermaid
flowchart LR
  A["你以前的几份 PDF 简历"] --> B["extract-style 总结排版习惯"]
  A --> C["extract-facts 合并事实库（新压旧）"]
  B --> D["style-contract.yaml（排版合同）"]
  C --> E["fact-bank.md + rules.yaml（事实与红线）"]
  E --> Q["interview 回答 10 个问题丰富经历"]
  Q --> E
  F["想投的目标 JD"] --> G["tailor / AI Agent 定向写稿"]
  D --> G
  E --> G
  G --> H["build.mjs（Chromium 无头出 A4 PDF）"]
  H --> I["verify_pdf.py（字形+像素硬验收）"]
  I -- "有短尾行 / 超页 / 踩禁用词" --> G
  I -- "全部通过 errors == []" --> J["最终可投递 PDF + 预览图"]
```

---

## 5 分钟上手

### 1. 装环境
需要 **Python 3.10+** 和 **Node.js 18+**（用来跑 Playwright 无头浏览器精准导出 PDF）：

```bash
pip install -r requirements.txt
npm install
```
> 如果你电脑里别的地方已经装过 Playwright，不用重复下 Chromium，直接设置环境变量 `PLAYWRIGHT_PATH=/你的/node_modules/playwright` 就行。

### 2. 先跑一遍自带的离线 Demo（不用 API Key）
项目里放了一份完全虚构的示范简历，先跑通看看效果：

```bash
python src/cli.py build \
  --md examples/demo-supply-chain-ops/resume.md \
  --rules examples/demo-supply-chain-ops/rules.yaml \
  --style templates/strict-bw-single-page/style-contract.yaml \
  --out output/demo-supply-chain-ops.pdf
```
跑完后去 `output/` 看看生成的 PDF，顺便打开 `output/qa/validation.json` 和 `output/qa/render-1.png`，感受一下“逐行字形宽度验收”长什么样。

### 3. 导入你自己的历史简历
把你以前做过的几份简历丢进 `profiles/me/uploads/`（放心，`profiles/`、`output/`、`.env` 全都在 `.gitignore` 里，不会不小心传到 GitHub）：

```bash
# 第一步：从历史 PDF 里提取你的排版特征
python src/cli.py extract-style \
  --pdfs profiles/me/uploads/*.pdf \
  --out-dir profiles/me \
  --name my-style

# 第二步：按时间顺序合并事实库（最新简历自动覆盖旧口径，旧数字记入黑名单）
python src/cli.py extract-facts \
  --inputs profiles/me/uploads/* \
  --out-dir profiles/me \
  --rules profiles/me/rules.yaml

# 第三步（强烈推荐）：回答 10 个问题，把干瘪的经历库挖深补全
python src/cli.py interview \
  --fact-bank profiles/me/fact-bank.md \
  --target-role "你想投的目标方向（如：品牌营销 / 供应链计划）"
# （如果配了 OPENAI_API_KEY，加个 --use-llm 会按你的简历内容定制 10 道追问并自动融合）
```
跑完打开 `profiles/me/style-contract.yaml` 和 `profiles/me/rules.yaml`，按自己喜好改一下：
- 哪些词**绝对不能出现**（`banned_terms`，比如老数据、保密词、“精通”“行业第一”）；
- 哪些核心信息**必须出现**（`required_terms`，比如姓名、学校、核心战绩、作品集链接）；
- 每行正文至少要占多少宽度（`min_body_line_ratio`，默认 `0.55`，也就是每行过半，消灭尴尬短尾行）；
- 实习经历是不是强制单行、小标题是不是限制 6 个字以内且不许用“与/和/或”糊弄。

### 4. 喂 JD 一键出稿（两种玩法）

- **玩法 A：接 OpenAI 兼容 API 全自动跑（支持 OpenAI / DeepSeek / OpenRouter / Ollama）**
  复制 `.env.example` 为 `.env` 或直接导出 `OPENAI_API_KEY`（可选 `OPENAI_BASE_URL` / `OPENAI_MODEL`）：
  ```bash
  python src/cli.py tailor \
    --fact-bank profiles/me/fact-bank.md \
    --jd path/to/target-jd.md \
    --style profiles/me/style-contract.yaml \
    --rules profiles/me/rules.yaml \
    --out output/目标公司-目标岗位.pdf \
    --max-retries 3
  ```
  如果第一版没过硬验收，它会自动把报错喂回模型局部微调，最多重试 3 轮直到全绿。

- **玩法 B：直接交给手头的 AI 编程助手（Antigravity / Claude Code / Codex）**
  把仓库里的 [`skills/resume-contract/SKILL.md`](skills/resume-contract/SKILL.md) 喂给你的 Agent，然后直接丢给它 JD 截图或文字，它会按流程自己查公司背景、写稿、跑 `build` + `verify` 修到全过、再看渲染图确认无误后交给你。

---

## `verify_pdf.py` 到底帮你把了哪些关？

- **单页不溢出**：严控 `max_pages`（默认 1 页）、A4 尺寸、上下安全边距无裁切。
- **消灭短尾行（核心强迫症福音）**：用 `pdfplumber` 测每一行真实可见字符的物理横向跨度，要求正文每一行（包括折行尾行）实测宽度 `≥ 55%`。
- **真·黑白灰**：同时检查 PDF 矢量文字/分隔线和渲染成 PNG 后的每一个像素点，杜绝不知哪冒出来的藏蓝/灰蓝标题。
- **ATS 复制不乱码**：检查字体全部内嵌、超链接可点击，且 PDF 提取出的中文字符顺序与 Markdown 源稿 100% 一致。
- **内容与结构红线**：必含词、禁用词、板块先后顺序、小标题字数上限与禁连词、教育背景严格两行、指定实习段严格单行。

---

## 目录一览

```text
resume-contract/
├── src/
│   ├── cli.py                   # 统一命令行入口 (extract-style / extract-facts / interview / tailor / build / verify)
│   ├── llm/openai_client.py     # 轻量 OpenAI 兼容接口客户端
│   ├── profiler/
│   │   ├── extract_style.py     # 历史 PDF 排版 DNA 逆向提取器
│   │   ├── extract_facts.py     # 历史经历合并器（最新口径覆盖旧版）
│   │   └── interview.py         # 10 问访谈经历丰富模块
│   ├── matcher/tailor.py        # JD 定向匹配 + 自愈修稿闭环
│   ├── renderer/build.mjs       # 配置驱动 Markdown -> HTML -> Playwright A4 PDF
│   └── validator/verify_pdf.py  # 字形级 + 像素级硬验收脚本
├── skills/resume-contract/
│   └── SKILL.md                 # 面向 AI Coding Agent 的标准工作流 Skill
├── templates/strict-bw-single-page/
│   ├── style-contract.yaml      # 默认黑白单页 A4 排版合同
│   └── rules.yaml               # 默认事实红线与排版验收规则
├── examples/demo-supply-chain-ops/
│   ├── resume.md                # 可直接运行的虚构示范简历（工业工程/供应链方向）
│   └── rules.yaml
├── tests/test_pipeline.py       # 事实合并与自愈闭环离线测试
├── .env.example
├── .gitignore                   # 自动忽略 .env、profiles/、output/、**/qa/，保护个人隐私
└── LICENSE                      # MIT
```

---

## English Summary

**`resume-contract`** is a contract-driven tailored resume engine designed for precision job applications:

- **`extract-style`**: Reverse-engineers margins, font hierarchy, dividers, grayscale palette, bullet indent, and section order from your past PDF resumes into `style-contract.yaml`.
- **`extract-facts`**: Merges chronological resumes into `fact-bank.md` with a **latest-overrides-older** policy, logging superseded metrics into `rules.yaml` (`banned_terms`).
- **`tailor` / `build` / `verify`**: Renders deterministic A4 PDFs via Playwright and enforces glyph-level QA (`min_body_line_ratio >= 0.55`, embedded fonts, vector & pixel grayscale, CJK text-order fidelity, required/banned terms), automatically feeding structured `qa/validation.json` errors back to any OpenAI-compatible LLM (or coding agent via [`SKILL.md`](skills/resume-contract/SKILL.md)) until `errors == []`.
