#!/usr/bin/env node
/*
 * build.js — content.json (+ figures) -> .docx
 *
 *   node lib/build.js content.json --figs figs/ [-o Out.docx]
 *
 * The LLM writes DATA. This file owns every rendering decision, including all the
 * fixes that were previously applied by hand and could regress on the next run:
 *
 *   defect #9   table() returns one object, not an iterable  -> caller can't misuse it
 *   defect #10  divisions must be stacked OMML, never inline -> {"frac":[n,d]} token,
 *               so there is no '/' to parse and no parser to get wrong
 *   defect #11  a fraction carrying an exponent needs brackets -> {"sup":[{frac},2]}
 *   defect #12  question/solution boxes widow at a page foot -> cantSplit everywhere
 *   plus        Cambria (not Cambria Math) for formula runs; A4 / 0.75in / Calibri 12pt
 */
const fs = require('fs');
const path = require('path');
const {
  Document, Packer, Paragraph, TextRun, Header, Footer, PageNumber, AlignmentType,
  BorderStyle, convertInchesToTwip, TableOfContents, ShadingType, Table,
} = require('docx');
const D = require('./dochelp');

// ------------------------------------------------------------------ args
const argv = process.argv.slice(2);
if (!argv.length) {
  console.error('usage: node build.js <content.json|content.d/> [--figs DIR] '
    + '[--patch patch.json] [-o OUT.docx] [--check [--normalized-out FILE]]');
  process.exit(2);
}
const contentPath = argv[0];
/* --check: normalise terse blocks and run the semantic validation below, then stop -
 * no docx is written and figure files are not required to exist yet. validate.py
 * uses this so terse content is checked by the one normaliser there is, never by a
 * second Python copy of the TERSE table that could drift from this one. */
const CHECK = argv.includes('--check');
const figsDir = argFor('--figs') || 'figs';
const doc = loadContent(contentPath);

/* A directory of numbered part files is accepted as well as a single file, so a
 * validation failure only costs re-emitting one section instead of the whole
 * chapter. meta and checks are taken from whichever part declares them. */
function loadContent(target) {
  const st = fs.statSync(target);
  if (!st.isDirectory()) return applyPatch(JSON.parse(fs.readFileSync(target, 'utf8')));
  const parts = fs.readdirSync(target).filter((f) => f.endsWith('.json')).sort();
  if (!parts.length) throw new Error('no .json parts in ' + target);
  const merged = { meta: {}, blocks: [], checks: [] };
  for (const f of parts) {
    const d = JSON.parse(fs.readFileSync(path.join(target, f), 'utf8'));
    Object.assign(merged.meta, d.meta || {});
    merged.blocks.push(...(d.blocks || []));
    merged.checks.push(...(d.checks || []));
  }
  console.log(`merged ${parts.length} content parts: ${parts.join(', ')}`);
  return applyPatch(merged);
}

/* Revision without re-emitting the document. A revision that rewrites content.json
 * costs the full ~28k tokens again; a patch costs a few hundred.
 *   [{"op":"replace","path":"blocks/12/text","value":"..."},
 *    {"op":"insert","path":"blocks/13","value":["p","new para"]},
 *    {"op":"delete","path":"blocks/40"}]                                        */
function applyPatch(d) {
  const pf = argFor('--patch');
  if (!pf) return d;
  const ops = JSON.parse(fs.readFileSync(pf, 'utf8'));
  for (const op of ops) {
    const keys = String(op.path).split('/').filter(Boolean);
    const last = keys.pop();
    let node = d;
    for (const k of keys) {
      node = node[/^\d+$/.test(k) ? Number(k) : k];
      if (node === undefined) throw new Error(`patch path not found: ${op.path}`);
    }
    const idx = /^\d+$/.test(last) ? Number(last) : last;
    if (op.op === 'replace') node[idx] = op.value;
    else if (op.op === 'insert') node.splice(idx, 0, op.value);
    else if (op.op === 'delete') Array.isArray(node) ? node.splice(idx, 1) : delete node[idx];
    else throw new Error('unknown patch op: ' + op.op);
  }
  console.log(`applied ${ops.length} patch op(s) from ${pf}`);
  return d;
}
const meta = doc.meta || {};
const outPath = argFor('-o') || meta.output || 'Study_Notes.docx';
D.setFigDir(figsDir);

