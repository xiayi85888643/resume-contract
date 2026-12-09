"""Historical PDF style & layout DNA extractor for resume-contract."""
import argparse
import collections
import json
import re
import statistics
from pathlib import Path

import pdfplumber
import yaml
from pypdf import PdfReader

PT_TO_MM = 25.4 / 72.0
MM_TO_PT = 72.0 / 25.4
BULLET_CHARS = ('•', '\u2022', '\uf0b7')


def color_to_hex(col) -> str | None:
    if col is None:
        return None
    if isinstance(col, (int, float)):
        v = max(0, min(255, round(float(col) * 255)))
        return f'#{v:02x}{v:02x}{v:02x}'
    if isinstance(col, (list, tuple)):
        if len(col) == 1:
            v = max(0, min(255, round(float(col[0]) * 255)))
            return f'#{v:02x}{v:02x}{v:02x}'
        if len(col) == 3:
            r, g, b = (max(0, min(255, round(float(c) * 255))) for c in col)
            return f'#{r:02x}{g:02x}{b:02x}'
        if len(col) == 4:
            # CMYK -> approximate RGB
            c, m, y, k = (float(v) for v in col)
            r = round(255 * (1 - c) * (1 - k))
            g = round(255 * (1 - m) * (1 - k))
            b = round(255 * (1 - y) * (1 - k))
            return f'#{max(0, min(255, r)):02x}{max(0, min(255, g)):02x}{max(0, min(255, b)):02x}'
    return None


def is_grayscale_color(col) -> bool:
    if col is None or isinstance(col, (int, float)):
        return True
    if isinstance(col, (list, tuple)):
        if len(col) == 1:
            return True
        if len(col) == 3:
            return max(col) - min(col) < 0.015
        if len(col) == 4:
            return col[0] == 0 and col[1] == 0 and col[2] == 0
    return False


def clean_font_family(fontname: str) -> str:
    # Strip PDF subset prefix like AAAAAA+
    name = re.sub(r'^[A-Z]{6}\+', '', fontname or '')
    name = re.sub(r'[-,](Bold|Regular|Italic|Light|Medium|Semibold).*$', '', name, flags=re.I)
    return name.strip()


def map_css_font_stack(primary_family: str) -> tuple[str, str]:
    low = primary_family.lower()
    if 'yahei' in low:
        return "'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', sans-serif", 'YaHei'
    if 'pingfang' in low:
        return "'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif", 'PingFang'
    if 'notosans' in low or 'noto sans' in low:
        return "'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif", 'Noto'
    if 'simhei' in low:
        return "'SimHei', 'Microsoft YaHei', sans-serif", 'SimHei'
    if 'simsun' in low:
        return "'SimSun', 'Noto Serif CJK SC', serif", 'SimSun'
    if primary_family:
        return f"'{primary_family}', 'Microsoft YaHei', sans-serif", primary_family
    return "'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', sans-serif", ''


def group_chars_into_lines(page) -> list[dict]:
    visible = [c for c in page.chars if c['text'].strip()]
    visible.sort(key=lambda c: (round(c['top'], 1), c['x0']))
    rows = []
    for c in visible:
        mid = (c['top'] + c['bottom']) / 2.0
        matched = None
        for row in rows:
            if abs(row['mid'] - mid) <= 3.2:
                matched = row
                break
        if matched is None:
            rows.append({'mid': mid, 'top': c['top'], 'bottom': c['bottom'], 'chars': [c]})
        else:
            matched['chars'].append(c)
            matched['top'] = min(matched['top'], c['top'])
            matched['bottom'] = max(matched['bottom'], c['bottom'])

    rows.sort(key=lambda r: r['top'])

    # Bullet markers (glyph or vector dots)
    bullet_mids = []
    for c in page.chars:
        if c['text'] in BULLET_CHARS:
            bullet_mids.append((c['top'] + c['bottom']) / 2.0)
    for shape in list(page.curves) + list(page.rects):
        w = shape['x1'] - shape['x0']
        h = shape['bottom'] - shape['top']
        if 0.5 <= w <= 10.0 and 0.5 <= h <= 10.0:
            bullet_mids.append((shape['top'] + shape['bottom']) / 2.0)

    out = []
    for r in rows:
        cs = sorted(r['chars'], key=lambda c: c['x0'])
        line_mid = (r['top'] + r['bottom']) / 2.0
        has_char_dot = any(c['text'] in BULLET_CHARS for c in cs)
        text_cs = [c for c in cs if c['text'] not in BULLET_CHARS]
        if not text_cs:
            continue
        x0 = min(c['x0'] for c in text_cs)
        x1 = max(c['x1'] for c in text_cs)
        has_vector_dot = any(
            abs(m - line_mid) <= 4.5 for m in bullet_mids
        )
        # Check if bullet marker sits to the left of text_cs
        has_dot = has_char_dot or (
            has_vector_dot
            and any(
                (shape['x1'] <= x0 + 1.0)
                and abs(((shape['top'] + shape['bottom']) / 2.0) - line_mid) <= 4.5
                for shape in list(page.curves) + list(page.rects)
                if 0.5 <= (shape['x1'] - shape['x0']) <= 10.0 and 0.5 <= (shape['bottom'] - shape['top']) <= 10.0
            )
        )
        sizes = [round(c['size'], 1) for c in text_cs]
        dom_size = collections.Counter(sizes).most_common(1)[0][0]
        bold_chars = sum(1 for c in text_cs if 'bold' in (c.get('fontname') or '').lower())
        is_all_bold = bold_chars >= len(text_cs) * 0.85
        text = ''.join(c['text'] for c in text_cs)
        out.append({
            'x0': x0,
            'x1': x1,
            'top': r['top'],
            'bottom': r['bottom'],
            'mid': line_mid,
            'size': dom_size,
            'is_all_bold': is_all_bold,
            'has_dot': has_dot,
            'text': text,
            'chars': text_cs,
        })
    return out


