"""3-Stage Job Application Session Store & Profile Manager.

Enforces the progressive 3-stage trigger lifecycle:
- Stage 0 (`resume_ready`): Upload/paste JD -> generate tailored resume + glyph QA + secondary revisions.
  (Does NOT run company/variant-JD/interview-review research yet!)
- Stage 1 (`intel_ready`): User explicitly signals intent to proceed / interview -> runs multi-channel
  search for variant JDs, company business status, and interview reviews.
- Stage 2 (`kit_ready`): User explicitly confirms interview intent -> generates the First Interview Emergency Kit.
"""
import json
import re
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path

from urllib.parse import quote
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILES_ROOT = REPO_ROOT / 'profiles'
APPLICATIONS_ROOT = REPO_ROOT / 'output' / 'applications'
DEFAULT_STYLE = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'style-contract.yaml'
DEFAULT_RULES = REPO_ROOT / 'templates' / 'strict-bw-single-page' / 'rules.yaml'
DEMO_DIR = REPO_ROOT / 'examples' / 'demo-supply-chain-ops'

sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'matcher'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'validator'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'profiler'))
sys.path.insert(0, str(REPO_ROOT / 'src' / 'intel'))

from openai_client import LLMConfig, chat_completion  # noqa: E402
from local_ai import get_zero_config_llm_backend, smart_local_tailor_resume  # noqa: E402
from tailor import revise_and_heal, run_render_step, tailor_and_heal  # noqa: E402
from verify_pdf import validate  # noqa: E402
from extract_facts import deterministic_merge, llm_merge, read_resume_text, sort_inputs_chronologically  # noqa: E402
from extract_style import aggregate_profiles, analyze_single_pdf  # noqa: E402
from jd_parser import extract_jd_metadata  # noqa: E402
from research import format_intel_markdown, run_stage1_intel  # noqa: E402
from emergency_kit import format_emergency_kit_markdown, generate_stage2_emergency_kit  # noqa: E402


STAGE_ORDER = ('resume_ready', 'intel_ready', 'kit_ready')


