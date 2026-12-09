"""Config-driven hard PDF QA validator for resume-contract."""
import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pdfplumber
import yaml
from PIL import Image, ImageChops
from pypdf import PdfReader

MM_TO_PT = 72.0 / 25.4
BULLET_CHARS = ('•', '\u2022', '\uf0b7')


def compact(text: str) -> str:
    return re.sub(r'\s+', '', text or '')


def strip_md_inline(text: str) -> str:
    s = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    s = s.replace('**', '')
    return s.strip()


def is_meta_line(line: str, para_idx: int) -> bool:
    if para_idx == 1:
        return True
    if para_idx == 2:
        return bool(
            re.search(r'[｜|]|https?://|@', line, re.I)
            or re.match(r'^(意向|期望|Location|Portfolio)', line, re.I)
        )
    return False


def extract_source_structure(source_md: str, education_section: str) -> dict:
    """Extract structural lines and education heads directly from source Markdown."""
    structural_exact = set()
    edu_heads = []
    seen_h2 = False
    para_after_h1 = 0
    current_section = ''

    for raw in source_md.splitlines():
        line = raw.strip()
        if not line or (line.startswith('<!--') and line.endswith('-->')):
            continue
        if line.startswith('- '):
            continue
        h_match = re.match(r'^(#{1,4})\s+(.*)$', line)
        if h_match:
            level = len(h_match.group(1))
            content = h_match.group(2).strip()
            if level == 2:
                seen_h2 = True
                current_section = content
            structural_exact.add(compact(strip_md_inline(content)))
            continue
        if not seen_h2:
            para_after_h1 += 1
            if is_meta_line(line, para_after_h1):
                structural_exact.add(compact(strip_md_inline(line)))
        elif current_section == education_section and line.startswith('**'):
            clean_head = compact(strip_md_inline(line))
            structural_exact.add(clean_head)
            edu_heads.append(clean_head)

    return {
        'structural_exact': structural_exact,
        'edu_heads': edu_heads,
    }


def check_color_tuple(col) -> bool:
    if col is None or isinstance(col, (int, float)):
        return True
    if isinstance(col, (list, tuple)):
        if len(col) == 1:
            return True
        if len(col) == 3:
            return max(col) - min(col) < 1e-4
        if len(col) == 4:
            return col[0] == 0 and col[1] == 0 and col[2] == 0
    return False


def extract_bullet_dot_mids(page, bullet_min_x_pt: float) -> list[float]:
    """Find vertical midpoints of bullet markers (text glyphs or small vector dots)."""
    mids = []
    for c in page.chars:
        if c['text'] in BULLET_CHARS and c['x1'] <= bullet_min_x_pt + 2.0:
            mids.append((c['top'] + c['bottom']) / 2.0)
    for shape in list(page.curves) + list(page.rects):
        w = shape['x1'] - shape['x0']
        h = shape['bottom'] - shape['top']
        if shape['x1'] <= bullet_min_x_pt + 2.0 and 0.5 <= w <= 10.0 and 0.5 <= h <= 10.0:
            mids.append((shape['top'] + shape['bottom']) / 2.0)
    return mids


