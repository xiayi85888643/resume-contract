import { createRequire } from 'node:module';
import { readFile, writeFile, mkdir, copyFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { execSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '../..');

function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i++) {
    const key = argv[i];
    if (key.startsWith('--')) {
      const name = key.slice(2);
      const val = argv[i + 1];
      if (!val || val.startsWith('--')) {
        args[name] = true;
      } else {
        args[name] = val;
        i++;
      }
    }
  }
  return args;
}

async function loadPlaywright() {
  const candidates = [];
  if (process.env.PLAYWRIGHT_PATH) {
    candidates.push(process.env.PLAYWRIGHT_PATH);
  }
  candidates.push(path.join(repoRoot, 'package.json'));

  try {
    const req = createRequire(path.join(repoRoot, 'package.json'));
    return req('playwright');
  } catch {
    // Fallback to global npm root (@playwright/test or playwright) or PLAYWRIGHT_PATH
  }

  if (process.env.PLAYWRIGHT_PATH && existsSync(process.env.PLAYWRIGHT_PATH)) {
    const req = createRequire(import.meta.url);
    return req(process.env.PLAYWRIGHT_PATH);
  }

  try {
    const globalRoot = execSync('npm root -g', { encoding: 'utf8' }).trim();
    for (const pkg of ['playwright', '@playwright/test']) {
      const pkgDir = path.join(globalRoot, pkg);
      if (existsSync(pkgDir)) {
        const req = createRequire(path.join(pkgDir, 'package.json'));
        return req(pkg);
      }
    }
  } catch {
    // Ignore global lookup errors
  }

  throw new Error(
    'Could not locate playwright. Run `npm install` in repo root or set PLAYWRIGHT_PATH.'
  );
}

async function loadConfig(filePath) {
  const raw = await readFile(filePath, 'utf8');
  if (filePath.endsWith('.json')) {
    return JSON.parse(raw);
  }
  const req = createRequire(path.join(repoRoot, 'package.json'));
  const yaml = req('js-yaml');
  return yaml.load(raw);
}

const escapeHtml = s =>
  s.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

const renderInline = s =>
  escapeHtml(s)
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

function isMetaLine(line, paraIndexAfterH1) {
  if (paraIndexAfterH1 === 1) return true;
  if (paraIndexAfterH1 === 2) {
    return (
      /[｜|]/.test(line) ||
      /https?:\/\//i.test(line) ||
      /@/.test(line) ||
      /^(意向|期望|Location|Portfolio)/i.test(line)
    );
  }
  return false;
}