def _slugify(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', '-', (text or '').strip())
    cleaned = re.sub(r'-+', '-', cleaned).strip('-')
    return cleaned[:32] or 'job'


def list_profiles() -> list[dict]:
    """List available user profiles under profiles/ plus built-in demo profile."""
    items = []
    if PROFILES_ROOT.exists():
        for d in sorted(PROFILES_ROOT.iterdir()):
            if d.is_dir() and (d / 'fact-bank.md').exists():
                items.append({
                    'id': d.name,
                    'name': '我的个人简历底稿' if d.name == 'me' else f'我的简历底稿 ({d.name})',
                    'is_demo': False,
                    'fact_bank': str(d / 'fact-bank.md'),
                    'style': str((d / 'style-contract.yaml') if (d / 'style-contract.yaml').exists() else DEFAULT_STYLE),
                    'rules': str((d / 'rules.yaml') if (d / 'rules.yaml').exists() else DEFAULT_RULES),
                })

    items.append({
        'id': 'demo-supply-chain-ops',
        'name': '示例简历底稿（先体验流程用）',
        'is_demo': True,
        'fact_bank': str(DEMO_DIR / 'resume.md'),
        'style': str(DEFAULT_STYLE),
        'rules': str(DEMO_DIR / 'rules.yaml'),
    })
    return items


def resolve_profile(profile_id: str | None = None) -> dict:
    profiles = list_profiles()
    if profile_id:
        for p in profiles:
            if p['id'] == profile_id:
                return p
    return profiles[0]


def onboard_profile_files(
    profile_id: str,
    uploaded_files: list[tuple[str, bytes]],
    use_llm: bool = False,
) -> dict:
    """Save uploaded historical resumes (.pdf/.md/.txt) into profiles/<id>/uploads and extract style + fact-bank."""
    safe_id = re.sub(r'[^a-zA-Z0-9_-]+', '-', profile_id.strip()) or 'me'
    prof_dir = PROFILES_ROOT / safe_id
    up_dir = prof_dir / 'uploads'
    up_dir.mkdir(parents=True, exist_ok=True)

    saved_paths: list[Path] = []
    for fname, raw_bytes in uploaded_files:
        safe_name = Path(fname).name
        target = up_dir / safe_name
        target.write_bytes(raw_bytes)
        saved_paths.append(target)

    all_inputs = [
        p for p in sorted(up_dir.iterdir())
        if p.is_file() and p.suffix.lower() in ('.pdf', '.md', '.txt')
    ]
    if not all_inputs:
        raise ValueError('未检测到有效的简历文件（支持 .pdf / .md / .txt）。')

    pdfs = [p for p in all_inputs if p.suffix.lower() == '.pdf']
    if pdfs:
        reports = [analyze_single_pdf(p) for p in pdfs]
        style_contract, rules_contract, summary = aggregate_profiles(reports, name=safe_id)
        (prof_dir / 'style-contract.yaml').write_text(
            yaml.safe_dump(style_contract, allow_unicode=True, sort_keys=False), encoding='utf-8'
        )
        if not (prof_dir / 'rules.yaml').exists():
            (prof_dir / 'rules.yaml').write_text(
                yaml.safe_dump(rules_contract, allow_unicode=True, sort_keys=False), encoding='utf-8'
            )
        (prof_dir / 'profile-report.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8'
        )
    else:
        if not (prof_dir / 'style-contract.yaml').exists():
            shutil.copyfile(DEFAULT_STYLE, prof_dir / 'style-contract.yaml')
        if not (prof_dir / 'rules.yaml').exists():
            shutil.copyfile(DEFAULT_RULES, prof_dir / 'rules.yaml')

    ordered = sort_inputs_chronologically(all_inputs)
    docs = [{'name': p.name, 'path': str(p), 'text': read_resume_text(p)} for p in ordered]
    cfg = LLMConfig.try_from_env() if use_llm else None
    if cfg is not None:
        fact_md, merge_report = llm_merge(docs, cfg)
    else:
        fact_md, merge_report = deterministic_merge(docs)

    (prof_dir / 'fact-bank.md').write_text(fact_md, encoding='utf-8')
    (prof_dir / 'fact-merge-report.json').write_text(
        json.dumps(merge_report, ensure_ascii=False, indent=2), encoding='utf-8'
    )

    rules_path = prof_dir / 'rules.yaml'
    if rules_path.exists():
        rules_data = yaml.safe_load(rules_path.read_text(encoding='utf-8')) or {}
        facts_sec = rules_data.setdefault('facts', {})
        banned = list(facts_sec.get('banned_terms') or [])
        superseded = merge_report.get('superseded_terms') or [
            x['token'] for x in merge_report.get('superseded_tokens', [])
        ]
        for term in superseded:
            if term not in banned:
                banned.append(term)
        facts_sec['banned_terms'] = banned
        rules_path.write_text(yaml.safe_dump(rules_data, allow_unicode=True, sort_keys=False), encoding='utf-8')

    return {
        'profile_id': safe_id,
        'uploaded_count': len(saved_paths),
        'total_files': len(all_inputs),
        'pdf_style_extracted': len(pdfs) > 0,
        'merge_mode': merge_report.get('mode'),
    }


def _resolve_auto_llm(cfg: LLMConfig | None, use_auto_llm: bool = True):
    if cfg is not None:
        return (lambda msgs, rf: chat_completion(msgs, cfg, response_format=rf)), 'http_api'
    if not use_auto_llm:
        return None, 'builtin_smart'
    return get_zero_config_llm_backend()


def _extract_baseline_markdown_from_fact_bank(fact_bank_path: Path) -> str:
    """When offline (no API key), extract a valid resume Markdown draft from fact-bank.md."""
    raw = fact_bank_path.read_text(encoding='utf-8')
    marker = '## Authoritative Facts (Latest Baseline)'
    if marker in raw:
        after = raw.split(marker, 1)[1]
        for stop in ('## Superseded Metrics', '## Older Resume Snapshots', '## 补充经历细节'):
            if stop in after:
                after = after.split(stop, 1)[0]
        if after.strip().startswith('# '):
            return after.strip() + '\n'
    return raw.strip() + '\n'


def _build_qa_snapshot(app_dir: Path, tailor_res: dict) -> dict:
    val_path = app_dir / 'qa' / 'validation.json'
    val_data = json.loads(val_path.read_text(encoding='utf-8')) if val_path.exists() else {}
    last_attempt = (tailor_res.get('attempts') or [{}])[-1]
    return {
        'passed': bool(tailor_res.get('passed', False)),
        'pages': val_data.get('pages', last_attempt.get('pages', 1)),
        'fillRatio': last_attempt.get('fillRatio'),
        'overflowPx': last_attempt.get('overflowPx', 0),
        'body_line_count': val_data.get('body_line_count', 0),
        'min_body_line_ratio': val_data.get('min_body_line_ratio', last_attempt.get('min_body_line_ratio', 0.0)),
        'short_body_lines': [
            {'page': x['page'], 'ratio': x['ratio'], 'text': x['text']}
            for x in val_data.get('short_body_lines', [])
        ],
        'errors': last_attempt.get('errors', val_data.get('errors', [])),
        'attempts_count': len(tailor_res.get('attempts', [])),
    }


def create_application_stage0(
    jd_text: str,
    profile_id: str | None = None,
    company_override: str = '',
    role_override: str = '',
    jd_image_bytes: bytes | None = None,
    jd_image_ext: str = '.png',
    llm_config: LLMConfig | None = None,
    max_retries: int = 3,
    use_auto_llm: bool = True,
) -> dict:
    """Stage 0 ONLY: Create application, generate v1 tailored resume + glyph QA. Does NOT run Stage 1/2."""
    if not (jd_text or '').strip():
        raise ValueError('请先填写或粘贴岗位要求。')

    prof = resolve_profile(profile_id)
    llm_fn, backend_kind = _resolve_auto_llm(llm_config, use_auto_llm=use_auto_llm)
    fast_meta_llm = llm_fn if backend_kind in ('http_api', 'ollama') else None

    meta = extract_jd_metadata(jd_text, llm_call=fast_meta_llm)
    company = company_override.strip() or meta['company']
    role = role_override.strip() or meta['role']

    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    short_uid = uuid.uuid4().hex[:6]
    app_id = f'{ts}-{_slugify(company)}-{_slugify(role)}-{short_uid}'
    app_dir = APPLICATIONS_ROOT / app_id
    qa_dir = app_dir / 'qa'
    ver_dir = app_dir / 'versions'
    qa_dir.mkdir(parents=True, exist_ok=True)
    ver_dir.mkdir(parents=True, exist_ok=True)

    (app_dir / 'jd.md').write_text(jd_text.strip() + '\n', encoding='utf-8')
    has_image = False
    if jd_image_bytes:
        img_name = f'jd-upload{jd_image_ext if jd_image_ext.startswith(".") else ".png"}'
        (app_dir / img_name).write_bytes(jd_image_bytes)
        has_image = True

    fact_path = Path(prof['fact_bank'])
    style_path = Path(prof['style'])
    rules_path = Path(prof['rules'])
    pdf_out = app_dir / 'resume.pdf'

    tailor_res = None
    effective_retries = 1 if backend_kind == 'local_cli' else max_retries
    if llm_fn is not None:
        try:
            tailor_res = tailor_and_heal(
                fact_bank_path=fact_path,
                jd_text=jd_text,
                style_path=style_path,
                rules_path=rules_path,
                out_pdf=pdf_out,
                llm_call=llm_fn,
                max_retries=effective_retries,
                qa_dir=qa_dir,
            )
        except Exception:
            tailor_res = None

    if tailor_res is None:
        tailored_md, mappings = smart_local_tailor_resume(
            fact_path.read_text(encoding='utf-8'),
            jd_text,
            meta.get('key_requirements', []),
        )
        md_out = app_dir / 'resume.md'
        html_out = app_dir / 'resume.html'
        md_out.write_text(tailored_md, encoding='utf-8')
        style_data = yaml.safe_load(style_path.read_text(encoding='utf-8'))
        rules_data = yaml.safe_load(rules_path.read_text(encoding='utf-8'))
        build_info = run_render_step(md_out, style_data, rules_data, pdf_out, html_out)
        report = validate(md_out, pdf_out, style_path, rules_path, qa_dir)
        errors = list(report.get('errors', []))
        max_ov = int(style_data.get('layout', {}).get('max_overflow_px', 0))
        ov_px = build_info.get('metrics', {}).get('overflowPx', 0)
        if ov_px > max_ov:
            errors.append(f'Layout overflowPx={ov_px} exceeds {max_ov}')
        tailor_res = {
            'pdf': str(pdf_out),
            'md': str(md_out),
            'html': str(html_out),
            'jd_evidence_mapping': mappings,
            'attempts': [
                {
                    'attempt': 0,
                    'fillRatio': build_info.get('metrics', {}).get('fillRatio'),
                    'overflowPx': ov_px,
                    'pages': report.get('pages'),
                    'min_body_line_ratio': report.get('min_body_line_ratio'),
                    'short_body_lines_count': len(report.get('short_body_lines', [])),
                    'errors': errors,
                }
            ],
            'passed': len(errors) == 0,
        }
    gen_mode = 'local_smart'

    resume_md_text = (app_dir / 'resume.md').read_text(encoding='utf-8')
    qa_snap = _build_qa_snapshot(app_dir, tailor_res)

    # Save v1 snapshot
    shutil.copyfile(app_dir / 'resume.md', ver_dir / 'v1.md')
    shutil.copyfile(pdf_out, ver_dir / 'v1.pdf')
    if (qa_dir / 'render-1.png').exists():
        shutil.copyfile(qa_dir / 'render-1.png', ver_dir / 'v1-render-1.png')

    now_iso = datetime.now().isoformat(timespec='seconds')
    session = {
        'id': app_id,
        'created_at': now_iso,
        'updated_at': now_iso,
        'profile_id': prof['id'],
        'profile_name': prof['name'],
        'company': company,
        'role': role,
        'city': meta.get('city', ''),
        'key_requirements': meta.get('key_requirements', []),
        'has_jd_image': has_image,
        'stage': 'resume_ready',
        'generation_mode': gen_mode,
        'current_version': 1,
        'versions': [
            {
                'version': 1,
                'created_at': now_iso,
                'summary': '生成第一版岗位简历',
                'passed': qa_snap['passed'],
                'fillRatio': qa_snap['fillRatio'],
                'min_body_line_ratio': qa_snap['min_body_line_ratio'],
            }
        ],
        'jd_evidence_mapping': tailor_res.get('jd_evidence_mapping', []),
        'qa': qa_snap,
        'stage1_triggered_at': None,
        'stage2_triggered_at': None,
    }
    (app_dir / 'session.json').write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding='utf-8')
    return get_application(app_id)


