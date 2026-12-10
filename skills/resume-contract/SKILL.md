---
name: resume-contract
description: Contract-driven tailored resume workflow. Use when the user provides historical resume PDFs, wants to extract layout style & fact boundaries, or wants to tailor a resume to a JD and verify every rendered PDF line at the glyph level.
---

# `resume-contract` Agent Workflow

Follow this 4-step pipeline whenever tailoring or building a resume in this repository. Never deliver a PDF whose `qa/validation.json` contains errors or `short_body_lines`.

## Step 1: Onboard Historical Resumes (First Time or New Uploads)

When the user provides 1–N past resume files (PDF/MD), place them under `profiles/<profile>/uploads/` (gitignored) and extract both their typographic contract and chronological fact bank (latest overrides older metrics):

```bash
python src/cli.py extract-style \
  --pdfs profiles/<profile>/uploads/*.pdf \
  --out-dir profiles/<profile> \
  --name <profile>

python src/cli.py extract-facts \
  --inputs profiles/<profile>/uploads/* \
  --out-dir profiles/<profile> \
  --rules profiles/<profile>/rules.yaml \
  [--use-llm]
```

Optionally run the 10-question interview to enrich thin experiences with verified metrics, ownership, and omitted projects (either interactively via `python src/cli.py interview --fact-bank profiles/<profile>/fact-bank.md` or by exporting questions with `--export-questions` and asking the user directly):

```bash
python src/cli.py interview \
  --fact-bank profiles/<profile>/fact-bank.md \
  --export-questions profiles/<profile>/questions.json
```

Review `profiles/<profile>/style-contract.yaml`, `profiles/<profile>/rules.yaml`, and `profiles/<profile>/fact-bank.md` with the user so they can customize `required_terms`, `banned_terms`, `section_order`, or `min_body_line_ratio`.

## Step 2: Analyze the JD & Research Company Context

1. Save the JD text or screenshot transcript under `profiles/<profile>/jds/<company>-<role>.md`.
2. If web search is available, verify the target company's core product, city, and business focus before selecting evidence.
3. Map the top 3 JD requirements against `profiles/<profile>/fact-bank.md`. **Zero fabrication**: never invent numbers, employers, or titles, and never use metrics listed under `banned_terms` or `Superseded Metrics`.

## Step 3: Tailor & Run the Self-Healing QA Loop

- **Automated OpenAI Mode** (when `OPENAI_API_KEY` is configured):
  ```bash
  python src/cli.py tailor \
    --fact-bank profiles/<profile>/fact-bank.md \
    --jd profiles/<profile>/jds/<company>-<role>.md \
    --style profiles/<profile>/style-contract.yaml \
    --rules profiles/<profile>/rules.yaml \
    --out output/<company>-<role>.pdf \
    --max-retries 3
  ```
- **In-Agent Drafting Mode** (when the coding agent writes the Markdown directly):
  1. Draft `output/<company>-<role>.md` strictly following `profiles/<profile>/rules.yaml`.
  2. Run `python src/cli.py build --md output/<company>-<role>.md --style profiles/<profile>/style-contract.yaml --rules profiles/<profile>/rules.yaml --out output/<company>-<role>.pdf`.
  3. If exit code is non-zero, inspect `output/qa/validation.json` (`errors` and `short_body_lines`), tighten or enrich the offending bullet from `fact-bank.md` (never pad with spaces or `nowrap`), and re-run until `errors: []`.

## Step 4: Mandatory Visual Check Before Delivery

Before handing the final PDF to the user, open `qa/render-1.png` with an image viewer / `read_file` tool to confirm zero clipping, crisp hierarchy, and clean single-page balance.
