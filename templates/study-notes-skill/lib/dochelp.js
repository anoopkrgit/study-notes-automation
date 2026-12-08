const fs = require('fs');
const {
  Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, ShadingType,
  BorderStyle, AlignmentType, HeadingLevel, Math: OMath, MathRun, MathFraction,
  MathNumerator, MathDenominator, MathRadical, MathSuperScript, PageBreak,
} = require('docx');

const NAVY = '1F4E79';
const BLUE = '2E75B6';
const DARKRED = '9C0006';
const DARKGREEN = '14532D';
const AMBER = '8A5A00';
const PURPLE = '4A148C';
const GREY = '595959';
const BODY = 'Calibri';
const FORM = 'Cambria';
const SZ = 24;               // 12 pt

// ---------- basic paragraphs ----------
function runsOf(x, base = {}) {
  if (typeof x === 'string') return [new TextRun({ text: x, font: BODY, size: SZ, ...base })];
  if (Array.isArray(x)) {
    return x.map((r) => {
      if (typeof r === 'string') return new TextRun({ text: r, font: BODY, size: SZ, ...base });
      if (r instanceof TextRun || r instanceof OMath) return r;
      return new TextRun({ font: BODY, size: SZ, ...base, ...r });
    });
  }
  return [x];
}

const p = (x, o = {}) => new Paragraph({
  children: runsOf(x, o.run || {}),
  alignment: o.align,
  spacing: { after: o.after === undefined ? 120 : o.after, before: o.before || 0, line: o.line || 264 },
  indent: o.indent,
  keepNext: o.keepNext,
});

const H1 = (t, opts = {}) => new Paragraph({
  children: [new TextRun({ text: t, font: BODY, size: 34, bold: true, color: NAVY })],
  heading: HeadingLevel.HEADING_1,
  spacing: { before: 360, after: 160 },
  keepNext: true,
  pageBreakBefore: !!opts.pageBreakBefore,
  border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: NAVY, space: 4 } },
});

const H2 = (t) => new Paragraph({
  children: [new TextRun({ text: t, font: BODY, size: 27, bold: true, color: BLUE })],
  heading: HeadingLevel.HEADING_2,
  spacing: { before: 260, after: 110 },
  keepNext: true,
});

const H3 = (t) => new Paragraph({
  children: [new TextRun({ text: t, font: BODY, size: 24, bold: true, color: NAVY })],
  heading: HeadingLevel.HEADING_3,
  spacing: { before: 180, after: 80 },
  keepNext: true,
});

const bullet = (items) => items.map((it) => new Paragraph({
  children: runsOf(it),
  bullet: undefined,
  indent: { left: 460, hanging: 230 },
  spacing: { after: 70, line: 264 },
})).map((par, i) => new Paragraph({
  children: [new TextRun({ text: '•  ', font: BODY, size: SZ, color: BLUE, bold: true }),
    ...runsOf(items[i])],
  indent: { left: 460, hanging: 230 },
  spacing: { after: 70, line: 264 },
}));

const steps = (items, opts = {}) => items.map((it, i) => new Paragraph({
  children: [new TextRun({ text: `${i + 1}.  `, font: BODY, size: SZ, color: NAVY, bold: true }),
    ...runsOf(it)],
  indent: { left: 500, hanging: 280 },
  spacing: { after: opts.after === undefined ? 70 : opts.after, line: 264 },
}));

const pageBreak = () => new Paragraph({ children: [new PageBreak()] });

// ---------- formulas ----------
// tokens: strings | {n, d} fraction | {sqrt: s} | {sup:[base,exp]}
function mathBits(tok) {
  if (typeof tok === 'string') {
    return new TextRun({ text: tok, font: FORM, size: 26, bold: true, color: NAVY });
  }
  if (tok.n !== undefined) {
    return new OMath({
      children: [new MathFraction({
        numerator: [new MathRun(tok.n)],
        denominator: [new MathRun(tok.d)],
      })],
    });
  }
  if (tok.sqrt !== undefined) {
    return new OMath({ children: [new MathRadical({ children: mathParts(tok.sqrt) })] });
  }
  if (tok.sup !== undefined) {
    return new OMath({ children: [new MathSuperScript({
      children: mathParts(tok.sup[0]), superScript: [new MathRun(String(tok.sup[1]))] })] });
  }
  if (tok.raw !== undefined) {
    return new TextRun({ text: tok.raw, font: FORM, size: 26, bold: false, color: GREY });
  }
  throw new Error('bad token ' + JSON.stringify(tok));
}