function parseResumeMarkdown(text, educationSection = '教育背景') {
  const lines = text.split(/\r?\n/);
  let inList = false;
  let currentSection = '';
  let paraIndexAfterH1 = 0;
  let seenH2 = false;
  const html = [];

  for (const raw of lines) {
    const line = raw.trim();
    if (line.startsWith('<!--') && line.endsWith('-->')) continue;

    if (line.startsWith('- ')) {
      if (!inList) {
        html.push('<ul>');
        inList = true;
      }
      html.push(`<li>${renderInline(line.slice(2))}</li>`);
      continue;
    }
    if (inList) {
      html.push('</ul>');
      inList = false;
    }
    if (!line) continue;

    const hMatch = /^(#{1,4})\s+(.*)$/.exec(line);
    if (hMatch) {
      const level = hMatch[1].length;
      const content = hMatch[2].trim();
      if (level === 2) {
        seenH2 = true;
        currentSection = content;
      }
      html.push(`<h${level}>${renderInline(content)}</h${level}>`);
      continue;
    }

    if (!seenH2) {
      paraIndexAfterH1 += 1;
      if (isMetaLine(line, paraIndexAfterH1)) {
        html.push(`<p class="meta-line">${renderInline(line)}</p>`);
      } else {
        html.push(`<p class="summary">${renderInline(line)}</p>`);
      }
    } else if (currentSection === educationSection) {
      if (line.startsWith('**')) {
        html.push(`<p class="edu-head">${renderInline(line)}</p>`);
      } else {
        html.push(`<p class="edu-body">${renderInline(line)}</p>`);
      }
    } else {
      html.push(`<p>${renderInline(line)}</p>`);
    }
  }
  if (inList) html.push('</ul>');
  return html.join('\n');
}

function mmBox(arr) {
  return arr.map(v => `${v}mm`).join(' ');
}

function buildCss(style) {
  const p = style.page;
  const t = style.typography;
  const el = t.elements;
  const list = style.list;
  const isA4 = (p.size || 'A4').toUpperCase() === 'A4';
  const pageWidthMm = isA4 ? 210 : 215.9;
  const pageHeightMm = isA4 ? 297 : 279.4;
  const singlePage = (p.max_pages ?? 1) === 1;

  const sheetDimensions = singlePage
    ? `width: ${pageWidthMm}mm;\n  height: ${pageHeightMm}mm;\n  overflow: hidden;`
    : `width: ${pageWidthMm}mm;\n  min-height: ${pageHeightMm}mm;`;

  return `
@page { size: ${p.size || 'A4'}; margin: 0; }
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: ${p.background};
  color: ${p.text_color};
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
body {
  font-family: ${t.font_family};
  font-size: ${t.base_font_size_pt}pt;
  line-height: ${t.line_height};
  color: ${p.text_color};
}
.sheet {
  ${sheetDimensions}
  padding: ${mmBox(p.padding_mm)};
  background: ${p.background};
  color: ${p.text_color};
}
h1 {
  font-size: ${el.h1.size_pt}pt;
  line-height: ${el.h1.line_height};
  margin: ${mmBox(el.h1.margin_mm)};
  font-weight: 700;
  color: ${p.text_color};
  letter-spacing: ${el.h1.letter_spacing_pt ?? 0}pt;
}
p.meta-line {
  font-size: ${el.meta.size_pt}pt;
  line-height: ${el.meta.line_height};
  margin: ${mmBox(el.meta.margin_mm)};
  color: ${p.text_color};
}
p.summary {
  font-size: ${el.summary.size_pt}pt;
  line-height: ${el.summary.line_height};
  margin: ${mmBox(el.summary.margin_mm)};
  color: ${p.text_color};
}
h2 {
  font-size: ${el.h2.size_pt}pt;
  line-height: ${el.h2.line_height};
  font-weight: 700;
  color: ${p.text_color};
  margin: ${mmBox(el.h2.margin_mm)};
  padding-bottom: ${el.h2.padding_bottom_mm ?? 0.45}mm;
  border-bottom: ${el.h2.border_bottom_pt ?? 0.6}pt solid ${p.divider_color};
  break-after: avoid;
}
h3 {
  font-size: ${el.h3.size_pt}pt;
  line-height: ${el.h3.line_height};
  font-weight: 700;
  color: ${p.text_color};
  margin: ${mmBox(el.h3.margin_mm)};
  break-after: avoid;
}
h4 {
  font-size: ${el.h4.size_pt}pt;
  line-height: ${el.h4.line_height};
  font-weight: 700;
  color: ${p.text_color};
  margin: ${mmBox(el.h4.margin_mm)};
  break-after: avoid;
}
p.edu-head {
  font-size: ${el.edu_head.size_pt}pt;
  line-height: ${el.edu_head.line_height};
  margin: ${mmBox(el.edu_head.margin_mm)};
  color: ${p.text_color};
}
p.edu-body {
  font-size: ${el.edu_body.size_pt}pt;
  line-height: ${el.edu_body.line_height};
  margin: ${mmBox(el.edu_body.margin_mm)};
  color: ${p.text_color};
}
ul {
  padding-left: ${list.padding_left_mm}mm;
  margin: 0.3mm 0 0.65mm;
}
li {
  margin: ${mmBox(list.item_margin_mm)};
  padding-left: ${list.item_padding_left_mm}mm;
  color: ${p.text_color};
  break-inside: avoid;
}
li::marker {
  color: ${p.text_color};
}
a {
  color: ${p.text_color};
  text-decoration: none;
}
strong {
  font-weight: 700;
  color: ${p.text_color};
}
`.trim();
}

async function launchBrowser(chromium) {
  try {
    return await chromium.launch({ headless: true });
  } catch (primaryErr) {
    const cacheRoots = [
      process.env.PLAYWRIGHT_BROWSERS_PATH,
      process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'ms-playwright'),
      process.env.HOME && path.join(process.env.HOME, 'Library/Caches/ms-playwright'),
      process.env.HOME && path.join(process.env.HOME, '.cache/ms-playwright'),
    ].filter(Boolean);

    const relCandidates = [
      ['chrome-win', 'chrome.exe'],
      ['chrome-win64', 'chrome.exe'],
      ['chrome-headless-shell-win64', 'chrome-headless-shell.exe'],
      ['chrome-linux', 'chrome'],
      ['chrome-mac', 'Chromium.app/Contents/MacOS/Chromium'],
    ];

    try {
      const { readdirSync } = createRequire(import.meta.url)('node:fs');
      for (const root of cacheRoots) {
        if (!existsSync(root)) continue;
        const dirs = readdirSync(root)
          .filter(d => d.startsWith('chromium-') || d.startsWith('chromium_headless_shell-'))
          .sort()
          .reverse();
        for (const d of dirs) {
          for (const rel of relCandidates) {
            const exe = path.join(root, d, ...rel);
            if (existsSync(exe)) {
              return await chromium.launch({ headless: true, executablePath: exe });
            }
          }
        }
      }
    } catch {
      // Ignore cache scan errors and try system browser channels
    }

    for (const channel of ['chrome', 'msedge']) {
      try {
        return await chromium.launch({ headless: true, channel });
      } catch {
        // Try next channel
      }
    }
    throw primaryErr;
  }
}