function argFor(flag) {
  const i = argv.indexOf(flag);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : null;
}

// ------------------------------------------------------------- terse block form
/*
 * Measured on a real slice of the first production document, same content:
 *     original JS          2858 B
 *     verbose {"t":...}    3101 B   (+9%  - quoted keys on every block)
 *     terse  ["p", ...]    2775 B   (-3%)
 * Prose is ~67% of the payload and incompressible, so this is close to the floor;
 * the terse form just stops the wrapper costing more than the JS it replaced.
 * Both forms are accepted - verbose is easier to hand-edit, terse is what to emit
 * for a full chapter.
 */
const TERSE = {
  h1: (a) => ({ t: 'h1', text: a[0], pageBreakBefore: !!(a[1] && a[1].pageBreakBefore) }),
  h2: (a) => ({ t: 'h2', text: a[0] }),
  h3: (a) => ({ t: 'h3', text: a[0] }),
  p: (a) => ({ t: 'p', runs: a[0], opts: a[1] }),
  sm: (a) => ({ t: 'p', runs: a[0], opts: { after: 0, run: { size: 21 } } }),
  ul: (a) => ({ t: 'bullets', items: a[0] }),
  ol: (a) => ({ t: 'steps', items: a[0] }),
  fx: (a) => ({ t: 'formula', box: !!a[0], tokens: a[1] }),
  fig: (a) => ({ t: 'figure', id: a[0], caption: a[1], width: a[2] }),
  table: (a) => ({ t: 'table', widths: a[0], headers: a[1], rows: a[2], size: a[3] }),
  q: (a) => ({ t: 'question', n: a[0], level: a[1], blocks: a[2] }),
  wex: (a) => ({ t: 'wex', n: a[0], ...a[1] }),
  s: (a) => ({ t: 'solution', n: a[0], blocks: a[1] }),
  panels: (a) => ({ t: 'panels', cols: a[0], items: a[1], size: a[2] }),
  obj: (a) => ({ t: 'objectives', lines: a[0], heading: a[1] }),
  title: (a) => ({ t: 'title', title: a[0], subtitle: a[1], meta: a[2] }),
  toc: () => ({ t: 'toc' }),
  // Prefer h1's pageBreakBefore option over pb before a heading: an explicit
  // pagebreak run forces a break unconditionally, so if the prior content
  // already ends right at a page boundary it produces a genuinely blank
  // page (confirmed live: Physics-Ch5-Optics's Solutions->Cheat Sheet
  // transition). pageBreakBefore is a paragraph property Word/LibreOffice
  // both treat as idempotent -- no-op if already at the top of a page.
  pb: () => ({ t: 'pagebreak' }),
  sp: (a) => ({ t: 'spacer', h: a[0] }),
};
for (const k of ['analogy', 'key', 'example', 'pitfall', 'note']) {
  TERSE[k] = (a) => ({ t: 'callout', kind: k, heading: a[0], blocks: a[1] });
}

function normalize(bl) {
  if (!Array.isArray(bl)) return bl;
  const [tag, ...rest] = bl;
  const fn = TERSE[tag];
  if (!fn) throw new Error(`unknown terse block tag "${tag}" - known: ${Object.keys(TERSE).join(' ')}`);
  const out = fn(rest);
  for (const k of Object.keys(out)) if (out[k] === undefined) delete out[k];
  if (out.blocks) out.blocks = out.blocks.map(normalize);
  return out;
}

// ------------------------------------------------------------------ validate
const ERR = [];
const CALLOUTS = ['analogy', 'key', 'example', 'pitfall', 'note'];
let nFig = 0, nFormula = 0, nQ = 0, nWex = 0;

