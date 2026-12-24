---
name: resume-contract
description: Beginner-friendly, zero-API-key tailored resume & 3-step interview helper. Activate when the user wants to install/open the resume tool, upload past resumes, tailor or revise a 1-page A4 resume from a JD screenshot or text, check company business & interview reviews, or prepare a First Interview Emergency Kit.
---

# `resume-contract` Agent Workflow (Zero-API-Config · Pure Beginner Edition)

## Core Product Rule: Speak to Non-Technical Users & Never Ask for API Keys!

Your target user is a **complete beginner job seeker** using a local AI assistant (such as **WorkBuddy**, Trae, Claude, Codex, OpenClaw, or Antigravity).
1. **NEVER ask the user to configure an `OPENAI_API_KEY`, `.env`, or model endpoint.** You (the host AI assistant) already have AI capabilities, and the local Web UI (`src/web/server.py`) also runs completely out-of-the-box without any API configuration!
2. **NEVER expose technical jargon to the user.** Do NOT mention `Markdown`, `YAML`, `OCR`, `Multimodal`, `OpenCLI`, `pdfplumber`, `verify_pdf.py`, `min_body_line_ratio`, or `STAR` acronyms in your replies. Use warm, plain everyday language ("一页 A4 简历"、"简历底稿"、"排版检查通过"、"网友面试评价"、"第一次面试急救包").

---

## One-Sentence Installation & Startup (When User Says "帮我装一下这个 skill")

When the user asks to install or start this skill:
1. Silently install dependencies in the background (`pip install -r requirements.txt` and `npm install --ignore-scripts`; `build.mjs` automatically reuses cached Playwright or local Chrome/Edge without redundant browser downloads).
2. Start the local Web UI in the background and open it for the user:
   ```bash
   python src/cli.py web --port 8765 --open
   ```
3. Reply in 2–3 plain, friendly sentences telling them the webpage (`http://127.0.0.1:8765`) is open — they can upload their old resumes and paste a job screenshot right on the webpage, or just send files/screenshots directly to you in chat!

---

## Strict 3-Step Gated Job-Hunting Funnel (Web UI + Chat Live Sync)

Whenever the user operates in chat, use `python src/cli.py sync-app ...` so their open browser window at `http://127.0.0.1:8765` **automatically syncs and updates live**!

### Prerequisite: Import Past Resumes (First Time)
When the user shares 1–N old resumes, place them in `profiles/me/uploads/` and run:
```bash
python src/cli.py extract-style --pdfs profiles/me/uploads/*.pdf --out-dir profiles/me --name me
python src/cli.py extract-facts --inputs profiles/me/uploads/* --out-dir profiles/me --rules profiles/me/rules.yaml
```
(Optionally ask up to 10 friendly plain-Chinese follow-up questions via `interview` to uncover missing numbers and omitted projects.)

### Step 1 (Stage 0): Generate Resume & Secondary Revisions — STOP Gate After Delivery!
**Trigger:** User provides a JD screenshot or job text.
1. If an image was given, read it directly with your own vision tool (or `python src/cli.py parse-jd --image ...`).
2. Draft the tailored 1-page resume strictly from `profiles/me/fact-bank.md` (**zero fabrication**, obey `rules.yaml` banned/required terms, ensure every body line fills `>= 55%` width), compile & sync it to the Web UI:
   ```bash
   python src/cli.py sync-app --company "<公司>" --role "<岗位>" --jd <jd.md> --md <draft.md> --summary "首版岗位定制简历"
   ```
3. If `qa.passed` is false in the JSON output, tighten or enrich offending lines using verified facts from `fact-bank.md` and re-run `sync-app --app-id <id> --md <draft.md>` until `errors == []`. Visually check `output/applications/<id>/qa/render-1.png` before delivering.
4. **HARD GATE RULE**: After delivering the first resume, **DO NOT automatically search company business status or interview reviews yet!** Simply ask if they want to adjust anything on the resume, or if they've decided to apply/interview with this company.

### Step 2 (Stage 1): Other Same-Role JDs + Company Business + Interview Reviews
**Trigger:** ONLY run when the user is happy with the resume (or done revising) AND indicates they want to pursue / interview with this company.
1. Run multi-channel retrieval (`BOSS直聘`, `小红书`, `36氪`, `牛客网`, and web search):
   ```bash
   python src/cli.py intel --jd <jd.md> --company "<公司>" --role "<岗位>" --resume <draft.md> --out-dir <tmp_intel_dir>
   ```
   (Or synthesize the 3 blocks yourself from the retrieved results into `intel.json` and sync to the Web UI with `python src/cli.py sync-app --app-id <id> --intel-json <tmp_intel_dir>/intel.json`.)
2. Tell the user in plain language:
   - Whether other job postings for this role mention extra skills (and offer to tweak the resume if needed);
   - How the company's business and main products are doing recently;
   - What real interview reviews say (**never invent reviews** — if none exist online, say plainly that no past candidate posts were found and share common questions for similar roles).
3. **HARD GATE RULE**: Wait until the user confirms they have **received interview intent / an interview invite** before generating the emergency kit.

### Step 3 (Stage 2): First Interview Emergency Kit (`第一次面试急救包`)
**Trigger:** ONLY run when the user gets interview intent / schedules an interview.
1. Generate the personalized `第一次面试急救包` (1-minute self-intro + motivation/salary replies, HR & manager likely questions with which personal experience to use, resume detail defense so they don't trip on numbers or old superseded figures, 10-minute pre-interview checklist, and questions to ask the interviewer) and sync it to the Web UI:
   ```bash
   python src/cli.py emergency-kit --md <final.md> --fact-bank profiles/me/fact-bank.md --jd <jd.md> --intel <intel.json> --rules profiles/me/rules.yaml --out <kit.md>
   python src/cli.py sync-app --app-id <id> --kit-json <kit.json>
   ```