const formula = (tokens, o = {}) => new Paragraph({
  children: (Array.isArray(tokens) ? tokens : [tokens]).map(mathBits),
  alignment: AlignmentType.CENTER,
  spacing: { before: o.before === undefined ? 140 : o.before, after: o.after === undefined ? 140 : o.after },
  shading: o.box ? { type: ShadingType.CLEAR, fill: 'EAF1F8' } : undefined,
  border: o.box ? {
    top: { style: BorderStyle.SINGLE, size: 6, color: NAVY, space: 6 },
    bottom: { style: BorderStyle.SINGLE, size: 6, color: NAVY, space: 6 },
    left: { style: BorderStyle.SINGLE, size: 6, color: NAVY, space: 6 },
    right: { style: BorderStyle.SINGLE, size: 6, color: NAVY, space: 6 },
  } : undefined,
});

// build OMML children from a mixed list of strings and {n,d} fractions
function mathParts(x) {
  const arr = Array.isArray(x) ? x : [x];
  return arr.map((t) => (typeof t === 'string'
    ? new MathRun(t)
    : new MathFraction({ numerator: [new MathRun(t.n)], denominator: [new MathRun(t.d)] })));
}
// inline maths inside a normal sentence
const mfrac = (n, d) => new OMath({
  children: [new MathFraction({ numerator: [new MathRun(n)], denominator: [new MathRun(d)] })],
});
const msqrt = (s) => new OMath({ children: [new MathRadical({ children: mathParts(s) })] });
const f = (t) => ({ text: t, font: FORM, size: SZ, bold: true, color: NAVY });   // inline formula run
const b = (t) => ({ text: t, bold: true });
const i = (t) => ({ text: t, italics: true });

// ---------- callouts ----------
const PALETTE = {
  analogy: { fill: 'FFF7E0', edge: 'D9A400', label: 'REAL-WORLD PICTURE', lc: AMBER },
  key: { fill: 'E8F1FA', edge: BLUE, label: 'KEY IDEA', lc: NAVY },
  example: { fill: 'EAF6EC', edge: '2E7D32', label: 'WORKED EXAMPLE', lc: DARKGREEN },
  pitfall: { fill: 'FDECEC', edge: 'C00000', label: 'WATCH OUT', lc: DARKRED },
  note: { fill: 'F3EEF9', edge: PURPLE, label: 'FROM CLASS', lc: PURPLE },
};

function callout(kind, heading, children) {
  const c = PALETTE[kind];
  const head = new Paragraph({
    children: [
      new TextRun({ text: c.label + (heading ? '  ·  ' : ''), font: BODY, size: 18, bold: true, color: c.lc }),
      ...(heading ? [new TextRun({ text: heading, font: BODY, size: 21, bold: true, color: c.lc })] : []),
    ],
    spacing: { after: 60 },
  });
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.SINGLE, size: 10, color: c.edge },
      bottom: { style: BorderStyle.SINGLE, size: 10, color: c.edge },
      left: { style: BorderStyle.SINGLE, size: 20, color: c.edge },
      right: { style: BorderStyle.SINGLE, size: 10, color: c.edge },
      insideHorizontal: { style: BorderStyle.NONE },
      insideVertical: { style: BorderStyle.NONE },
    },
    rows: [new TableRow({
      cantSplit: true,
      children: [new TableCell({
        shading: { type: ShadingType.CLEAR, fill: c.fill },
        margins: { top: 130, bottom: 130, left: 190, right: 160 },
        children: [head, ...children],
      })],
    })],
  });
}

const spacer = (h = 100) => new Paragraph({ children: [], spacing: { after: h } });