def group_pdf_lines(
    chars: list,
    bullet_dot_mids: list[float],
    full_width_pt: float,
    bullet_width_pt: float,
    bullet_min_x_pt: float,
    structural_exact: set[str],
    structural_patterns: list[re.Pattern],
) -> list[dict]:
    visible = [c for c in chars if c['text'].strip()]
    visible.sort(key=lambda c: (round(c['top'], 1), c['x0']))
    lines = []
    for c in visible:
        mid = (c['top'] + c['bottom']) / 2.0
        matched = None
        for row in lines:
            if abs(row['mid'] - mid) <= 3.2:
                matched = row
                break
        if matched is None:
            lines.append({'mid': mid, 'top': c['top'], 'bottom': c['bottom'], 'chars': [c]})
        else:
            matched['chars'].append(c)
            matched['top'] = min(matched['top'], c['top'])
            matched['bottom'] = max(matched['bottom'], c['bottom'])

    lines.sort(key=lambda r: r['top'])
    out = []
    for r in lines:
        cs = sorted(r['chars'], key=lambda c: c['x0'])
        line_mid = (r['top'] + r['bottom']) / 2.0
        has_char_dot = any(c['text'] in BULLET_CHARS for c in cs)
        has_vector_dot = any(abs(m - line_mid) <= 4.5 for m in bullet_dot_mids)
        has_bullet_dot = has_char_dot or has_vector_dot
        text_cs = [c for c in cs if c['text'] not in BULLET_CHARS]
        if not text_cs:
            continue
        x0 = min(c['x0'] for c in text_cs)
        x1 = max(c['x1'] for c in text_cs)
        is_bullet_line = has_bullet_dot or (x0 >= bullet_min_x_pt)
        usable = bullet_width_pt if is_bullet_line else full_width_pt
        width_pt = x1 - x0
        ratio = round(width_pt / usable, 4) if usable > 0 else 0.0
        clean_text = ''.join(c['text'] for c in text_cs)
        is_struct = (not is_bullet_line) and (
            compact(clean_text) in structural_exact
            or any(p.search(clean_text.strip()) for p in structural_patterns)
        )
        out.append({
            'kind': 'structural' if is_struct else 'body',
            'is_bullet_line': is_bullet_line,
            'has_bullet_dot': has_bullet_dot,
            'x0': round(x0, 2),
            'x1': round(x1, 2),
            'top': round(r['top'], 2),
            'bottom': round(r['bottom'], 2),
            'width_pt': round(width_pt, 2),
            'usable_pt': round(usable, 2),
            'ratio': ratio,
            'text': clean_text,
        })
    return out


def render_pdf_to_pngs(pdf_path: Path, qa_dir: Path, dpi: int) -> list[Path]:
    """Render PDF pages to PNGs using pypdfium2, PyMuPDF, or pdftoppm."""
    qa_dir.mkdir(parents=True, exist_ok=True)
    rendered = []

    try:
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(str(pdf_path))
        scale = dpi / 72.0
        for idx in range(len(doc)):
            page = doc[idx]
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil().convert('RGB')
            out_path = qa_dir / f'render-{idx + 1}.png'
            pil_img.save(out_path)
            rendered.append(out_path)
        return rendered
    except ImportError:
        pass

    try:
        import pymupdf  # type: ignore

        doc = pymupdf.open(str(pdf_path))
        zoom = dpi / 72.0
        mat = pymupdf.Matrix(zoom, zoom)
        for idx, page in enumerate(doc):
            pix = page.get_pixmap(matrix=mat, alpha=False)
            out_path = qa_dir / f'render-{idx + 1}.png'
            pix.save(str(out_path))
            rendered.append(out_path)
        return rendered
    except ImportError:
        pass

    poppler_bin = os.environ.get('POPPLER_PATH') or shutil.which('pdftoppm')
    if poppler_bin:
        subprocess.run(
            [str(poppler_bin), '-png', '-r', str(dpi), str(pdf_path), str(qa_dir / 'render')],
            check=True,
        )
        return sorted(qa_dir.glob('render-*.png'))

    raise RuntimeError(
        'No PDF rasterizer found. Install pypdfium2 (`pip install pypdfium2`) or poppler (pdftoppm).'
    )