function validate(blocks, where) {
  (blocks || []).forEach((bl0, i) => {
    const bl = blocks[i] = normalize(bl0);
    const at = `${where}[${i}] (${bl.t})`;
    if (!bl || !bl.t) return ERR.push(`${at}: block has no "t" type`);
    switch (bl.t) {
      case 'figure':
        nFig++;
        if (!bl.id) ERR.push(`${at}: missing "id"`);
        else if (!CHECK && !fs.existsSync(path.join(figsDir, bl.id + '.png')))
          ERR.push(`${at}: figure file ${figsDir}/${bl.id}.png does not exist`);
        if (!bl.caption) ERR.push(`${at}: every figure needs a caption`);
        break;
      case 'callout':
        if (!CALLOUTS.includes(bl.kind))
          ERR.push(`${at}: kind "${bl.kind}" not one of ${CALLOUTS.join('|')}`);
        validate(bl.blocks, `${at}.blocks`);
        break;
      case 'table': {
        const w = bl.widths || [];
        if (!bl.headers) { ERR.push(`${at}: missing headers`); break; }
        if (w.length && w.length !== bl.headers.length)
          ERR.push(`${at}: ${w.length} widths for ${bl.headers.length} columns`);
        (bl.rows || []).forEach((r, k) => {
          if (r.length !== bl.headers.length)
            ERR.push(`${at}: row ${k} has ${r.length} cells, header has ${bl.headers.length}`);
        });
        break;
      }
      case 'formula': nFormula++; break;
      case 'panels':
        if (!Array.isArray(bl.items) || !bl.items.length)
          ERR.push(`${at}: panels needs a non-empty items array`);
        (bl.items || []).forEach((it, k) => {
          if (!it.title) ERR.push(`${at}: panel ${k} has no title`);
        });
        break;
      case 'objectives':
        if (!Array.isArray(bl.lines) || !bl.lines.length)
          ERR.push(`${at}: objectives box needs a non-empty lines array`);
        break;
      case 'question': nQ++; validate(bl.blocks, `${at}.blocks`); break;
      case 'wex': {
        nWex++;
        if (!bl.find) ERR.push(`${at}: worked example needs "find" - what is being asked`);
        if (!bl.answer) ERR.push(`${at}: worked example needs an "answer"`);
        const steps = bl.steps || [];
        if (!steps.length) ERR.push(`${at}: worked example has no steps`);
        steps.forEach((st, k) => {
          const why = Array.isArray(st) ? st[1] : st.why;
          const whyText = typeof why === 'string' ? why
            : Array.isArray(why) ? why.filter((x) => typeof x === 'string').join(' ') : '';
          if (!whyText || whyText.trim().length < 12)
            ERR.push(`${at}: step ${k + 1} has no "why". Every step must carry its ` +
              `reason - a bare calculation teaches imitation, not understanding.`);
        });
        if (!bl.check || !bl.check.expr)
          ERR.push(`${at}: worked example needs a "check" {expr, expect} so its ` +
            `arithmetic is independently recomputed`);
        break;
      }
      case 'solution': validate(bl.blocks, `${at}.blocks`); break;
      default: break;
    }
    // inline-slash guard: a '/' in visible prose is almost always a division that
    // should have been {"frac":[n,d]}. Catch it here, not in a PDF three steps later.
    scanRuns(bl.runs || bl.text, at);
  });
}
// \b[a-zA-Z]{0,2}m\/(?:s|h)\b covers m/s, cm/s, km/s, mm/s, km/h etc. in one
// pattern (was separately \bkm\/h\b|\bm\/s\b, which missed cm/s -- confirmed
// live: "5 cm/s" false-positived as a division on a real chapter).
// odd/even, even/odd: confirmed live as a second false-positive class --
// "odd/even split" is a conjunction ("odd-or-even"), not a division.
const SLASH_OK = /(\band\/or\b|https?:\/\/|\b[a-zA-Z]{0,2}m\/(?:s|h)\b|Minor \/ major|\bodd\/even\b|\beven\/odd\b)/;
function scanRuns(x, at) {
  const s = typeof x === 'string' ? x
    : Array.isArray(x) ? x.filter((r) => typeof r === 'string').join(' ') : '';
  // tight slash = division; spaced slash = separator ("Minor / major arc")
  if (/(?:\S)\/(?:\S)/.test(s) && !SLASH_OK.test(s))
    ERR.push(`${at}: inline "/" in visible text — use {"frac":[n,d]} instead: ` +
      JSON.stringify(s.slice(Math.max(0, s.indexOf('/') - 25), s.indexOf('/') + 25)));
}