def extract_horizontal_dividers(page, page_width_pt: float) -> list[dict]:
    dividers = []
    for ln in page.lines:
        w = abs(ln['x1'] - ln['x0'])
        h = abs(ln['bottom'] - ln['top'])
        if w >= page_width_pt * 0.4 and h <= 3.0:
            col = ln.get('stroking_color')
            dividers.append({
                'x0': min(ln['x0'], ln['x1']),
                'x1': max(ln['x0'], ln['x1']),
                'top': min(ln['top'], ln['bottom']),
                'bottom': max(ln['top'], ln['bottom']),
                'thickness_pt': max(round(ln.get('linewidth') or h or 0.6, 2), 0.3),
                'color_hex': color_to_hex(col) or '#666666',
                'raw_color': col,
            })
    for rc in page.rects:
        w = rc['x1'] - rc['x0']
        h = rc['bottom'] - rc['top']
        if w >= page_width_pt * 0.4 and 0.1 <= h <= 3.0:
            col = rc.get('non_stroking_color') or rc.get('stroking_color')
            hex_c = color_to_hex(col)
            if hex_c and hex_c != '#ffffff':
                dividers.append({
                    'x0': rc['x0'],
                    'x1': rc['x1'],
                    'top': rc['top'],
                    'bottom': rc['bottom'],
                    'thickness_pt': round(h, 2),
                    'color_hex': hex_c,
                    'raw_color': col,
                })
    dividers.sort(key=lambda d: d['top'])
    return dividers


def detect_columns(lines: list[dict], page_width_pt: float) -> int:
    # Look at x0 distribution of non-header lines (below top 15%)
    content = [l for l in lines if len(l['text']) >= 4]
    if len(content) < 6:
        return 1
    left_band = [l for l in content if l['x1'] < page_width_pt * 0.52]
    right_band = [l for l in content if l['x0'] > page_width_pt * 0.35 and (l['x1'] - l['x0']) < page_width_pt * 0.6]
    # Check vertical overlap between narrow left-band and right-band items
    overlaps = 0
    for lb in left_band:
        for rb in right_band:
            if abs(lb['mid'] - rb['mid']) <= 8.0:
                overlaps += 1
    return 2 if overlaps >= 3 else 1