def validate(md_path: Path, pdf_path: Path, style_path: Path, rules_path: Path, qa_dir: Path) -> dict:
    style = yaml.safe_load(style_path.read_text(encoding='utf-8'))
    rules = yaml.safe_load(rules_path.read_text(encoding='utf-8'))
    source_md = md_path.read_text(encoding='utf-8')

    page_cfg = style.get('page', {})
    typo_cfg = style.get('typography', {})
    list_cfg = style.get('list', {})
    layout_cfg = style.get('layout', {})

    facts_cfg = rules.get('facts', {})
    struct_cfg = rules.get('structure', {})
    bullets_cfg = rules.get('bullets', {})
    qa_cfg = rules.get('qa', {})

    page_size = (page_cfg.get('size') or 'A4').upper()
    if page_size == 'A4':
        page_w_mm, expected_w_pt, expected_h_pt = 210.0, 595.28, 841.89
    else:
        page_w_mm, expected_w_pt, expected_h_pt = 215.9, 612.0, 792.0

    padding_mm = page_cfg.get('padding_mm', [8.2, 13.5, 7.8, 13.5])
    pad_right_mm = float(padding_mm[1])
    pad_left_mm = float(padding_mm[3])
    list_pad_mm = float(list_cfg.get('padding_left_mm', 4.2))
    bullet_min_x_offset_mm = float(qa_cfg.get('bullet_min_x_offset_mm', 3.0))

    full_width_pt = (page_w_mm - pad_left_mm - pad_right_mm) * MM_TO_PT
    bullet_width_pt = (page_w_mm - pad_left_mm - pad_right_mm - list_pad_mm) * MM_TO_PT
    bullet_min_x_pt = (pad_left_mm + bullet_min_x_offset_mm) * MM_TO_PT

    qa_dir.mkdir(parents=True, exist_ok=True)
    errors = []

    # 1. Bullet label checks on Markdown source
    if bullets_cfg.get('require_bold_label', False):
        suffix = bullets_cfg.get('label_suffix', '：')
        max_chars = int(bullets_cfg.get('max_label_chars', 6))
        forbid_re_str = bullets_cfg.get('forbidden_label_chars_regex', '')
        forbid_re = re.compile(forbid_re_str) if forbid_re_str else None
        labels = re.findall(r'^- \*\*([^*]+)\*\*', source_md, flags=re.M)
        for lb in labels:
            if suffix and not lb.endswith(suffix):
                errors.append(f'Label missing suffix "{suffix}": {lb}')
            core = lb[:-len(suffix)] if (suffix and lb.endswith(suffix)) else lb
            if len(core) > max_chars:
                errors.append(f'Label exceeds {max_chars} chars: {lb}')
            if forbid_re and forbid_re.search(core):
                errors.append(f'Label contains forbidden char/conjunction: {lb}')

    # 2. PDF metadata, pages, fonts, links, text extraction
    reader = PdfReader(str(pdf_path))
    max_pages = int(page_cfg.get('max_pages', 1))
    if len(reader.pages) > max_pages:
        errors.append(f'Expected at most {max_pages} page(s), got {len(reader.pages)}')

    fonts = {}
    links = []
    page_texts = []
    for idx, p in enumerate(reader.pages):
        w = float(p.mediabox.width)
        h = float(p.mediabox.height)
        if abs(w - expected_w_pt) > 1.5 or abs(h - expected_h_pt) > 1.5:
            errors.append(f'Page {idx + 1} size mismatch for {page_size}: {w:.2f}x{h:.2f}')
        t = p.extract_text() or ''
        page_texts.append(t)
        if '\ufffd' in t:
            errors.append(f'Page {idx + 1} contains replacement char U+FFFD')
        for ref in p.get('/Annots', []):
            obj = ref.get_object()
            act = obj.get('/A', {})
            if act.get('/URI'):
                links.append({'page': idx + 1, 'uri': str(act['/URI'])})
        res = p.get('/Resources') or {}
        fdict = res.get('/Font') or {}
        for fname, fref in fdict.items():
            fobj = fref.get_object()
            desc = fobj.get('/DescendantFonts')
            base = desc[0].get_object() if desc else fobj
            fd = base.get('/FontDescriptor')
            fd = fd.get_object() if fd else {}
            fonts[str(fobj.get('/BaseFont', fname))] = any(
                k in fd for k in ['/FontFile', '/FontFile2', '/FontFile3']
            )

    if typo_cfg.get('require_fonts_embedded', True):
        if not fonts or not all(fonts.values()):
            errors.append(f'Unembedded fonts: {fonts}')

    req_font_sub = typo_cfg.get('required_font_substring') or ''
    if req_font_sub and not all(req_font_sub in k for k in fonts):
        errors.append(f'Unexpected font family (expected "{req_font_sub}"): {fonts}')

    link_uris = {l['uri'] for l in links}
    for req_link in facts_cfg.get('required_links', []):
        if req_link not in link_uris:
            errors.append(f'Missing required clickable link: {req_link} (found: {links})')

    full_text = '\n'.join(page_texts)
    (qa_dir / 'extracted.txt').write_text(full_text, encoding='utf-8')

    compact_full = compact(full_text)
    for req in facts_cfg.get('required_terms', []):
        if compact(req) not in compact_full:
            errors.append(f'Missing required term: {req}')
    for ban in facts_cfg.get('banned_terms', []):
        if compact(ban) in compact_full:
            errors.append(f'Hit banned term: {ban}')

    if qa_cfg.get('check_cjk_text_order', True):
        src_clean = re.sub(r'<!--.*?-->', '', source_md, flags=re.S)
        src_clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', src_clean)
        han = lambda s: ''.join(re.findall(r'[\u4e00-\u9fff]', s))
        if han(src_clean) != han(full_text):
            errors.append('CJK character order mismatch between source MD and extracted PDF text')

    sec_order = struct_cfg.get('section_order', [])
    if sec_order:
        positions = []
        for sec in sec_order:
            if sec not in full_text:
                errors.append(f'Missing section heading: {sec}')
            else:
                positions.append(full_text.index(sec))
        if len(positions) == len(sec_order) and positions != sorted(positions):
            errors.append(f'Wrong section order for {sec_order}: {positions}')

    sub_order = struct_cfg.get('experience_subsection_order', [])
    if sub_order:
        sub_pos = []
        for sub in sub_order:
            if sub not in full_text:
                errors.append(f'Missing experience subsection: {sub}')
            else:
                sub_pos.append(full_text.index(sub))
        if len(sub_pos) == len(sub_order) and sub_pos != sorted(sub_pos):
            errors.append(f'Wrong experience subsection order for {sub_order}: {sub_pos}')

    # 3. Glyph-level line ratios, grayscale vector checks, structural line rules
    education_section = struct_cfg.get('education_section', '教育背景')
    src_struct = extract_source_structure(source_md, education_section)
    struct_patterns = [re.compile(p) for p in qa_cfg.get('structural_line_patterns', [])]

    min_ratio = float(qa_cfg.get('min_body_line_ratio', 0.55))
    clip_margin = float(layout_cfg.get('vertical_clip_margin_pt', 14.0))
    grayscale_only = bool(page_cfg.get('grayscale_only', True))
    line_limits = struct_cfg.get('line_limits', {})
    edu_body_lines = line_limits.get('edu_entry_body_lines')
    single_line_headers = line_limits.get('single_line_bullets_for_headers', [])

    page_line_reports = []
    short_body_lines = []
    non_gray_objects = []

    with pdfplumber.open(str(pdf_path)) as pdf:
        for p_idx, page in enumerate(pdf.pages):
            if grayscale_only:
                for c in page.chars:
                    if not check_color_tuple(c.get('non_stroking_color')):
                        non_gray_objects.append(
                            {'page': p_idx + 1, 'type': 'char', 'color': c.get('non_stroking_color')}
                        )
                for ln in page.lines:
                    if not check_color_tuple(ln.get('stroking_color')):
                        non_gray_objects.append(
                            {'page': p_idx + 1, 'type': 'line', 'color': ln.get('stroking_color')}
                        )

            bullet_dot_mids = extract_bullet_dot_mids(page, bullet_min_x_pt)
            lines = group_pdf_lines(
                page.chars,
                bullet_dot_mids,
                full_width_pt,
                bullet_width_pt,
                bullet_min_x_pt,
                src_struct['structural_exact'],
                struct_patterns,
            )

            for l in lines:
                if l['kind'] == 'body' and l['ratio'] < min_ratio:
                    short_body_lines.append({'page': p_idx + 1, **l})
                if l['bottom'] > expected_h_pt - clip_margin or l['top'] < clip_margin:
                    errors.append(f'Page {p_idx + 1} vertical clipping risk: {l["text"]}')

            # Single-line bullet constraint for specified headers (e.g. internships)
            for hdr_kw in single_line_headers:
                for idx_l, l in enumerate(lines):
                    if hdr_kw in l['text']:
                        if idx_l + 1 >= len(lines) or not lines[idx_l + 1]['is_bullet_line']:
                            errors.append(f'Page {p_idx + 1} "{hdr_kw}" missing bullet: {l["text"]}')
                        else:
                            j = idx_l + 1
                            while j < len(lines) and lines[j]['is_bullet_line']:
                                if not lines[j]['has_bullet_dot']:
                                    errors.append(
                                        f'Page {p_idx + 1} "{hdr_kw}" bullet wrapped >1 line: {lines[j]["text"]}'
                                    )
                                j += 1

            # Education entry body-line limit
            if edu_body_lines is not None:
                expected_body = int(edu_body_lines)
                for edu_head in src_struct['edu_heads']:
                    matches = [i for i, l in enumerate(lines) if compact(l['text']) == edu_head]
                    for m_i in matches:
                        body_count = 0
                        k = m_i + 1
                        while k < len(lines) and lines[k]['kind'] == 'body' and not lines[k]['is_bullet_line']:
                            body_count += 1
                            k += 1
                        if body_count != expected_body:
                            errors.append(
                                f'Page {p_idx + 1} education entry "{edu_head}" expected {expected_body} body line(s), got {body_count}'
                            )

            page_line_reports.append({'page': p_idx + 1, 'lines': lines})

    if grayscale_only and non_gray_objects:
        errors.append(f'Non-grayscale vector objects: {non_gray_objects[:5]}')
    if short_body_lines:
        errors.append(f'{len(short_body_lines)} body line(s) < {int(min_ratio * 100)}% width')

    # 4. Render PNG & pixel-level grayscale verification
    dpi = int(qa_cfg.get('render_dpi', 160))
    rendered_pngs = render_pdf_to_pngs(pdf_path, qa_dir, dpi)
    if grayscale_only:
        max_delta = int(page_cfg.get('grayscale_max_delta', 2))
        for png_path in rendered_pngs:
            img = Image.open(png_path).convert('RGB')
            rg = ImageChops.difference(img.getchannel('R'), img.getchannel('G')).getextrema()[1]
            gb = ImageChops.difference(img.getchannel('G'), img.getchannel('B')).getextrema()[1]
            rb = ImageChops.difference(img.getchannel('R'), img.getchannel('B')).getextrema()[1]
            if max(rg, gb, rb) > max_delta:
                errors.append(
                    f'PNG {png_path.name} exceeds grayscale delta {max_delta} (rg={rg}, gb={gb}, rb={rb})'
                )

    body_ratios = [l['ratio'] for pr in page_line_reports for l in pr['lines'] if l['kind'] == 'body']
    report = {
        'pdf': str(pdf_path),
        'pages': len(reader.pages),
        'fonts': fonts,
        'links': links,
        'body_line_count': len(body_ratios),
        'min_body_line_ratio': min(body_ratios) if body_ratios else 0.0,
        'short_body_lines': short_body_lines,
        'renders': [str(p) for p in rendered_pngs],
        'errors': errors,
        'page_lines': page_line_reports,
    }
    (qa_dir / 'validation.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    return report


def main():
    parser = argparse.ArgumentParser(description='Hard PDF QA validator for resume-contract.')
    parser.add_argument('--md', required=True, type=Path, help='Source Markdown path')
    parser.add_argument('--pdf', required=True, type=Path, help='Generated PDF path')
    parser.add_argument('--style', required=True, type=Path, help='style-contract.yaml path')
    parser.add_argument('--rules', required=True, type=Path, help='rules.yaml path')
    parser.add_argument('--qa-dir', type=Path, default=None, help='QA output directory')
    args = parser.parse_args()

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
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if report['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