validate(doc.blocks, 'blocks');
function logRun(event, extra) {
  try {
    fs.mkdirSync('.study-notes', { recursive: true });
    fs.appendFileSync(path.join('.study-notes', 'run.jsonl'), JSON.stringify({
      ts: Math.round(Date.now() / 100) / 10, tool: 'build', event, ...extra }) + '\n');
  } catch (e) { /* logging must never break a build */ }
}

if (ERR.length) {
  logRun('validation_failed', { count: ERR.length, detail: ERR.slice(0, 15) });
  console.error(`content validation FAILED — ${ERR.length} problem(s):`);
  ERR.forEach((e) => console.error('  - ' + e));
  process.exit(1);
}
if (CHECK) {
  const out = argFor('--normalized-out');
  if (out) fs.writeFileSync(out, JSON.stringify(doc, null, 1));
  console.log(`check OK: ${doc.blocks.length} top-level blocks normalised and validated`
    + ` (${nFig} figures, ${nWex} worked examples, ${nQ} questions)`);
  process.exit(0);
}

// ------------------------------------------------------------------ runs
// string | {b} bold | {i} italic | {f} formula | {frac:[n,d]} | {sqrt} | {sup:[b,e]}
function tok(t) {
  if (t && t.frac) return { n: String(t.frac[0]), d: String(t.frac[1]) };
  return t;
}
function runs(x) {
  const arr = Array.isArray(x) ? x : [x];
  return arr.map((r) => {
    if (typeof r === 'string') return r;
    if (r.b !== undefined) return D.b(r.b);
    if (r.i !== undefined) return D.i(r.i);
    if (r.f !== undefined) return D.f(r.f);
    if (r.frac !== undefined) return D.mfrac(String(r.frac[0]), String(r.frac[1]));
    if (r.sqrt !== undefined) return D.msqrt(Array.isArray(r.sqrt) ? r.sqrt.map(tok) : r.sqrt);
    if (r.sup !== undefined) return D.mathBits({ sup: [r.sup[0], r.sup[1]] });
    throw new Error('unknown run: ' + JSON.stringify(r));
  });
}
const body = (bl) => runs(bl.runs !== undefined ? bl.runs : bl.text);

// ------------------------------------------------------------------ render
const QCOL = {
  easy: { fill: 'F1F8F1', edge: '2E7D32' },
  medium: { fill: 'FFF8E8', edge: 'D9A400' },
  hard: { fill: 'FDF0F0', edge: 'C00000' },
};