def revise_application_stage0(
    app_id: str,
    instruction: str | None = None,
    edited_markdown: str | None = None,
    auto_heal: bool = True,
    llm_config: LLMConfig | None = None,
    max_retries: int = 3,
    use_auto_llm: bool = True,
) -> dict:
    """Secondary modification on the generated resume (natural-language instruction or direct Markdown edit)."""
    app_dir = APPLICATIONS_ROOT / app_id
    sess_path = app_dir / 'session.json'
    if not sess_path.exists():
        raise FileNotFoundError(f'Application not found: {app_id}')

    session = json.loads(sess_path.read_text(encoding='utf-8'))
    prof = resolve_profile(session.get('profile_id'))
    llm_fn, backend_kind = _resolve_auto_llm(llm_config, use_auto_llm=use_auto_llm)
    effective_retries = 1 if backend_kind == 'local_cli' else max_retries

    current_md = (app_dir / 'resume.md').read_text(encoding='utf-8')
    jd_text = (app_dir / 'jd.md').read_text(encoding='utf-8') if (app_dir / 'jd.md').exists() else ''
    qa_dir = app_dir / 'qa'
    pdf_out = app_dir / 'resume.pdf'

    rev_res = revise_and_heal(
        current_md_text=current_md,
        fact_bank_path=Path(prof['fact_bank']),
        style_path=Path(prof['style']),
        rules_path=Path(prof['rules']),
        out_pdf=pdf_out,
        instruction=instruction,
        edited_markdown=edited_markdown,
        jd_text=jd_text,
        llm_call=llm_fn,
        auto_heal=auto_heal,
        max_retries=effective_retries,
        qa_dir=qa_dir,
    )

    qa_snap = _build_qa_snapshot(app_dir, rev_res)
    next_ver = int(session.get('current_version', 1)) + 1
    ver_dir = app_dir / 'versions'
    ver_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(app_dir / 'resume.md', ver_dir / f'v{next_ver}.md')
    shutil.copyfile(pdf_out, ver_dir / f'v{next_ver}.pdf')
    if (qa_dir / 'render-1.png').exists():
        shutil.copyfile(qa_dir / 'render-1.png', ver_dir / f'v{next_ver}-render-1.png')

    now_iso = datetime.now().isoformat(timespec='seconds')
    session['updated_at'] = now_iso
    session['current_version'] = next_ver
    session.setdefault('versions', []).append({
        'version': next_ver,
        'created_at': now_iso,
        'summary': rev_res.get('changes_summary') or (f'AI微调：{instruction[:36]}' if instruction else '手动编辑重排'),
        'passed': qa_snap['passed'],
        'fillRatio': qa_snap['fillRatio'],
        'min_body_line_ratio': qa_snap['min_body_line_ratio'],
    })
    if rev_res.get('jd_evidence_mapping'):
        session['jd_evidence_mapping'] = rev_res['jd_evidence_mapping']
    session['qa'] = qa_snap

    sess_path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding='utf-8')
    return get_application(app_id)


