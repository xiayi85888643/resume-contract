"""JD Matcher + Self-Healing Render & Hard QA Loop (OpenAI-compatible)."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_SCRIPT = REPO_ROOT / 'src' / 'renderer' / 'build.mjs'
DEFAULT_STYLE = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'style-contract.yaml'
DEFAULT_RULES = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'rules.yaml'

sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'validator'))
from openai_client import LLMConfig, chat_completion, parse_json_response  # noqa: E402
from local_ai import smart_local_apply_instruction  # noqa: E402
from verify_pdf import validate  # noqa: E402


def run_render_step(md_path: Path, style_data: dict, rules_data: dict, pdf_out: Path, html_out: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        style_json = tmp / 'style.json'
        rules_json = tmp / 'rules.json'
        style_json.write_text(json.dumps(style_data, ensure_ascii=False), encoding='utf-8')
        rules_json.write_text(json.dumps(rules_data, ensure_ascii=False), encoding='utf-8')

        cmd = [
            'node',
            str(BUILD_SCRIPT),
            '--md', str(md_path.resolve()),
            '--style', str(style_json),
            '--rules', str(rules_json),
            '--out', str(pdf_out.resolve()),
            '--html', str(html_out.resolve()),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'build.mjs failed:\n{proc.stderr}\n{proc.stdout}')
        return json.loads(proc.stdout.strip().splitlines()[-1])


def strip_markdown_fence(text: str) -> str:
    s = text.strip()
    if s.startswith('```'):
        lines = s.splitlines()
        if lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        return '\n'.join(lines).strip() + '\n'
    return s + '\n'


def build_generation_messages(fact_bank: str, jd_text: str, style: dict, rules: dict) -> list[dict]:
    struct = rules.get('structure', {})
    bullets = rules.get('bullets', {})
    facts = rules.get('facts', {})
    qa = rules.get('qa', {})
    page = style.get('page', {})

    sec_order = struct.get('section_order', ['教育背景', '工作经历', '相关项目与实习', '技能'])
    sub_order = struct.get('experience_subsection_order', [])
    line_limits = struct.get('line_limits', {})
    min_ratio = qa.get('min_body_line_ratio', 0.55)

    system_prompt = (
        'You are an expert resume writer operating under a strict factual and typographic contract.\n'
        'RULES:\n'
        '1. ZERO FABRICATION: Every company, role, date, metric, tool, and project MUST come from the provided Fact Bank. Ignore any superseded metrics marked "Do Not Use".\n'
        f'2. PAGE BUDGET: Max {page.get("max_pages", 1)} page(s), size {page.get("size", "A4")}.\n'
        f'3. SECTION ORDER (exact H2 headings): {" -> ".join(sec_order)}\n'
        + (f'4. EXPERIENCE SUBSECTIONS (H4 order): {" -> ".join(sub_order)}\n' if sub_order else '')
        + f'5. EDUCATION FORMAT: Inside `## {struct.get("education_section", "教育背景")}`, each school is strictly 2 lines: bold header line `**School ｜ Degree ｜ Dates**` followed by {line_limits.get("edu_entry_body_lines", 1)} body line.\n'
        f'6. SINGLE-LINE BULLET HEADERS: Any section header containing {line_limits.get("single_line_bullets_for_headers", [])} must have bullets that fit cleanly on 1 line.\n'
        f'7. BULLET LEAD-IN LABELS: Start every `- ` bullet with `**ShortLabel{bullets.get("label_suffix", "：")}**` where ShortLabel is at most {bullets.get("max_label_chars", 6)} characters and contains NO conjunctions matching `{bullets.get("forbidden_label_chars_regex", "")}`.\n'
        f'8. LINE FILL RULE: Every wrapped tail line of a paragraph or bullet MUST occupy >= {int(min_ratio * 100)}% of the line width. Never leave tiny orphan tail words (never pad with spaces).\n'
        f'9. REQUIRED TERMS (must appear verbatim): {facts.get("required_terms", [])}\n'
        f'10. BANNED TERMS (must NOT appear anywhere): {facts.get("banned_terms", [])}\n'
        f'11. REQUIRED LINKS: {facts.get("required_links", [])}\n'
        '12. OUTPUT FORMAT: Output strictly valid JSON with keys:\n'
        '  - `jd_evidence_mapping`: array of `{jd_requirement, matched_evidence, metric_or_deliverable}`\n'
        '  - `resume_markdown`: the complete Markdown resume starting with `# <Name>`.\n'
    )

    user_prompt = (
        '### TARGET JOB DESCRIPTION\n'
        f'{jd_text.strip()}\n\n'
        '### CANDIDATE FACT BANK\n'
        f'{fact_bank.strip()}\n'
    )
    return [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_prompt},
    ]


def build_repair_messages(
    current_md: str,
    build_info: dict,
    report: dict,
    fact_bank: str,
    rules: dict,
) -> list[dict]:
    metrics = build_info.get('metrics', {})
    qa = rules.get('qa', {})
    min_ratio = qa.get('min_body_line_ratio', 0.55)
    short_lines = report.get('short_body_lines', [])

    issues_block = {
        'pages': report.get('pages'),
        'overflowPx': metrics.get('overflowPx'),
        'fillRatio': metrics.get('fillRatio'),
        'errors': report.get('errors', []),
        'short_body_lines_below_threshold': [
            {'page': x['page'], 'ratio': x['ratio'], 'min_required': min_ratio, 'text': x['text']}
            for x in short_lines
        ],
    }

    system_prompt = (
        'You are repairing a Markdown resume that failed automated PDF contract QA.\n'
        'Fix EVERY reported error surgically without inventing any facts outside the Fact Bank:\n'
        f'- For each line in `short_body_lines_below_threshold` (ratio < {min_ratio}), either tighten the preceding bullet by 5-12 characters so the orphan tail line disappears cleanly, OR expand it using a verified detail from the Fact Bank so the wrapped line fills >= {int(min_ratio * 100)}% of the width.\n'
        '- If `overflowPx > 0` or `pages > max_pages`, tighten wording across bullets to fit cleanly on 1 page.\n'
        '- If a single-line bullet header wrapped >1 line, shorten that bullet to fit on 1 line.\n'
        '- NEVER insert spaces, invisible chars, or break `required_terms` / `banned_terms`.\n'
        '- Output strictly valid JSON with keys: `changes_summary` (string) and `resume_markdown` (string).'
    )

    user_prompt = (
        '### QA FAILURE REPORT\n'
        f'{json.dumps(issues_block, ensure_ascii=False, indent=2)}\n\n'
        '### CURRENT MARKDOWN DRAFT\n'
        f'{current_md.strip()}\n\n'
        '### CANDIDATE FACT BANK (verified source only)\n'
        f'{fact_bank.strip()}\n'
    )
    return [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_prompt},
    ]


def tailor_and_heal(
    fact_bank_path: Path,
    jd_text: str | None,
    style_path: Path,
    rules_path: Path,
    out_pdf: Path,
    llm_call: Callable[[list[dict], dict | None], str],
    from_md: Path | None = None,
    max_retries: int = 3,
    qa_dir: Path | None = None,
) -> dict:
    style_data = yaml.safe_load(style_path.read_text(encoding='utf-8'))
    rules_data = yaml.safe_load(rules_path.read_text(encoding='utf-8'))
    fact_bank = fact_bank_path.read_text(encoding='utf-8') if fact_bank_path.exists() else ''

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    qa_dir = qa_dir or (out_pdf.parent / 'qa')
    qa_dir.mkdir(parents=True, exist_ok=True)

    md_out = out_pdf.with_suffix('.md')
    html_out = out_pdf.with_suffix('.html')
    max_overflow = int(style_data.get('layout', {}).get('max_overflow_px', 0))

    history = []
    jd_mapping = []

    if from_md is not None:
        current_md = from_md.read_text(encoding='utf-8')
    else:
        if not jd_text:
            raise ValueError('Either jd_text or from_md must be provided.')
        gen_msgs = build_generation_messages(fact_bank, jd_text, style_data, rules_data)
        raw_gen = llm_call(gen_msgs, {'type': 'json_object'})
        parsed_gen = parse_json_response(raw_gen)
        jd_mapping = parsed_gen.get('jd_evidence_mapping', [])
        current_md = strip_markdown_fence(parsed_gen['resume_markdown'])

    final_report = None
    final_build = None

    for attempt in range(0, max_retries + 1):
        md_out.write_text(current_md, encoding='utf-8')
        build_info = run_render_step(md_out, style_data, rules_data, out_pdf, html_out)
        report = validate(md_out, out_pdf, style_path, rules_path, qa_dir)
        overflow_px = build_info.get('metrics', {}).get('overflowPx', 0)
        errors = list(report.get('errors', []))
        if overflow_px > max_overflow:
            errors.append(f'Layout overflowPx={overflow_px} exceeds {max_overflow}')

        history.append({
            'attempt': attempt,
            'fillRatio': build_info.get('metrics', {}).get('fillRatio'),
            'overflowPx': overflow_px,
            'pages': report.get('pages'),
            'min_body_line_ratio': report.get('min_body_line_ratio'),
            'short_body_lines_count': len(report.get('short_body_lines', [])),
            'errors': errors,
        })
        final_report = report
        final_build = build_info

        if not errors:
            break
        if attempt >= max_retries:
            break

        repair_msgs = build_repair_messages(current_md, build_info, report, fact_bank, rules_data)
        raw_rep = llm_call(repair_msgs, {'type': 'json_object'})
        parsed_rep = parse_json_response(raw_rep)
        current_md = strip_markdown_fence(parsed_rep['resume_markdown'])

    log_payload = {
        'pdf': str(out_pdf),
        'md': str(md_out),
        'html': str(html_out),
        'jd_evidence_mapping': jd_mapping,
        'attempts': history,
        'passed': len(history[-1]['errors']) == 0,
    }
    (qa_dir / 'tailor-log.json').write_text(
        json.dumps(log_payload, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return log_payload


def build_revision_messages(
    current_md: str,
    instruction: str,
    fact_bank: str,
    jd_text: str,
    style: dict,
    rules: dict,
) -> list[dict]:
    struct = rules.get('structure', {})
    bullets = rules.get('bullets', {})
    facts = rules.get('facts', {})
    qa = rules.get('qa', {})
    page = style.get('page', {})
    min_ratio = qa.get('min_body_line_ratio', 0.55)

    system_prompt = (
        'You are revising an existing 1-page tailored resume according to the user\'s explicit secondary revision instruction.\n'
        'STRICT CONTRACT:\n'
        '1. ZERO FABRICATION: Every added or swapped project, metric, company, date, or skill MUST exist in the Candidate Fact Bank.\n'
        f'2. PAGE & SECTION CONTRACT: Keep max {page.get("max_pages", 1)} page(s), exact H2 section order {struct.get("section_order", [])}.\n'
        f'3. BULLET CONTRACT: Every `- ` bullet starts with `**ShortLabel{bullets.get("label_suffix", "：")}**` (<= {bullets.get("max_label_chars", 6)} chars, no conjunctions matching `{bullets.get("forbidden_label_chars_regex", "")}`).\n'
        f'4. LINE FILL RULE: Every wrapped tail line must occupy >= {int(min_ratio * 100)}% of usable width (no tiny orphan tail words, no space padding).\n'
        f'5. REQUIRED TERMS: {facts.get("required_terms", [])} | BANNED TERMS (NEVER USE): {facts.get("banned_terms", [])}\n'
        '6. Output strictly valid JSON with keys:\n'
        '  - `changes_summary`: concise Chinese summary of what was modified\n'
        '  - `jd_evidence_mapping`: updated array of `{jd_requirement, matched_evidence, metric_or_deliverable}`\n'
        '  - `resume_markdown`: the complete updated Markdown resume.'
    )
    user_prompt = (
        f'### USER REVISION INSTRUCTION\n{instruction.strip()}\n\n'
        f'### CURRENT RESUME MARKDOWN\n{current_md.strip()}\n\n'
        + (f'### TARGET JD\n{jd_text.strip()}\n\n' if jd_text else '')
        + f'### CANDIDATE FACT BANK (verified source only)\n{fact_bank.strip()}\n'
    )
    return [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_prompt},
    ]


def revise_and_heal(
    current_md_text: str,
    fact_bank_path: Path,
    style_path: Path,
    rules_path: Path,
    out_pdf: Path,
    instruction: str | None = None,
    edited_markdown: str | None = None,
    jd_text: str = '',
    llm_call: Callable[[list[dict], dict | None], str] | None = None,
    auto_heal: bool = True,
    max_retries: int = 3,
    qa_dir: Path | None = None,
) -> dict:
    """Apply secondary user revision (natural-language instruction or direct Markdown edit) + run hard QA loop."""
    style_data = yaml.safe_load(style_path.read_text(encoding='utf-8'))
    rules_data = yaml.safe_load(rules_path.read_text(encoding='utf-8'))
    fact_bank = fact_bank_path.read_text(encoding='utf-8') if fact_bank_path.exists() else ''

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    qa_dir = qa_dir or (out_pdf.parent / 'qa')
    qa_dir.mkdir(parents=True, exist_ok=True)

    changes_summary = '手动编辑 Markdown 重新排版验收'
    jd_mapping = []

    if edited_markdown is not None and edited_markdown.strip() and not (instruction or '').strip():
        draft_md = strip_markdown_fence(edited_markdown)
        changes_summary = '手动修改文字并重新排版'
    elif (instruction or '').strip():
        base_md = strip_markdown_fence(edited_markdown) if (edited_markdown and edited_markdown.strip()) else current_md_text
        if llm_call is not None:
            try:
                rev_msgs = build_revision_messages(base_md, instruction, fact_bank, jd_text, style_data, rules_data)
                raw_rev = llm_call(rev_msgs, {'type': 'json_object'})
                parsed_rev = parse_json_response(raw_rev)
                changes_summary = parsed_rev.get('changes_summary', '已按你的要求修改简历')
                jd_mapping = parsed_rev.get('jd_evidence_mapping', [])
                draft_md = strip_markdown_fence(parsed_rev['resume_markdown'])
            except Exception:
                draft_md, changes_summary = smart_local_apply_instruction(base_md, instruction, fact_bank)
        else:
            draft_md, changes_summary = smart_local_apply_instruction(base_md, instruction, fact_bank)
    else:
        raise ValueError('请先填写你想怎么改，或者直接修改简历文字。')

    md_out = out_pdf.with_suffix('.md')
    md_out.write_text(draft_md, encoding='utf-8')

    retries = max_retries if (auto_heal and llm_call is not None) else 0
    if llm_call is not None:
        res = tailor_and_heal(
            fact_bank_path=fact_bank_path,
            jd_text=jd_text,
            style_path=style_path,
            rules_path=rules_path,
            out_pdf=out_pdf,
            llm_call=llm_call,
            from_md=md_out,
            max_retries=retries,
            qa_dir=qa_dir,
        )
    else:
        html_out = out_pdf.with_suffix('.html')
        build_info = run_render_step(md_out, style_data, rules_data, out_pdf, html_out)
        report = validate(md_out, out_pdf, style_path, rules_path, qa_dir)
        max_overflow = int(style_data.get('layout', {}).get('max_overflow_px', 0))
        overflow_px = build_info.get('metrics', {}).get('overflowPx', 0)
        errors = list(report.get('errors', []))
        if overflow_px > max_overflow:
            errors.append(f'Layout overflowPx={overflow_px} exceeds {max_overflow}')
        attempt0 = {
            'attempt': 0,
            'fillRatio': build_info.get('metrics', {}).get('fillRatio'),
            'overflowPx': overflow_px,
            'pages': report.get('pages'),
            'min_body_line_ratio': report.get('min_body_line_ratio'),
            'short_body_lines_count': len(report.get('short_body_lines', [])),
            'errors': errors,
        }
        res = {
            'pdf': str(out_pdf),
            'md': str(md_out),
            'html': str(html_out),
            'jd_evidence_mapping': [],
            'attempts': [attempt0],
            'passed': len(errors) == 0,
        }

    res['changes_summary'] = changes_summary
    if jd_mapping:
        res['jd_evidence_mapping'] = jd_mapping
    return res


def main():
    parser = argparse.ArgumentParser(description='Tailor resume to JD and auto-heal until hard QA passes.')
    parser.add_argument('--fact-bank', required=True, type=Path, help='fact-bank.md path')
    parser.add_argument('--jd', type=Path, default=None, help='JD text/markdown file path')
    parser.add_argument('--jd-text', type=str, default=None, help='Inline JD text')
    parser.add_argument('--from-md', type=Path, default=None, help='Start from an existing Markdown draft and run self-healing QA loop')
    parser.add_argument('--style', type=Path, default=DEFAULT_STYLE, help='style-contract.yaml path')
    parser.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml path')
    parser.add_argument('--out', required=True, type=Path, help='Output PDF path')
    parser.add_argument('--qa-dir', type=Path, default=None, help='QA artifacts directory')
    parser.add_argument('--max-retries', type=int, default=3, help='Max LLM repair iterations')
    parser.add_argument('--model', type=str, default=None)
    parser.add_argument('--base-url', type=str, default=None)
    parser.add_argument('--api-key', type=str, default=None)
    args = parser.parse_args()

    jd_str = args.jd_text
    if not jd_str and args.jd:
        jd_str = args.jd.read_text(encoding='utf-8')

    cfg = LLMConfig.from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)

    def llm_fn(msgs: list[dict], resp_fmt: dict | None) -> str:
        return chat_completion(msgs, cfg, response_format=resp_fmt)

    result = tailor_and_heal(
        fact_bank_path=args.fact_bank,
        jd_text=jd_str,
        style_path=args.style,
        rules_path=args.rules,
        out_pdf=args.out,
        llm_call=llm_fn,
        from_md=args.from_md,
        max_retries=args.max_retries,
        qa_dir=args.qa_dir,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