async function main() {
  const args = parseArgs(process.argv);
  if (!args.md || !args.style || !args.out) {
    console.error(
      'Usage: node build.mjs --md <resume.md> --style <style-contract.yaml|json> --out <output.pdf> [--rules <rules.yaml|json>] [--html <output.html>] [--copy <extra.pdf>]'
    );
    process.exit(1);
  }

  const mdPath = path.resolve(args.md);
  const stylePath = path.resolve(args.style);
  const pdfPath = path.resolve(args.out);
  const htmlPath = args.html
    ? path.resolve(args.html)
    : pdfPath.replace(/\.pdf$/i, '.html');

  const style = await loadConfig(stylePath);
  const rules = args.rules ? await loadConfig(path.resolve(args.rules)) : {};
  const educationSection = rules?.structure?.education_section || '教育背景';

  const md = await readFile(mdPath, 'utf8');
  const bodyHtml = `<section class="sheet">\n${parseResumeMarkdown(md, educationSection)}\n</section>`;
  const title = path.basename(pdfPath, '.pdf');
  const css = buildCss(style);

  const doc = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>${escapeHtml(title)}</title>
<style>${css}</style>
</head>
<body>
${bodyHtml}
</body>
</html>`;

  await mkdir(path.dirname(htmlPath), { recursive: true });
  await mkdir(path.dirname(pdfPath), { recursive: true });
  await writeFile(htmlPath, doc, 'utf8');

  const { chromium } = await loadPlaywright();
  const browser = await launchBrowser(chromium);
  try {
    const page = await browser.newPage({ viewport: { width: 1240, height: 1754 } });
    await page.goto(pathToFileURL(htmlPath).href, { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);

    const metrics = await page.evaluate(() => {
      const s = document.querySelector('.sheet');
      const cs = getComputedStyle(s);
      const padTop = parseFloat(cs.paddingTop);
      const padBottom = parseFloat(cs.paddingBottom);
      const last = s.lastElementChild;
      const contentBottom = last
        ? last.getBoundingClientRect().bottom - s.getBoundingClientRect().top
        : 0;
      return {
        clientHeight: s.clientHeight,
        scrollHeight: s.scrollHeight,
        overflowPx: s.scrollHeight - s.clientHeight,
        fillRatio: Number(
          ((contentBottom - padTop) / (s.clientHeight - padTop - padBottom)).toFixed(4)
        ),
      };
    });

    await page.pdf({
      path: pdfPath,
      format: style.page?.size || 'A4',
      printBackground: true,
      margin: { top: '0', right: '0', bottom: '0', left: '0' },
    });

    if (args.copy) {
      const copyPath = path.resolve(args.copy);
      await mkdir(path.dirname(copyPath), { recursive: true });
      await copyFile(pdfPath, copyPath);
    }

    console.log(
      JSON.stringify({
        html: htmlPath,
        pdf: pdfPath,
        metrics,
      })
    );
  } finally {
    await browser.close();
  }
}

main().catch(err => {
  console.error(err);
  process.exit(1);
});