def trigger_application_stage1_intel(
    app_id: str,
    enable_opencli: bool = True,
    llm_config: LLMConfig | None = None,
    evidence_override: dict | None = None,
    use_auto_llm: bool = True,
) -> dict:
    """Stage 1 Trigger: User confirms intent to proceed/interview -> search variant JDs, company status, reviews."""
    app_dir = APPLICATIONS_ROOT / app_id
    sess_path = app_dir / 'session.json'
    if not sess_path.exists():
        raise FileNotFoundError(f'Application not found: {app_id}')

    session = json.loads(sess_path.read_text(encoding='utf-8'))
    llm_fn, _ = _resolve_auto_llm(llm_config, use_auto_llm=use_auto_llm)

    jd_text = (app_dir / 'jd.md').read_text(encoding='utf-8')
    resume_md = (app_dir / 'resume.md').read_text(encoding='utf-8') if (app_dir / 'resume.md').exists() else ''

    intel = run_stage1_intel(
        jd_text=jd_text,
        company=session.get('company'),
        role=session.get('role'),
        current_resume_md=resume_md,
        llm_call=llm_fn,
        enable_opencli=enable_opencli,
        evidence_override=evidence_override,
    )
    intel_md = format_intel_markdown(intel)
    (app_dir / 'intel.json').write_text(json.dumps(intel, ensure_ascii=False, indent=2), encoding='utf-8')
    (app_dir / 'intel.md').write_text(intel_md, encoding='utf-8')

    now_iso = datetime.now().isoformat(timespec='seconds')
    session['updated_at'] = now_iso
    session['stage1_triggered_at'] = now_iso
    if session.get('stage') == 'resume_ready':
        session['stage'] = 'intel_ready'
    sess_path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding='utf-8')
    return get_application(app_id)


