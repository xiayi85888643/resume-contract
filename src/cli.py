"""Unified CLI entrypoint for resume-contract (Resume Build/QA + Web UI + 3-Stage Intel & Emergency Kit)."""
import argparse
import json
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
sys.path.insert(0, str(REPO_ROOT / 'src' / 'intel'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'workflow'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'web'))

from verify_pdf import validate  # noqa: E402
from extract_style import aggregate_profiles, analyze_single_pdf  # noqa: E402
from extract_facts import (  # noqa: E402
    deterministic_merge,
    llm_merge,
    read_resume_text,
    sort_inputs_chronologically,
)
from tailor import revise_and_heal, tailor_and_heal  # noqa: E402
from openai_client import LLMConfig, chat_completion  # noqa: E402
from interview import enrich_fact_bank, generate_questions, run_interactive_interview  # noqa: E402
from jd_parser import extract_jd_from_image, heuristic_parse_jd_meta  # noqa: E402
from research import format_intel_markdown, run_stage1_intel  # noqa: E402
from emergency_kit import format_emergency_kit_markdown, generate_stage2_emergency_kit  # noqa: E402
from session_store import APPLICATIONS_ROOT, create_application_stage0, revise_application_stage0  # noqa: E402
from server import run_web_server  # noqa: E402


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
    parser = argparse.ArgumentParser(
        prog='resume-contract',
        description='Contract-driven resume build, glyph QA, 3-stage company/interview intel, and Web UI.',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    # 1. Web Workbench UI
    p_web = sub.add_parser('web', help='Launch the local beginner-friendly Web UI.')
    p_web.add_argument('--host', type=str, default='127.0.0.1', help='Bind host (default: 127.0.0.1)')
    p_web.add_argument('--port', type=int, default=8765, help='Bind port (default: 8765)')
    p_web.add_argument('--open', action='store_true', help='Open default browser automatically')

    # 1b. Host Agent -> Web UI Live Sync (for WorkBuddy / local AI assistants with zero API keys!)
    p_sync = sub.add_parser(
        'sync-app',
        help='Create or update a Web UI application card directly from a local AI assistant (zero API key needed).',
    )
    p_sync.add_argument('--app-id', type=str, default=None, help='Existing application ID to update (omit to create new)')
    p_sync.add_argument('--company', type=str, default='', help='Company name')
    p_sync.add_argument('--role', type=str, default='', help='Role title')
    p_sync.add_argument('--jd', type=Path, default=None, help='JD text file (required when creating new app)')
    p_sync.add_argument('--md', type=Path, default=None, help='Agent-drafted resume Markdown file to compile & sync')
    p_sync.add_argument('--profile', type=str, default=None, help='Profile ID (default: auto)')
    p_sync.add_argument('--summary', type=str, default='已按你的要求更新简历', help='Human-friendly revision summary')
    p_sync.add_argument('--intel-json', type=Path, default=None, help='Agent-researched Stage 1 intel JSON to sync')
    p_sync.add_argument('--kit-json', type=Path, default=None, help='Agent-generated Stage 2 emergency kit JSON to sync')

    # 2. Parse JD Screenshot (Vision LLM + Windows OCR fallback)
    p_pjd = sub.add_parser('parse-jd', help='Extract JD text and metadata from a screenshot image.')
    p_pjd.add_argument('--image', required=True, type=Path, help='JD screenshot image (.png/.jpg/.webp)')
    p_pjd.add_argument('--out', type=Path, default=None, help='Optional output Markdown path for extracted JD')
    p_pjd.add_argument('--model', type=str, default=None)
    p_pjd.add_argument('--base-url', type=str, default=None)
    p_pjd.add_argument('--api-key', type=str, default=None)

    # 3. Build & Verify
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

    # 4. Extract Style & Facts & Interview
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

    # 5. Stage 0: Tailor & Secondary Revision
    p_tailor = sub.add_parser('tailor', help='Stage 0: Generate a JD-tailored resume and run self-healing QA loop.')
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

    p_revise = sub.add_parser('revise', help='Stage 0: Apply secondary user revision to an existing resume + hard QA.')
    p_revise.add_argument('--md', required=True, type=Path, help='Current resume Markdown path')
    p_revise.add_argument('--fact-bank', required=True, type=Path, help='fact-bank.md path')
    p_revise.add_argument('--instruction', type=str, default=None, help='Natural-language revision instruction')
    p_revise.add_argument('--edited-md', type=Path, default=None, help='Directly edited Markdown file')
    p_revise.add_argument('--jd', type=Path, default=None, help='Optional target JD path')
    p_revise.add_argument('--style', type=Path, default=DEFAULT_STYLE, help='style-contract.yaml path')
    p_revise.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml path')
    p_revise.add_argument('--out', required=True, type=Path, help='Output revised PDF path')
    p_revise.add_argument('--qa-dir', type=Path, default=None, help='QA artifacts directory')
    p_revise.add_argument('--no-auto-heal', action='store_true', help='Disable LLM auto-healing on manual edits')
    p_revise.add_argument('--max-retries', type=int, default=3)
    p_revise.add_argument('--model', type=str, default=None)
    p_revise.add_argument('--base-url', type=str, default=None)
    p_revise.add_argument('--api-key', type=str, default=None)

    # 6. Stage 1: Multi-Channel Company, Variant JD & Interview Review Intel
    p_intel = sub.add_parser(
        'intel',
        help='Stage 1 (Trigger on interview pursuit): Search variant JDs, company business status, and interview reviews.',
    )
    p_intel.add_argument('--jd', required=True, type=Path, help='JD Markdown/text file')
    p_intel.add_argument('--company', type=str, default=None, help='Company name override')
    p_intel.add_argument('--role', type=str, default=None, help='Role title override')
    p_intel.add_argument('--resume', type=Path, default=None, help='Current tailored resume.md for gap hints')
    p_intel.add_argument('--out-dir', required=True, type=Path, help='Directory to save intel.json and intel.md')
    p_intel.add_argument('--no-opencli', action='store_true', help='Disable OpenCLI adapters and use web HTTP only')
    p_intel.add_argument('--model', type=str, default=None)
    p_intel.add_argument('--base-url', type=str, default=None)
    p_intel.add_argument('--api-key', type=str, default=None)

    # 7. Stage 2: First Interview Emergency Kit
    p_kit = sub.add_parser(
        'emergency-kit',
        help='Stage 2 (Trigger on receiving interview intent): Generate the First Interview Emergency Kit.',
    )
    p_kit.add_argument('--md', required=True, type=Path, help='Finalized tailored resume.md submitted to company')
    p_kit.add_argument('--fact-bank', required=True, type=Path, help='Candidate fact-bank.md')
    p_kit.add_argument('--jd', required=True, type=Path, help='Target JD file')
    p_kit.add_argument('--intel', type=Path, default=None, help='Stage 1 intel.json path (if available)')
    p_kit.add_argument('--rules', type=Path, default=DEFAULT_RULES, help='rules.yaml (for banned_terms redlines)')
    p_kit.add_argument('--company', type=str, default=None)
    p_kit.add_argument('--role', type=str, default=None)
    p_kit.add_argument('--out', required=True, type=Path, help='Output emergency-kit.md path')
    p_kit.add_argument('--model', type=str, default=None)
    p_kit.add_argument('--base-url', type=str, default=None)
    p_kit.add_argument('--api-key', type=str, default=None)

    # 8. 10-question Interview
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

    if args.command == 'web':
        run_web_server(host=args.host, port=args.port, open_browser=args.open)
        return

    if args.command == 'sync-app':
        from datetime import datetime
        app_id = args.app_id
        if not app_id:
            if not args.jd or not args.jd.exists():
                raise SystemExit('--jd is required when creating a new application via sync-app.')
            created = create_application_stage0(
                jd_text=args.jd.read_text(encoding='utf-8'),
                profile_id=args.profile,
                company_override=args.company,
                role_override=args.role,
                llm_config=None,
            )
            app_id = created['id']

        if args.md and args.md.exists():
            revise_application_stage0(
                app_id=app_id,
                edited_markdown=args.md.read_text(encoding='utf-8'),
                auto_heal=False,
                llm_config=None,
            )
            sess_p = APPLICATIONS_ROOT / app_id / 'session.json'
            sess = json.loads(sess_p.read_text(encoding='utf-8'))
            if sess.get('versions'):
                sess['versions'][-1]['summary'] = args.summary
            sess_p.write_text(json.dumps(sess, ensure_ascii=False, indent=2), encoding='utf-8')

        app_dir = APPLICATIONS_ROOT / app_id
        sess_p = app_dir / 'session.json'
        sess = json.loads(sess_p.read_text(encoding='utf-8'))
        now_iso = datetime.now().isoformat(timespec='seconds')

        if args.intel_json and args.intel_json.exists():
            intel_obj = json.loads(args.intel_json.read_text(encoding='utf-8'))
            (app_dir / 'intel.json').write_text(json.dumps(intel_obj, ensure_ascii=False, indent=2), encoding='utf-8')
            (app_dir / 'intel.md').write_text(format_intel_markdown(intel_obj), encoding='utf-8')
            sess['stage1_triggered_at'] = now_iso
            if sess.get('stage') == 'resume_ready':
                sess['stage'] = 'intel_ready'

        if args.kit_json and args.kit_json.exists():
            kit_obj = json.loads(args.kit_json.read_text(encoding='utf-8'))
            (app_dir / 'emergency-kit.json').write_text(json.dumps(kit_obj, ensure_ascii=False, indent=2), encoding='utf-8')
            (app_dir / 'emergency-kit.md').write_text(format_emergency_kit_markdown(kit_obj), encoding='utf-8')
            sess['stage2_triggered_at'] = now_iso
            sess['stage'] = 'kit_ready'

        sess['updated_at'] = now_iso
        sess_p.write_text(json.dumps(sess, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'app_id': app_id, 'stage': sess['stage'], 'qa': sess.get('qa')}, ensure_ascii=False, indent=2))
        return

    if args.command == 'parse-jd':
        if not args.image.exists():
            raise SystemExit(f'Image not found: {args.image}')
        ext = args.image.suffix.lower()
        mime = 'image/jpeg' if ext in ('.jpg', '.jpeg') else ('image/webp' if ext == '.webp' else 'image/png')
        cfg = LLMConfig.try_from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        res = extract_jd_from_image(args.image.read_bytes(), mime_type=mime, config=cfg)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(res['jd_text'] + '\n', encoding='utf-8')
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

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

    if args.command == 'revise':
        cur_md = args.md.read_text(encoding='utf-8')
        ed_md = args.edited_md.read_text(encoding='utf-8') if args.edited_md else None
        jd_str = args.jd.read_text(encoding='utf-8') if (args.jd and args.jd.exists()) else ''
        cfg = LLMConfig.try_from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        llm_fn = (lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)) if cfg else None
        res = revise_and_heal(
            current_md_text=cur_md,
            fact_bank_path=args.fact_bank,
            style_path=args.style,
            rules_path=args.rules,
            out_pdf=args.out,
            instruction=args.instruction,
            edited_markdown=ed_md,
            jd_text=jd_str,
            llm_call=llm_fn,
            auto_heal=not args.no_auto_heal,
            max_retries=args.max_retries,
            qa_dir=args.qa_dir,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if not res['passed']:
            raise SystemExit(1)
        return

    if args.command == 'intel':
        jd_str = args.jd.read_text(encoding='utf-8')
        cur_md = args.resume.read_text(encoding='utf-8') if (args.resume and args.resume.exists()) else ''
        cfg = LLMConfig.try_from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        llm_fn = (lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)) if cfg else None
        intel_data = run_stage1_intel(
            jd_text=jd_str,
            company=args.company,
            role=args.role,
            current_resume_md=cur_md,
            llm_call=llm_fn,
            enable_opencli=not args.no_opencli,
        )
        args.out_dir.mkdir(parents=True, exist_ok=True)
        json_p = args.out_dir / 'intel.json'
        md_p = args.out_dir / 'intel.md'
        json_p.write_text(json.dumps(intel_data, ensure_ascii=False, indent=2), encoding='utf-8')
        md_p.write_text(format_intel_markdown(intel_data), encoding='utf-8')
        print(json.dumps({'intel_json': str(json_p), 'intel_md': str(md_p), 'channels_used': intel_data['channels_used']}, ensure_ascii=False, indent=2))
        return

    if args.command == 'emergency-kit':
        jd_str = args.jd.read_text(encoding='utf-8')
        resume_md = args.md.read_text(encoding='utf-8')
        fact_bank = args.fact_bank.read_text(encoding='utf-8')
        intel_data = json.loads(args.intel.read_text(encoding='utf-8')) if (args.intel and args.intel.exists()) else None
        rules_data = yaml.safe_load(args.rules.read_text(encoding='utf-8')) if args.rules.exists() else {}
        banned = list(((rules_data or {}).get('facts') or {}).get('banned_terms') or [])
        meta = heuristic_parse_jd_meta(jd_str)
        comp = args.company or (intel_data or {}).get('company') or meta['company']
        rl = args.role or (intel_data or {}).get('role') or meta['role']

        cfg = LLMConfig.try_from_env(api_key=args.api_key, base_url=args.base_url, model=args.model)
        llm_fn = (lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)) if cfg else None
        kit_data = generate_stage2_emergency_kit(
            company=comp,
            role=rl,
            jd_text=jd_str,
            resume_md=resume_md,
            fact_bank=fact_bank,
            banned_terms=banned,
            intel=intel_data,
            llm_call=llm_fn,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(format_emergency_kit_markdown(kit_data), encoding='utf-8')
        json_out = args.out.with_suffix('.json')
        json_out.write_text(json.dumps(kit_data, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'emergency_kit_md': str(args.out), 'emergency_kit_json': str(json_out)}, ensure_ascii=False, indent=2))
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