def analyze_single_pdf(pdf_path: Path) -> dict:
    reader = PdfReader(str(pdf_path))
    num_pages = len(reader.pages)

    fonts_embedded = {}
    font_families = collections.Counter()
    text_colors = collections.Counter()
    non_gray_count = 0

    all_pages_lines = []
    all_dividers = []

    with pdfplumber.open(str(pdf_path)) as pdf:
        first_pg = pdf.pages[0]
        page_w_pt = float(first_pg.width)
        page_h_pt = float(first_pg.height)
        is_a4 = abs(page_w_pt - 595.28) < 5.0 and abs(page_h_pt - 841.89) < 5.0
        page_size = 'A4' if is_a4 else ('Letter' if abs(page_w_pt - 612.0) < 5.0 else f'{round(page_w_pt)}x{round(page_h_pt)}')

        for p_idx, pg in enumerate(pdf.pages):
            lines = group_chars_into_lines(pg)
            dividers = extract_horizontal_dividers(pg, page_w_pt)
            all_pages_lines.append((p_idx, lines))
            all_dividers.extend([(p_idx, d) for d in dividers])

            for c in pg.chars:
                if not c['text'].strip():
                    continue
                fam = clean_font_family(c.get('fontname', ''))
                if fam:
                    font_families[fam] += 1
                col = c.get('non_stroking_color')
                hx = color_to_hex(col)
                if hx:
                    text_colors[hx] += 1
                if not is_grayscale_color(col):
                    non_gray_count += 1

    # Embedded fonts check via pypdf
    for p in reader.pages:
        res = p.get('/Resources') or {}
        fdict = res.get('/Font') or {}
        for fname, fref in fdict.items():
            fobj = fref.get_object()
            desc = fobj.get('/DescendantFonts')
            base = desc[0].get_object() if desc else fobj
            fd = base.get('/FontDescriptor')
            fd = fd.get_object() if fd else {}
            fonts_embedded[str(fobj.get('/BaseFont', fname))] = any(
                k in fd for k in ['/FontFile', '/FontFile2', '/FontFile3']
            )

    p0_lines = all_pages_lines[0][1] if all_pages_lines else []
    p0_dividers = [d for pid, d in all_dividers if pid == 0]

    # Margins from page 0 content + dividers
    all_x0 = [l['x0'] for l in p0_lines] + [d['x0'] for d in p0_dividers]
    all_x1 = [l['x1'] for l in p0_lines] + [d['x1'] for d in p0_dividers]
    all_top = [l['top'] for l in p0_lines]
    all_bottom = [l['bottom'] for _, lines in all_pages_lines for l in lines]

    pad_left_mm = round((min(all_x0) if all_x0 else 38.0) * PT_TO_MM, 1)
    pad_right_mm = round((page_w_pt - max(all_x1) if all_x1 else 38.0) * PT_TO_MM, 1)
    pad_top_mm = round((min(all_top) if all_top else 23.0) * PT_TO_MM, 1)
    # Estimate bottom margin; if page has generous trailing whitespace, mirror top padding
    last_lines = all_pages_lines[-1][1] if all_pages_lines else []
    last_bottom = max((l['bottom'] for l in last_lines), default=page_h_pt - 22.0)
    raw_bottom_mm = (page_h_pt - last_bottom) * PT_TO_MM
    pad_bottom_mm = round(pad_top_mm if raw_bottom_mm > 22.0 else max(6.0, raw_bottom_mm), 1)

    # Detect H1 (largest font character in top 22% of page 0)
    top_lines = [l for l in p0_lines if l['top'] <= page_h_pt * 0.22]
    if top_lines:
        h1_line = max(top_lines, key=lambda l: max(c['size'] for c in l['chars']))
        h1_size = round(max(c['size'] for c in h1_line['chars']), 1)
    else:
        h1_line = p0_lines[0] if p0_lines else None
        h1_size = h1_line['size'] if h1_line else 19.5

    # Detect H2 sections via dividers immediately below a heading line
    h2_lines = []
    for p_idx, lines in all_pages_lines:
        divs = [d for pid, d in all_dividers if pid == p_idx]
        for l in lines:
            if h1_line and id(l) == id(h1_line):
                continue
            txt = l['text'].strip()
            if len(txt) > 20 or txt.endswith(('。', '.', '；', ';')):
                continue
            for d in divs:
                gap = d['top'] - l['bottom']
                if -2.0 <= gap <= 8.0 and (l['is_all_bold'] or l['size'] > 9.5):
                    h2_lines.append((p_idx, l, d))
                    break

    section_order = [item[1]['text'].strip() for item in h2_lines]
    h2_sizes = [item[1]['size'] for item in h2_lines]
    h2_size = round(statistics.median(h2_sizes), 1) if h2_sizes else 11.0

    # Base font size: mode size among lines that are NOT h1 and NOT h2 (prefer bullet lines or multi-line body)
    all_flat_lines = [l for _, lines in all_pages_lines for l in lines]
    h2_ids = {id(item[1]) for item in h2_lines}
    non_heading_sizes = collections.Counter()
    for l in all_flat_lines:
        if id(l) == id(h1_line) or id(l) in h2_ids:
            continue
        if len(l['text']) >= 10:
            non_heading_sizes[l['size']] += len(l['text'])
    base_size = non_heading_sizes.most_common(1)[0][0] if non_heading_sizes else 10.0

    # Meta lines & summary between h1 and first h2
    first_h2_top = h2_lines[0][1]['top'] if (h2_lines and h2_lines[0][0] == 0) else page_h_pt * 0.3
    header_body = [
        l for l in p0_lines
        if h1_line and l['top'] > h1_line['bottom'] and l['top'] < first_h2_top and id(l) not in h2_ids
    ]
    meta_sizes = [
        l['size'] for l in header_body
        if re.search(r'[｜|@]|https?://|\d{3}[- ]\d{4}', l['text'], re.I) or l['size'] < base_size
    ]
    meta_size = round(statistics.median(meta_sizes), 1) if meta_sizes else round(max(8.0, base_size - 0.8), 1)
    summary_sizes = [
        l['size'] for l in header_body
        if not re.search(r'[｜|@]|https?://|\d{3}[- ]\d{4}', l['text'], re.I) and len(l['text']) >= 20
    ]
    summary_size = round(statistics.median(summary_sizes), 1) if summary_sizes else round(max(8.5, base_size - 0.2), 1)

    # H3 / H4 sizes: bold non-bullet lines below first H2
    subhead_sizes = sorted(
        {
            l['size'] for l in all_flat_lines
            if id(l) != id(h1_line) and id(l) not in h2_ids and l['is_all_bold'] and not l['has_dot'] and len(l['text']) <= 35
        },
        reverse=True,
    )
    h3_size = subhead_sizes[0] if subhead_sizes else round(max(8.5, base_size - 0.2), 1)
    h4_size = subhead_sizes[1] if len(subhead_sizes) > 1 else round(max(8.0, h3_size - 0.3), 1)

    # Estimate line height from consecutive wrapped bullet/body lines of base_size
    line_ratios = []
    for _, lines in all_pages_lines:
        for i in range(len(lines) - 1):
            a, b = lines[i], lines[i + 1]
            if a['size'] == base_size and b['size'] == base_size and not b['has_dot'] and abs(a['x0'] - b['x0']) < 4.0:
                dy = b['mid'] - a['mid']
                if 1.05 * base_size <= dy <= 1.8 * base_size:
                    line_ratios.append(dy / base_size)
    line_height = round(statistics.median(line_ratios), 2) if line_ratios else 1.36

    # Bullet indent
    min_x0_pt = min(all_x0) if all_x0 else 38.0
    bullet_x0s = [l['x0'] for l in all_flat_lines if l['has_dot']]
    list_pad_mm = round((statistics.median(bullet_x0s) - min_x0_pt) * PT_TO_MM, 2) if bullet_x0s else 4.2
    list_pad_mm = max(2.5, min(8.0, list_pad_mm))

    # Divider style
    div_colors = collections.Counter(d['color_hex'] for _, d in all_dividers)
    div_thickness = [d['thickness_pt'] for _, d in all_dividers]
    divider_color = div_colors.most_common(1)[0][0] if div_colors else '#666666'
    border_pt = round(statistics.median(div_thickness), 2) if div_thickness else 0.6

    # Dominant text color & font
    dom_text_color = text_colors.most_common(1)[0][0] if text_colors else '#000000'
    dom_font_family = font_families.most_common(1)[0][0] if font_families else 'MicrosoftYaHei'
    css_font, font_sub = map_css_font_stack(dom_font_family)

    # Body line-width ratio telemetry (exclude H1, meta lines, H2, and bold subheadings)
    meta_ids = {
        id(l) for l in header_body
        if re.search(r'[｜|@]|https?://|\d{3}[- ]\d{4}', l['text'], re.I) or l['size'] < base_size
    }
    usable_full_pt = max(100.0, (max(all_x1) - min_x0_pt) if (all_x0 and all_x1) else (page_w_pt - 76.0))
    usable_bullet_pt = max(100.0, usable_full_pt - list_pad_mm * MM_TO_PT)
    body_ratios = []
    for l in all_flat_lines:
        if id(l) == id(h1_line) or id(l) in meta_ids or id(l) in h2_ids or (l['is_all_bold'] and not l['has_dot']):
            continue
        is_bul = l['has_dot'] or (l['x0'] - min_x0_pt >= 2.5 * MM_TO_PT)
        usable = usable_bullet_pt if is_bul else usable_full_pt
        body_ratios.append(round((l['x1'] - l['x0']) / usable, 4))

    cols = detect_columns(p0_lines, page_w_pt)

    return {
        'file': str(pdf_path),
        'page_size': page_size,
        'pages': num_pages,
        'columns': cols,
        'padding_mm': [pad_top_mm, pad_right_mm, pad_bottom_mm, pad_left_mm],
        'text_color': dom_text_color,
        'divider_color': divider_color,
        'border_bottom_pt': border_pt,
        'grayscale_only': non_gray_count == 0 and all(is_grayscale_color(d['raw_color']) for _, d in all_dividers),
        'primary_font_family': dom_font_family,
        'css_font_family': css_font,
        'required_font_substring': font_sub,
        'all_fonts_embedded': bool(fonts_embedded) and all(fonts_embedded.values()),
        'base_font_size_pt': base_size,
        'line_height': line_height,
        'h1_size_pt': h1_size,
        'h2_size_pt': h2_size,
        'h3_size_pt': h3_size,
        'h4_size_pt': h4_size,
        'meta_size_pt': meta_size,
        'summary_size_pt': summary_size,
        'list_padding_left_mm': list_pad_mm,
        'section_order': section_order,
        'observed_body_lines': len(body_ratios),
        'observed_min_body_ratio': min(body_ratios) if body_ratios else 0.0,
        'observed_median_body_ratio': round(statistics.median(body_ratios), 4) if body_ratios else 0.0,
    }