def trigger_application_stage2_kit(
    app_id: str,
    llm_config: LLMConfig | None = None,
    auto_run_stage1_if_missing: bool = True,
    use_auto_llm: bool = True,
) -> dict:
    """Stage 2 Trigger: User receives interview intent -> generate the First Interview Emergency Kit."""
    app_dir = APPLICATIONS_ROOT / app_id
    sess_path = app_dir / 'session.json'
    if not sess_path.exists():
        raise FileNotFoundError(f'Application not found: {app_id}')

    if not (app_dir / 'intel.json').exists() and auto_run_stage1_if_missing:
        trigger_application_stage1_intel(app_id, llm_config=llm_config, use_auto_llm=use_auto_llm)

    session = json.loads(sess_path.read_text(encoding='utf-8'))
    prof = resolve_profile(session.get('profile_id'))
    llm_fn, _ = _resolve_auto_llm(llm_config, use_auto_llm=use_auto_llm)

    jd_text = (app_dir / 'jd.md').read_text(encoding='utf-8')
    resume_md = (app_dir / 'resume.md').read_text(encoding='utf-8')
    fact_bank = Path(prof['fact_bank']).read_text(encoding='utf-8')
    rules_data = yaml.safe_load(Path(prof['rules']).read_text(encoding='utf-8')) or {}
    banned_terms = list((rules_data.get('facts') or {}).get('banned_terms') or [])
    intel = (
        json.loads((app_dir / 'intel.json').read_text(encoding='utf-8'))
        if (app_dir / 'intel.json').exists()
        else None
    )

    kit = generate_stage2_emergency_kit(
        company=session.get('company', '目标公司'),
        role=session.get('role', '目标岗位'),
        jd_text=jd_text,
        resume_md=resume_md,
        fact_bank=fact_bank,
        banned_terms=banned_terms,
        intel=intel,
        llm_call=llm_fn,
    )
    kit_md = format_emergency_kit_markdown(kit)
    (app_dir / 'emergency-kit.json').write_text(json.dumps(kit, ensure_ascii=False, indent=2), encoding='utf-8')
    (app_dir / 'emergency-kit.md').write_text(kit_md, encoding='utf-8')

    now_iso = datetime.now().isoformat(timespec='seconds')
    session['updated_at'] = now_iso
    session['stage2_triggered_at'] = now_iso
    session['stage'] = 'kit_ready'
    sess_path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding='utf-8')
    return get_application(app_id)


