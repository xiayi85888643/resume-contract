"""Unified CLI entrypoint for building and validating resumes under resume-contract."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPO_ROOT / 'src' / 'renderer' / 'build.mjs'
DEFAULT_STYLE = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'style-contract.yaml'
DEFAULT_RULES = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'rules.yaml'

sys.path.insert(0, str(REPO_ROOT / 'src' / 'validator'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'profiler'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'matcher'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from verify_pdf import validate  # noqa: E402
from extract_style import analyze_single_pdf, aggregate_profiles  # noqa: E402
from extract_facts import (  # noqa: E402
    sort_inputs_chronologically,
    read_resume_text,
    deterministic_merge,
    llm_merge,
)
from tailor import tailor_and_heal  # noqa: E402
from openai_client import LLMConfig, chat_completion  # noqa: E402
from interview import generate_questions, enrich_fact_bank, run_interactive_interview  # noqa: E402


def run_build(md: Path, style: Path, rules: Path, out: Path, html: Path | None, copy_to: Path | None) -> dict:
    style_data = yaml.safe_load(style.read_text(encoding='utf-8'))
    rules_data = yaml.safe_load(rules.read_text(encoding='utf-8'))

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        style_json = tmp / 'style.json'
        rules_json = tmp / 'rules.json'
        style_json.write_text(json.dumps(style_data, ensure_ascii=False), encoding='utf-8')
        rules_json.write_text(json.dumps(rules_data, ensure_ascii=False), encoding='utf-8')

        cmd = [
            'node',
            str(BUILD_SCRIPT),
            '--md', str(md.resolve()),
            '--style', str(style_json),
            '--rules', str(rules_json),
            '--out', str(out.resolve()),
        ]
        if html:
            cmd.extend(['--html', str(html.resolve())])
        if copy_to:
            cmd.extend(['--copy', str(copy_to.resolve())])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'build.mjs failed:\n{proc.stderr}\n{proc.stdout}')
        return json.loads(proc.stdout.strip().splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(prog='resume-contract', description='Contract-driven resume build + hard QA CLI.')
    sub = parser.add_subparsers(dest='command', required=True)

    p_build = sub.add_parser('build', help='Render Markdown -> PDF and run hard QA validation.')
    p_build.add_argument('--md', required=True, type=Path, help='Resume Markdown file')
    p_build.add_argument('--out', required=True, type=Path, help='Output PDF path')
    p_build.add_argument('--style', type=Path, default=DEFAULT_STYLE, help='style-contract.yaml path')
    p_build.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml path')
    p_build.add_argument('--html', type=Path, default=None, help='Optional HTML output path')
    p_build.add_argument('--copy', type=Path, default=None, help='Optional secondary PDF copy path')
    p_build.add_argument('--qa-dir', type=Path, default=None, help='QA artifacts directory')
    p_build.add_argument('--skip-qa', action='store_true', help='Only build PDF without running QA')

    p_verify = sub.add_parser('verify', help='Run hard QA validation on an existing PDF.')
    p_verify.add_argument('--md', required=True, type=Path, help='Resume Markdown file')
    p_verify.add_argument('--pdf', required=True, type=Path, help='PDF file to verify')
    p_verify.add_argument('--style', type=Path, default=DEFAULT_STYLE, help='style-contract.yaml path')
    p_verify.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml path')
    p_verify.add_argument('--qa-dir', type=Path, default=None, help='QA artifacts directory')

    p_prof = sub.add_parser('extract-style', help='Extract style-contract.yaml and rules.yaml from historical PDFs.')
    p_prof.add_argument('--pdfs', nargs='+', required=True, type=Path, help='Historical PDF resume file(s)')
    p_prof.add_argument('--out-dir', required=True, type=Path, help='Output directory for extracted configs')
    p_prof.add_argument('--name', type=str, default='extracted-style', help='Style/profile name')

    p_facts = sub.add_parser('extract-facts', help='Merge chronological resumes into fact-bank.md (latest overrides older).')
    p_facts.add_argument('--inputs', nargs='+', required=True, type=Path, help='Resume files (.pdf/.md/.txt)')
    p_facts.add_argument('--out-dir', required=True, type=Path, help='Output profile directory')
    p_facts.add_argument('--preserve-order', action='store_true', help='Trust input order (oldest -> latest)')
    p_facts.add_argument('--use-llm', action='store_true', help='Use OpenAI-compatible API for semantic merge')
    p_facts.add_argument('--rules', type=Path, default=None, help='Optional rules.yaml to append superseded terms')
    p_facts.add_argument('--model', type=str, default=None)
    p_facts.add_argument('--base-url', type=str, default=None)
    p_facts.add_argument('--api-key', type=str, default=None)

    p_tailor = sub.add_parser('tailor', help='Generate a JD-tailored resume via OpenAI and run self-healing QA loop.')
    p_tailor.add_argument('--fact-bank', required=True, type=Path, help='fact-bank.md path')
    p_tailor.add_argument('--jd', type=Path, default=None, help='JD text/markdown file path')
    p_tailor.add_argument('--jd-text', type=str, default=None, help='Inline JD text')
    p_tailor.add_argument('--from-md', type=Path, default=None, help='Existing Markdown draft to heal via QA loop')
    p_tailor.add_argument('--style', type=Path, default=DEFAULT_STYLE, help='style-contract.yaml path')
    p_tailor.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml path')
    p_tailor.add_argument('--out', required=True, type=Path, help='Output PDF path')
    p_tailor.add_argument('--qa-dir', type=Path, default=None, help='QA artifacts directory')
    p_tailor.add_argument('--max-retries', type=int, default=3, help='Max LLM repair iterations')
    p_tailor.add_argument('--model', type=str, default=None)
    p_tailor.add_argument('--base-url', type=str, default=None)
    p_tailor.add_argument('--api-key', type=str, default=None)

    p_iv = sub.add_parser('interview', help='Ask 10 structured questions to enrich fact-bank.md.')
    p_iv.add_argument('--fact-bank', required=True, type=Path, help='fact-bank.md path')
    p_iv.add_argument('--target-role', type=str, default='', help='Optional target role or JD summary')
    p_iv.add_argument('--use-llm', action='store_true', help='Use OpenAI-compatible API to tailor questions & merge')
    p_iv.add_argument('--export-questions', type=Path, default=None, help='Export 10 questions JSON')
    p_iv.add_argument('--answers', type=Path, default=None, help='Answered questions JSON for non-interactive merge')
    p_iv.add_argument('--out', type=Path, default=None, help='Output Markdown path (defaults to --fact-bank)')
    p_iv.add_argument('--model', type=str, default=None)
    p_iv.add_argument('--base-url', type=str, default=None)
    p_iv.add_argument('--api-key', type=str, default=None)

    args = parser.parse_args()

    if args.command == 'extract-facts':
        valid = [p for p in args.inputs if p.exists()]
        if not valid:
            raise SystemExit('No valid input files found.')
        ordered = sort_inputs_chronologically(valid, preserve_order=args.preserve_order)
        docs = [{'name': p.name, 'path': str(p), 'text': read_resume_text(p)} for p in ordered]
        if args.use_llm:
            cfg = LLMConfig.from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
            fact_md, report = llm_merge(docs, cfg)
        else:
            fact_md, report = deterministic_merge(docs)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        fact_path = args.out_dir / 'fact-bank.md'
        report_path = args.out_dir / 'fact-merge-report.json'
        fact_path.write_text(fact_md, encoding='utf-8')
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if args.rules and args.rules.exists():
            rules_data = yaml.safe_load(args.rules.read_text(encoding='utf-8')) or {}
            facts_sec = rules_data.setdefault('facts', {})
            banned = list(facts_sec.get('banned_terms') or [])
            superseded = report.get('superseded_terms') or [x['token'] for x in report.get('superseded_tokens', [])]
            for term in superseded:
                if term not in banned:
                    banned.append(term)
            facts_sec['banned_terms'] = banned
            args.rules.write_text(yaml.safe_dump(rules_data, allow_unicode=True, sort_keys=False), encoding='utf-8')
        print(json.dumps({'fact_bank': str(fact_path), 'report': str(report_path), **report}, ensure_ascii=False, indent=2))
        return

    if args.command == 'tailor':
        jd_str = args.jd_text
        if not jd_str and args.jd:
            jd_str = args.jd.read_text(encoding='utf-8')
        cfg = LLMConfig.from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        result = tailor_and_heal(
            fact_bank_path=args.fact_bank,
            jd_text=jd_str,
            style_path=args.style,
            rules_path=args.rules,
            out_pdf=args.out,
            llm_call=lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf),
            from_md=args.from_md,
            max_retries=args.max_retries,
            qa_dir=args.qa_dir,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result['passed']:
            raise SystemExit(1)
        return

    if args.command == 'interview':
        fact_text = args.fact_bank.read_text(encoding='utf-8') if args.fact_bank.exists() else ''
        llm_fn = None
        if args.use_llm:
            cfg = LLMConfig.from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
            llm_fn = lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)
        if args.answers:
            qa_pairs = json.loads(args.answers.read_text(encoding='utf-8'))
            if isinstance(qa_pairs, dict) and 'questions' in qa_pairs:
                qa_pairs = qa_pairs['questions']
        else:
            qs = generate_questions(fact_text, target_role=args.target_role, llm_call=llm_fn)
            if args.export_questions:
                args.export_questions.parent.mkdir(parents=True, exist_ok=True)
                args.export_questions.write_text(
                    json.dumps({'questions': qs}, ensure_ascii=False, indent=2), encoding='utf-8'
                )
                print(json.dumps({'exported_questions': str(args.export_questions), 'count': len(qs)}, ensure_ascii=False))
                return
            qa_pairs = run_interactive_interview(qs)
        enriched = enrich_fact_bank(fact_text, qa_pairs, llm_call=llm_fn)
        out_path = args.out or args.fact_bank
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(enriched, encoding='utf-8')
        qa_log = out_path.parent / 'interview-qa.json'
        qa_log.write_text(json.dumps(qa_pairs, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({
            'fact_bank': str(out_path),
            'qa_log': str(qa_log),
            'answered_count': sum(1 for x in qa_pairs if (x.get('answer') or '').strip()),
            'total_questions': len(qa_pairs),
        }, ensure_ascii=False, indent=2))
        return

    if args.command == 'extract-style':
        pdfs = [p for p in args.pdfs if p.exists()]
        if not pdfs:
            raise SystemExit('No valid input PDF files found.')
        reports = [analyze_single_pdf(p) for p in pdfs]
        style_contract, rules_contract, summary = aggregate_profiles(reports, name=args.name)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        style_path = args.out_dir / 'style-contract.yaml'
        rules_path = args.out_dir / 'rules.yaml'
        report_path = args.out_dir / 'profile-report.json'
        style_path.write_text(yaml.safe_dump(style_contract, allow_unicode=True, sort_keys=False), encoding='utf-8')
        rules_path.write_text(yaml.safe_dump(rules_contract, allow_unicode=True, sort_keys=False), encoding='utf-8')
        report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({
            'style_contract': str(style_path),
            'rules': str(rules_path),
            'report': str(report_path),
            'input_pdfs': len(reports),
            'warnings': summary['warnings'],
            'extracted': {
                'page_size': style_contract['page']['size'],
                'max_pages': style_contract['page']['max_pages'],
                'padding_mm': style_contract['page']['padding_mm'],
                'grayscale_only': style_contract['page']['grayscale_only'],
                'base_font_size_pt': style_contract['typography']['base_font_size_pt'],
                'h1_size_pt': style_contract['typography']['elements']['h1']['size_pt'],
                'h2_size_pt': style_contract['typography']['elements']['h2']['size_pt'],
                'section_order': rules_contract['structure']['section_order'],
            },
        }, ensure_ascii=False, indent=2))
        return

    if args.command == 'build':
        build_info = run_build(args.md, args.style, args.rules, args.out, args.html, args.copy)
        print('Build:', json.dumps(build_info, ensure_ascii=False))
        if args.skip_qa:
            return
        qa_dir = args.qa_dir or (args.out.parent / 'qa')
        report = validate(args.md, args.out, args.style, args.rules, qa_dir)
    else:
        qa_dir = args.qa_dir or (args.pdf.parent / 'qa')
        report = validate(args.md, args.pdf, args.style, args.rules, qa_dir)

    summary = {
        'pdf': report['pdf'],
        'pages': report['pages'],
        'body_line_count': report['body_line_count'],
        'min_body_line_ratio': report['min_body_line_ratio'],
        'short_body_lines_count': len(report['short_body_lines']),
        'short_body_lines': [
            {'page': x['page'], 'ratio': x['ratio'], 'text': x['text']}
            for x in report['short_body_lines']
        ],
        'renders': report['renders'],
        'errors': report['errors'],
    }
    print('QA:', json.dumps(summary, ensure_ascii=False, indent=2))
    if report['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