function render(bl) {
  switch (bl.t) {
    case 'title': return titleBlock(bl);
    case 'h1': return [D.H1(bl.text, { pageBreakBefore: bl.pageBreakBefore })];
    case 'h2': return [D.H2(bl.text)];
    case 'h3': return [D.H3(bl.text)];
    case 'p': return [D.p(body(bl), bl.opts || {})];
    case 'bullets': return D.bullet(bl.items.map(runs));
    case 'steps': return D.steps(bl.items.map(runs));
    case 'formula': return [D.formula(bl.tokens.map(tok), { box: !!bl.box })];
    case 'figure': return D.figure(bl.id, bl.caption, bl.width || 560);
    case 'table': return [D.table(bl.headers, bl.rows.map(
      (r) => r.map((c) => (c && c.blocks ? flat(c.blocks)
        : (Array.isArray(c) || typeof c === 'string' ? runs(c) : c)))),
      bl.widths || evenWidths(bl.headers.length), { size: bl.size || 20 })];
    case 'callout': return [D.callout(bl.kind, bl.heading || null, flat(bl.blocks))];
    case 'panels': return [D.panels(bl.items.map((it) => ({
      ...it, lines: (it.lines || []).map(runs) })), bl.cols || 2, bl.size || 17)];
    case 'objectives': return [D.objectives(bl.lines.map(runs), bl.heading)];
    case 'pagebreak': return [D.pageBreak()];
    case 'spacer': return [D.spacer(bl.h || 120)];
    case 'toc': return [
      D.p([D.i(bl.note || 'This list fills in automatically. In Word, click the grey box '
        + 'below and press F9 (or right-click -> Update Field) to build it.')],
      { run: { size: 19 } }),
      new TableOfContents('Contents', { hyperlink: true, headingStyleRange: '1-2' }),
    ];
    case 'wex': {
      const kids = [];
      if (bl.given) kids.push(D.p([D.b('Given.  '), ...runs(bl.given)], { after: 40 }));
      kids.push(D.p([D.b('Find.  '), ...runs(bl.find)], { after: 80 }));
      (bl.steps || []).forEach((st, k) => {
        const doPart = Array.isArray(st) ? st[0] : st.do;
        const why = Array.isArray(st) ? st[1] : st.why;
        kids.push(D.p([D.b(`Step ${k + 1}.  `), ...runs(doPart),
          { text: '  — ' + (typeof why === 'string' ? why : ''), italics: true, color: '4A6B4A' }],
        { after: 55 }));
      });
      kids.push(D.p([D.b('Answer.  '), ...runs(bl.answer)], { after: 0 }));
      return [D.callout('example', `Worked Example ${bl.n}` +
        (bl.source ? `  (${bl.source})` : ''), kids)];
    }
    case 'question': return [D.qabox(
      [D.p([D.b(`Question ${bl.n}`)], { after: 60 }), ...flat(bl.blocks)],
      QCOL[bl.level] || QCOL.medium)];
    case 'solution': return [D.qabox(
      [D.p([D.b(`Solution ${bl.n}`)], { after: 60 }), ...flat(bl.blocks)],
      { fill: 'FFFFFF', edge: D.BLUE })];
    default: throw new Error('unknown block type: ' + bl.t);
  }
}
function flat(blocks) {
  const out = (blocks || []).flatMap(render);
  // Word (and other strict OOXML consumers) merge/mis-render two <w:tbl>
  // elements that have no <w:p> between them -- confirmed live: a table
  // block immediately followed by a callout/wex table (callout() and
  // qabox() both render as single-row Tables, same as table()) rendered
  // with the second table's content crammed inside the first, and this is
  // the prime suspect for what broke MS Word's pagination engine outright
  // on a real chapter (LibreOffice tolerated it -- rendered wrong, but kept
  // going). A minimal empty paragraph between adjacent tables is the
  // standard, well-documented fix for this OOXML quirk.
  const fixed = [];
  for (const el of out) {
    if (fixed.length && fixed[fixed.length - 1] instanceof Table && el instanceof Table) {
      fixed.push(new Paragraph({ children: [], spacing: { after: 0 } }));
    }
    fixed.push(el);
  }
  return fixed;
}
const evenWidths = (n) => Array(n).fill(Math.floor(100 / n));

function titleBlock(bl) {
  const out = [D.spacer(700)];
  out.push(new Paragraph({
    children: [new TextRun({ text: bl.title, font: 'Calibri', size: 56, bold: true, color: D.NAVY })],
    alignment: AlignmentType.CENTER, spacing: { after: 120 },
  }));
  if (bl.subtitle) out.push(new Paragraph({
    children: [new TextRun({ text: bl.subtitle, font: 'Calibri', size: 30, color: D.BLUE })],
    alignment: AlignmentType.CENTER, spacing: { after: 80 },
  }));
  if (bl.meta) out.push(new Paragraph({
    children: [new TextRun({ text: bl.meta, font: 'Calibri', size: 22, color: D.GREY })],
    alignment: AlignmentType.CENTER, spacing: { after: 400 },
  }));
  return out;
}