// ---------- question / solution boxes ----------
// cantSplit is NOT optional: without it a heading widows at a page foot (defect #12).
function qabox(children, opts = {}) {
  const fill = opts.fill || 'FFFFFF';
  const edge = opts.edge || BLUE;
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.SINGLE, size: 6, color: edge },
      bottom: { style: BorderStyle.SINGLE, size: 6, color: edge },
      left: { style: BorderStyle.SINGLE, size: 16, color: edge },
      right: { style: BorderStyle.SINGLE, size: 6, color: edge },
      insideHorizontal: { style: BorderStyle.NONE },
      insideVertical: { style: BorderStyle.NONE },
    },
    rows: [new TableRow({
      cantSplit: true,
      children: [new TableCell({
        shading: { type: ShadingType.CLEAR, fill },
        margins: { top: 120, bottom: 120, left: 180, right: 150 },
        children,
      })],
    })],
  });
}

// ---------- panel grid (the one-page cheat sheet) ----------
// part7.js of the first production run dropped to raw docx Tables for this. It is a
// regular structure - N columns of coloured panels, each a title plus compact lines -
// so it belongs in the helper layer, not in per-document code.
const PANELC = [
  { edge: NAVY, fill: 'EAF1F8' }, { edge: '2E7D32', fill: 'EAF6EC' },
  { edge: 'C00000', fill: 'FDECEC' }, { edge: 'D9A400', fill: 'FFF7E0' },
  { edge: PURPLE, fill: 'F3EEF9' }, { edge: BLUE, fill: 'F2F7FC' },
];

function panels(items, cols = 2, size = 17) {
  const cell = (it, i) => {
    const c = it.color ? { edge: it.color, fill: it.fill || 'FFFFFF' } : PANELC[i % PANELC.length];
    return new TableCell({
      shading: { type: ShadingType.CLEAR, fill: c.fill },
      margins: { top: 90, bottom: 90, left: 120, right: 110 },
      borders: {
        top: { style: BorderStyle.SINGLE, size: 6, color: c.edge },
        bottom: { style: BorderStyle.SINGLE, size: 6, color: c.edge },
        left: { style: BorderStyle.SINGLE, size: 14, color: c.edge },
        right: { style: BorderStyle.SINGLE, size: 6, color: c.edge },
      },
      children: [
        new Paragraph({
          children: [new TextRun({ text: it.title, font: BODY, size: size + 2,
            bold: true, color: c.edge })],
          spacing: { after: 55 },
        }),
        ...(it.lines || []).map((l) => new Paragraph({
          children: runsOf(l, { size }),
          spacing: { after: 22, line: 200 },
        })),
      ],
    });
  };
  const rows = [];
  for (let i = 0; i < items.length; i += cols) {
    const slice = items.slice(i, i + cols);
    while (slice.length < cols) slice.push({ title: '', lines: [] });
    rows.push(new TableRow({ cantSplit: true,
      children: slice.map((it, k) => cell(it, i + k)) }));
  }
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.NONE }, bottom: { style: BorderStyle.NONE },
      left: { style: BorderStyle.NONE }, right: { style: BorderStyle.NONE },
      insideHorizontal: { style: BorderStyle.NONE },
      insideVertical: { style: BorderStyle.NONE },
    },
    rows,
  });
}

// ---------- What You Will Learn ----------
// Body text here is 12pt (size 24) and NOT the 10.5pt used inside ordinary callouts.
// That was an explicit requirement of the first run and is easy to lose by hand, so
// the size is fixed in code rather than passed in.
function objectives(lines, heading = 'What You Will Learn') {
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.SINGLE, size: 10, color: BLUE },
      bottom: { style: BorderStyle.SINGLE, size: 10, color: BLUE },
      left: { style: BorderStyle.SINGLE, size: 20, color: BLUE },
      right: { style: BorderStyle.SINGLE, size: 10, color: BLUE },
      insideHorizontal: { style: BorderStyle.NONE },
      insideVertical: { style: BorderStyle.NONE },
    },
    rows: [new TableRow({
      cantSplit: true,
      children: [new TableCell({
        shading: { type: ShadingType.CLEAR, fill: 'E8F1FA' },
        margins: { top: 150, bottom: 150, left: 200, right: 170 },
        children: [
          new Paragraph({
            children: [new TextRun({ text: heading, font: BODY, size: 26,
              bold: true, color: NAVY })],
            spacing: { after: 90 },
          }),
          ...lines.map((l) => new Paragraph({
            children: [new TextRun({ text: '\u2022  ', font: BODY, size: SZ,
              color: BLUE, bold: true }), ...runsOf(l, { size: SZ })],
            indent: { left: 400, hanging: 220 },
            spacing: { after: 70, line: 264 },
          })),
        ],
      })],
    })],
  });
}

