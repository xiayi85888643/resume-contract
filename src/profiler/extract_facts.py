"""Extract and merge chronological resume facts (latest version overrides older metrics)."""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml
from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / 'src' / 'llm'))
from openai_client import LLMConfig, chat_completion  # noqa: E402

NUMBER_TOKEN_RE = re.compile(
    r'(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?:%|个百分点|万|亿|倍|次|家|所|人|位|篇|份|条|:\s*\d+|\+|w|W|k|K|M)?'
)


def read_resume_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == '.pdf':
        reader = PdfReader(str(path))
        return '\n'.join((p.extract_text() or '').strip() for p in reader.pages).strip()
    return path.read_text(encoding='utf-8').strip()


def sort_inputs_chronologically(paths: list[Path], preserve_order: bool = False) -> list[Path]:
    if preserve_order:
        return list(paths)

    def sort_key(p: Path):
        mtime = p.stat().st_mtime
        m = re.search(r'(?<!\d)(20\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])?(?!\d)', p.name)
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            d = int(m.group(3)) if m.group(3) else 1
            try:
                ts = datetime(y, mo, d).timestamp()
                return (ts, mtime)
            except ValueError:
                pass
        return (mtime, mtime)

    return sorted(paths, key=sort_key)


def extract_metric_tokens(text: str) -> set[str]:
    tokens = set()
    for m in NUMBER_TOKEN_RE.finditer(text):
        tok = re.sub(r'\s+', '', m.group(0))
        # Skip standalone years, YYYY.MM dates, or pure single/two-digit numbers without unit
        if re.fullmatch(r'(19|20)\d{2}(?:\.\d{1,2})?', tok):
            continue
        if re.fullmatch(r'\d{1,2}', tok):
            continue
        if len(tok) >= 2:
            tokens.add(tok)
    return tokens


def deterministic_merge(docs: list[dict]) -> tuple[str, dict]:
    """Fallback/offline merge: newest document is authoritative; older unique metrics flagged as superseded."""
    latest = docs[-1]
    latest_tokens = extract_metric_tokens(latest['text'])

    older_only_tokens = []
    seen_older = set()
    for d in docs[:-1]:
        toks = extract_metric_tokens(d['text'])
        for t in sorted(toks - latest_tokens):
            if t not in seen_older:
                seen_older.add(t)
                older_only_tokens.append({'token': t, 'from_file': d['name']})

    lines = [
        '# Fact Bank (Auto-Merged, Latest Overrides Older)',
        '',
        f'> Authoritative baseline (latest): `{latest["name"]}`',
        f'> Chronological inputs ({len(docs)}): ' + ' -> '.join(f'`{d["name"]}`' for d in docs),
        '',
        '## Authoritative Facts (Latest Baseline)',
        '',
        latest['text'],
        '',
    ]

    if older_only_tokens:
        lines.extend([
            '## Superseded Metrics from Older Resumes (Review Before Reusing)',
            '',
            'The following numeric claims appeared in older resumes but are absent from the latest resume:',
            '',
        ])
        for item in older_only_tokens:
            lines.append(f'- `{item["token"]}` (from `{item["from_file"]}`)')
        lines.append('')

    if len(docs) > 1:
        lines.extend([
            '## Older Resume Snapshots (Reference Only)',
            '',
        ])
        for d in docs[:-1]:
            lines.extend([
                f'### {d["name"]}',
                '```text',
                d['text'][:3000],
                '```',
                '',
            ])

    report = {
        'mode': 'deterministic',
        'chronological_order': [d['name'] for d in docs],
        'authoritative_latest': latest['name'],
        'superseded_tokens': older_only_tokens,
    }
    return '\n'.join(lines), report


def llm_merge(docs: list[dict], config: LLMConfig) -> tuple[str, dict]:
    """Use OpenAI-compatible LLM to merge experiences cleanly with latest-overrides-older policy."""
    timeline_block = []
    for idx, d in enumerate(docs, start=1):
        role_label = 'LATEST (AUTHORITATIVE)' if idx == len(docs) else f'OLDER #{idx}'
        timeline_block.append(f'=== DOCUMENT {idx} [{role_label}]: {d["name"]} ===\n{d["text"]}')

    system_prompt = (
        'You are a strict resume fact-bank archivist. '
        'You merge multiple chronological versions of a candidate\'s resumes into one single-source-of-truth Markdown fact bank.\n'
        'STRICT POLICY:\n'
        '1. Documents are ordered OLDEST -> LATEST. Whenever the same company, role, project, or metric appears in multiple versions with conflicting numbers, dates, or titles, the LATEST document ALWAYS overrides older ones.\n'
        '2. Keep unique verified experiences from older resumes ONLY if they do not contradict the latest resume (e.g., an internship or project omitted from a targeted 1-page latest CV).\n'
        '3. List every superseded/replaced number or claim from older resumes in a separate `## Superseded Metrics (Do Not Use)` section AND include them in JSON metadata so `banned_terms` can guard against regression.\n'
        '4. Output strictly valid JSON with keys: `fact_bank_markdown` (string), `superseded_terms` (array of strings), `core_required_terms` (array of strings like name/phone/email/universities).'
    )

    user_prompt = (
        'Merge the following chronological resumes into a structured `fact-bank.md`:\n\n'
        + '\n\n'.join(timeline_block)
    )

    raw = chat_completion(
        messages=[
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_prompt},
        ],
        config=config,
        response_format={'type': 'json_object'},
    )
    parsed = json.loads(raw)
    report = {
        'mode': 'llm',
        'model': config.model,
        'chronological_order': [d['name'] for d in docs],
        'authoritative_latest': docs[-1]['name'],
        'superseded_terms': parsed.get('superseded_terms', []),
        'core_required_terms': parsed.get('core_required_terms', []),
    }
    return parsed['fact_bank_markdown'], report


def main():
    parser = argparse.ArgumentParser(description='Merge historical resumes into fact-bank.md (latest overrides older).')
    parser.add_argument('--inputs', nargs='+', required=True, type=Path, help='Resume files (.pdf/.md/.txt)')
    parser.add_argument('--out-dir', required=True, type=Path, help='Output profile directory')
    parser.add_argument('--preserve-order', action='store_true', help='Trust CLI input order (oldest -> latest) instead of auto-sorting')
    parser.add_argument('--use-llm', action='store_true', help='Use OpenAI-compatible API for semantic deduplication')
    parser.add_argument('--rules', type=Path, default=None, help='Optional rules.yaml to append superseded terms to banned_terms')
    parser.add_argument('--model', type=str, default=None)
    parser.add_argument('--base-url', type=str, default=None)
    parser.add_argument('--api-key', type=str, default=None)
    args = parser.parse_args()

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

    print(json.dumps({
        'fact_bank': str(fact_path),
        'report': str(report_path),
        **report,
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