def aggregate_profiles(reports: list[dict], name: str = 'extracted-style') -> tuple[dict, dict, dict]:
    """Aggregate 1..N per-PDF style measurements into style-contract.yaml, rules.yaml, and summary."""
    med = lambda key, default=0.0: round(statistics.median([r[key] for r in reports]), 2) if reports else default
    mode = lambda key, default='': collections.Counter(r[key] for r in reports).most_common(1)[0][0] if reports else default

    pad_top = round(statistics.median([r['padding_mm'][0] for r in reports]), 1)
    pad_right = round(statistics.median([r['padding_mm'][1] for r in reports]), 1)
    pad_bottom = round(statistics.median([r['padding_mm'][2] for r in reports]), 1)
    pad_left = round(statistics.median([r['padding_mm'][3] for r in reports]), 1)
    # Clamp bottom padding to sensible printable minimum if last page was near-full
    pad_bottom = max(7.0, min(18.0, pad_bottom))

    base_pt = round(statistics.median([r['base_font_size_pt'] for r in reports]), 1)
    h1_pt = round(statistics.median([r['h1_size_pt'] for r in reports]), 1)
    h2_pt = round(statistics.median([r['h2_size_pt'] for r in reports]), 1)
    h3_pt = round(statistics.median([r['h3_size_pt'] for r in reports]), 1)
    h4_pt = round(statistics.median([r['h4_size_pt'] for r in reports]), 1)
    meta_pt = round(statistics.median([r['meta_size_pt'] for r in reports]), 1)
    summary_pt = round(statistics.median([r['summary_size_pt'] for r in reports]), 1)
    line_height = round(statistics.median([r['line_height'] for r in reports]), 2)

    page_size = mode('page_size', 'A4')
    if page_size not in ('A4', 'Letter'):
        page_size = 'A4'
    max_pages = max(r['pages'] for r in reports)
    grayscale_only = all(r['grayscale_only'] for r in reports)

    # Consensus section_order from the PDF with the most recognized sections (or mode)
    non_empty_orders = [tuple(r['section_order']) for r in reports if r['section_order']]
    if non_empty_orders:
        consensus_sections = list(collections.Counter(non_empty_orders).most_common(1)[0][0])
    else:
        consensus_sections = ['教育背景', '工作经历', '相关项目与实习', '技能']

    style_contract = {
        'version': 1,
        'name': name,
        'description': f'Reverse-engineered style contract from {len(reports)} historical PDF resume(s).',
        'page': {
            'size': page_size,
            'max_pages': max_pages,
            'padding_mm': [pad_top, pad_right, pad_bottom, pad_left],
            'background': '#ffffff',
            'text_color': mode('text_color', '#000000'),
            'divider_color': mode('divider_color', '#666666'),
            'grayscale_only': grayscale_only,
            'grayscale_max_delta': 2,
        },
        'typography': {
            'font_family': mode('css_font_family', "'Microsoft YaHei', sans-serif"),
            'required_font_substring': mode('required_font_substring', ''),
            'require_fonts_embedded': all(r['all_fonts_embedded'] for r in reports),
            'base_font_size_pt': base_pt,
            'line_height': line_height,
            'elements': {
                'h1': {
                    'size_pt': h1_pt,
                    'line_height': 1.12,
                    'margin_mm': [0, 0, 1.0, 0],
                    'letter_spacing_pt': 0.5,
                },
                'meta': {
                    'size_pt': meta_pt,
                    'line_height': 1.28,
                    'margin_mm': [0, 0, 0.35, 0],
                },
                'summary': {
                    'size_pt': summary_pt,
                    'line_height': 1.38,
                    'margin_mm': [1.15, 0, 1.25, 0],
                },
                'h2': {
                    'size_pt': h2_pt,
                    'line_height': 1.20,
                    'margin_mm': [1.65, 0, 0.75, 0],
                    'padding_bottom_mm': 0.45,
                    'border_bottom_pt': round(statistics.median([r['border_bottom_pt'] for r in reports]), 2),
                },
                'h3': {
                    'size_pt': h3_pt,
                    'line_height': 1.28,
                    'margin_mm': [1.1, 0, 0.35, 0],
                },
                'h4': {
                    'size_pt': h4_pt,
                    'line_height': 1.24,
                    'margin_mm': [0.85, 0, 0.3, 0],
                },
                'edu_head': {
                    'size_pt': round(max(8.0, base_pt - 0.3), 1),
                    'line_height': 1.30,
                    'margin_mm': [0.55, 0, 0.08, 0],
                },
                'edu_body': {
                    'size_pt': round(max(8.0, base_pt - 0.5), 1),
                    'line_height': 1.32,
                    'margin_mm': [0, 0, 0.55, 0],
                },
            },
        },
        'list': {
            'padding_left_mm': round(med('list_padding_left_mm', 4.2), 2),
            'item_margin_mm': [0.78, 0],
            'item_padding_left_mm': 0.1,
        },
        'layout': {
            'min_fill_ratio': 0.80,
            'max_overflow_px': 0,
            'vertical_clip_margin_pt': 14.0,
        },
    }

    edu_sec = next((s for s in consensus_sections if '教育' in s or 'education' in s.lower()), '教育背景')
    rules_contract = {
        'version': 1,
        'profile': name,
        'facts': {
            'required_terms': [],
            'banned_terms': [
                '行业第一', '行业首创', '市场领先', '母语水平', '精通', '仅参与', '非独立', '待确认'
            ],
            'required_links': [],
        },
        'structure': {
            'section_order': consensus_sections,
            'education_section': edu_sec,
            'experience_subsection_order': [],
            'line_limits': {
                'edu_entry_body_lines': 1,
                'single_line_bullets_for_headers': ['（实习）'],
            },
        },
        'bullets': {
            'require_bold_label': True,
            'label_suffix': '：',
            'max_label_chars': 6,
            'forbidden_label_chars_regex': '[与和或及并、/&+]',
        },
        'qa': {
            'min_body_line_ratio': 0.55,
            'bullet_min_x_offset_mm': 3.0,
            'check_cjk_text_order': True,
            'render_dpi': 160,
            'structural_line_patterns': [],
        },
    }

    warnings = []
    if any(r['columns'] > 1 for r in reports):
        warnings.append('Multi-column layout detected in at least one PDF; single-column is recommended for ATS parsing.')
    if len({r['base_font_size_pt'] for r in reports}) > 1:
        sizes_list = [r['base_font_size_pt'] for r in reports]
        warnings.append(f'Base font size varies across uploaded PDFs ({sizes_list}); median {base_pt}pt selected.')
    if len(non_empty_orders) > 1 and len(set(non_empty_orders)) > 1:
        warnings.append(f'Section order differs across uploaded PDFs; consensus {consensus_sections} selected.')

    summary = {
        'input_pdfs': len(reports),
        'warnings': warnings,
        'per_pdf': reports,
        'consensus_observed_min_body_ratio': min(r['observed_min_body_ratio'] for r in reports),
    }
    return style_contract, rules_contract, summary


def main():
    parser = argparse.ArgumentParser(description='Extract style-contract.yaml and rules.yaml from historical PDF resumes.')
    parser.add_argument('--pdfs', nargs='+', type=Path, required=True, help='One or more historical PDF resume paths')
    parser.add_argument('--out-dir', type=Path, required=True, help='Directory to write style-contract.yaml, rules.yaml, profile-report.json')
    parser.add_argument('--name', type=str, default='extracted-style', help='Profile/style name')
    args = parser.parse_args()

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


if __name__ == '__main__':
    main()