// ------------------------------------------------------------------ assemble
const children = flat(doc.blocks);

const styled = (t, size) => new Paragraph({
  children: [new TextRun({ text: t, font: 'Calibri', size, color: D.GREY })],
});

const header = new Header({
  children: [new Paragraph({
    children: [new TextRun({
      text: meta.header || [meta.chapter, meta.subject, 'Self-Study Notes']
        .filter(Boolean).join('  ·  '),
      font: 'Calibri', size: 17, color: D.GREY,
    })],
    alignment: AlignmentType.RIGHT,
    border: { bottom: { style: BorderStyle.SINGLE, size: 4, color: 'BDD3E8', space: 4 } },
    spacing: { after: 60 },
  })],
});

const footer = new Footer({
  children: [new Paragraph({
    children: [
      new TextRun({ text: 'Page ', font: 'Calibri', size: 17, color: D.GREY }),
      new TextRun({ children: [PageNumber.CURRENT], font: 'Calibri', size: 17, color: D.GREY }),
      new TextRun({ text: ' of ', font: 'Calibri', size: 17, color: D.GREY }),
      new TextRun({ children: [PageNumber.TOTAL_PAGES], font: 'Calibri', size: 17, color: D.GREY }),
    ],
    alignment: AlignmentType.CENTER,
    spacing: { before: 60 },
  })],
});

const document = new Document({
  creator: 'study-notes',
  title: meta.title || 'Study Notes',
  description: meta.description || '',
  styles: {
    default: {
      document: { run: { font: 'Calibri', size: 24, color: '1A1A1A' } },
      heading1: { run: { font: 'Calibri', size: 34, bold: true, color: D.NAVY } },
      heading2: { run: { font: 'Calibri', size: 27, bold: true, color: D.BLUE } },
      heading3: { run: { font: 'Calibri', size: 24, bold: true, color: D.NAVY } },
    },
    paragraphStyles: [{
      id: 'Normal', name: 'Normal',
      run: { font: 'Calibri', size: 24, color: '1A1A1A' },
      paragraph: { spacing: { line: 264, after: 120 } },
    }],
  },
  sections: [{
    properties: {
      page: {
        size: { width: convertInchesToTwip(8.27), height: convertInchesToTwip(11.69) },
        margin: {
          top: convertInchesToTwip(0.75), bottom: convertInchesToTwip(0.75),
          left: convertInchesToTwip(0.75), right: convertInchesToTwip(0.75),
          header: convertInchesToTwip(0.4), footer: convertInchesToTwip(0.4),
        },
      },
    },
    headers: { default: header },
    footers: { default: footer },
    children,
  }],
});

/* Terse blocks are normalised here and nowhere else. The Python tools read this
 * artifact rather than reimplementing the mapping, so the two can never drift. */
(function collectWexChecks(bs) {
  for (const b of bs || []) {
    if (b && b.t === 'wex' && b.check && b.check.expr) {
      doc.checks = doc.checks || [];
      doc.checks.push({ id: `WE${b.n}`, ...b.check });
    }
    if (b && b.blocks) collectWexChecks(b.blocks);
  }
}(doc.blocks));

const RUNDIR = '.study-notes';
fs.mkdirSync(RUNDIR, { recursive: true });
fs.writeFileSync(path.join(RUNDIR, 'content.normalized.json'),
  JSON.stringify(doc, null, 1));

Packer.toBuffer(document).then((buf) => {
  fs.writeFileSync(outPath, buf);
  logRun('built', { kb: Math.round(buf.length / 1024), blocks: children.length,
    figures: nFig, formulas: nFormula, questions: nQ });
  console.log(`built ${outPath}  ${(buf.length / 1024).toFixed(0)} KB  `
    + `| ${children.length} top-level elements, ${nFig} figures, `
    + `${nFormula} formulas, ${nQ} questions, ${nWex} worked examples`);
}).catch((e) => {
  logRun('build_error', { detail: e.message });
  console.error('BUILD FAILED:', e.message); process.exit(1);
});