def list_applications() -> list[dict]:
    if not APPLICATIONS_ROOT.exists():
        return []
    out = []
    for d in sorted(APPLICATIONS_ROOT.iterdir(), reverse=True):
        sp = d / 'session.json'
        if d.is_dir() and sp.exists():
            try:
                s = json.loads(sp.read_text(encoding='utf-8'))
                out.append({
                    'id': s['id'],
                    'company': s.get('company', ''),
                    'role': s.get('role', ''),
                    'city': s.get('city', ''),
                    'stage': s.get('stage', 'resume_ready'),
                    'current_version': s.get('current_version', 1),
                    'qa_passed': bool((s.get('qa') or {}).get('passed', False)),
                    'created_at': s.get('created_at', ''),
                    'updated_at': s.get('updated_at', ''),
                })
            except Exception:
                continue
    return out


def get_application(app_id: str) -> dict:
    app_dir = APPLICATIONS_ROOT / app_id
    sess_path = app_dir / 'session.json'
    if not sess_path.exists():
        raise FileNotFoundError(f'Application not found: {app_id}')

    session = json.loads(sess_path.read_text(encoding='utf-8'))
    jd_text = (app_dir / 'jd.md').read_text(encoding='utf-8') if (app_dir / 'jd.md').exists() else ''
    resume_md = (app_dir / 'resume.md').read_text(encoding='utf-8') if (app_dir / 'resume.md').exists() else ''
    intel = (
        json.loads((app_dir / 'intel.json').read_text(encoding='utf-8'))
        if (app_dir / 'intel.json').exists()
        else None
    )
    intel_md = (app_dir / 'intel.md').read_text(encoding='utf-8') if (app_dir / 'intel.md').exists() else ''
    kit = (
        json.loads((app_dir / 'emergency-kit.json').read_text(encoding='utf-8'))
        if (app_dir / 'emergency-kit.json').exists()
        else None
    )
    kit_md = (
        (app_dir / 'emergency-kit.md').read_text(encoding='utf-8')
        if (app_dir / 'emergency-kit.md').exists()
        else ''
    )

    enc_id = quote(app_id, safe='')
    return {
        **session,
        'jd_text': jd_text,
        'resume_markdown': resume_md,
        'intel': intel,
        'intel_markdown': intel_md,
        'emergency_kit': kit,
        'emergency_kit_markdown': kit_md,
        'urls': {
            'pdf': f'/api/applications/{enc_id}/files/resume.pdf?v={session.get("current_version", 1)}',
            'render_png': f'/api/applications/{enc_id}/files/render-1.png?v={session.get("current_version", 1)}',
            'resume_md': f'/api/applications/{enc_id}/files/resume.md?v={session.get("current_version", 1)}',
            'intel_md': f'/api/applications/{enc_id}/files/intel.md',
            'kit_md': f'/api/applications/{enc_id}/files/emergency-kit.md',
        },
    }