// ---------- images ----------
let FIGDIR = 'figs';
function setFigDir(d) { FIGDIR = d; }

function figure(file, caption, widthPx) {
  const path = require('path').join(FIGDIR, file + '.png');
  if (!fs.existsSync(path)) throw new Error('figure not found: ' + path);
  const buf = fs.readFileSync(path);
  const dim = pngSize(buf);
  const maxW = widthPx || 600;
  const w = Math.min(maxW, dim.w);
  const h = Math.round(dim.h * (w / dim.w));
  return [
    new Paragraph({
      children: [new ImageRun({ data: buf, type: 'png', transformation: { width: w, height: h } })],
      alignment: AlignmentType.CENTER,
      spacing: { before: 130, after: 40 },
      keepNext: true,
    }),
    new Paragraph({
      children: [new TextRun({ text: caption, font: BODY, size: 19, italics: true, color: GREY })],
      alignment: AlignmentType.CENTER,
      spacing: { after: 170 },
    }),
  ];
}

function pngSize(buf) {
  return { w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
}

// ---------- tables ----------
function table(headers, rows, widths, opts = {}) {
  const hdr = new TableRow({
    tableHeader: true,
    children: headers.map((t, k) => new TableCell({
      shading: { type: ShadingType.CLEAR, fill: NAVY },
      width: { size: widths[k], type: WidthType.PERCENTAGE },
      margins: { top: 80, bottom: 80, left: 110, right: 110 },
      children: [new Paragraph({
        children: [new TextRun({ text: t, font: BODY, size: 20, bold: true, color: 'FFFFFF' })],
        spacing: { after: 0 },
      })],
    })),
  });
  const body = rows.map((r, ri) => new TableRow({
    children: r.map((cell, k) => new TableCell({
      shading: { type: ShadingType.CLEAR, fill: ri % 2 ? 'F2F7FC' : 'FFFFFF' },
      width: { size: widths[k], type: WidthType.PERCENTAGE },
      margins: { top: 75, bottom: 75, left: 110, right: 110 },
      children: (Array.isArray(cell) && cell[0] instanceof Paragraph) ? cell : [new Paragraph({
        children: runsOf(cell, { size: opts.size || 20 }).map((rr) => rr),
        spacing: { after: 0, line: 240 },
      })],
    })),
  }));
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.SINGLE, size: 4, color: BLUE },
      bottom: { style: BorderStyle.SINGLE, size: 4, color: BLUE },
      left: { style: BorderStyle.SINGLE, size: 4, color: BLUE },
      right: { style: BorderStyle.SINGLE, size: 4, color: BLUE },
      insideHorizontal: { style: BorderStyle.SINGLE, size: 2, color: 'BDD3E8' },
      insideVertical: { style: BorderStyle.SINGLE, size: 2, color: 'BDD3E8' },
    },
    rows: [hdr, ...body],
  });
}

// small text paragraph used inside table cells
const tp = (x, o = {}) => new Paragraph({
  children: runsOf(x, { size: o.size || 20, ...(o.run || {}) }),
  spacing: { after: o.after === undefined ? 40 : o.after, line: 240 },
  alignment: o.align,
});

module.exports = {
  NAVY, BLUE, DARKRED, DARKGREEN, AMBER, PURPLE, GREY, BODY, FORM, SZ,
  p, H1, H2, H3, bullet, steps, pageBreak, formula, mfrac, msqrt, f, b, i,
  callout, figure, table, tp, spacer, runsOf, qabox, mathBits, mathParts, setFigDir,
  panels, objectives,
};
