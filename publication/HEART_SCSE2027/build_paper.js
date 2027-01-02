// Builds the SCSE 2027 manuscript (IEEE conference A4, two-column) as .docx.
// Every number in the evaluation is read from env testing/results/*.json.
//
//   node build_paper.js            -> HEART_SCSE2027_submission_blind.docx (double-blind)
//   node build_paper.js --camera   -> HEART_SCSE2027_camera_ready.docx (with authors)
//
// Needs the `docx` npm package (v9).
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, AlignmentType,
  WidthType, BorderStyle, SectionType, VerticalAlign, LineRuleType, TabStopType,
} = require("docx");

const CAMERA = process.argv.includes("--camera");
const HERE = __dirname;
const REPO = path.join(HERE, "..", "..");
const RES = path.join(REPO, "env testing", "results");
const FIG = path.join(HERE, "figures");
const J = (f) => JSON.parse(fs.readFileSync(path.join(RES, f), "utf8"));
const R = require("./results_digest.js")(J, REPO);   // every number, derived from result files

// ---------------------------------------------------------------- IEEE A4 geometry & type
const MM = 56.6929;                       // DXA per millimetre
const PAGE = { width: 11906, height: 16838 };
const MARGIN = { top: Math.round(19 * MM), bottom: Math.round(43 * MM), left: Math.round(14.32 * MM), right: Math.round(14.32 * MM) };
const COL_GAP = Math.round(4.22 * MM);
const COL_W = Math.round((PAGE.width - MARGIN.left - MARGIN.right - COL_GAP) / 2);   // ~88.9 mm
const FONT = "Times New Roman";
const pt = (n) => n * 2;                  // half-points

// ---------------------------------------------------------------- inline text helpers
// Text spec: string, or array of strings / {t, i, b, sc, sup, sub} runs.
function runs(spec, base = {}) {
  const parts = Array.isArray(spec) ? spec : [spec];
  return parts.map((p) => {
    const o = typeof p === "string" ? { t: p } : p;
    return new TextRun({
      text: o.t, font: FONT, size: base.size || pt(10), italics: !!(o.i || base.i), bold: !!(o.b || base.b),
      smallCaps: !!(o.sc || base.sc), superScript: !!o.sup, subScript: !!o.sub,
    });
  });
}
const it = (t) => ({ t, i: true });
const bd = (t) => ({ t, b: true });
const code = (t) => ({ t, i: true });

function P(spec, opts = {}) {
  return new Paragraph({
    children: runs(spec, opts),
    alignment: opts.align || AlignmentType.JUSTIFIED,
    indent: { firstLine: opts.noIndent ? 0 : 288, left: opts.left || 0, hanging: opts.hanging },
    spacing: { before: opts.before || 0, after: opts.after || 0, line: 240, lineRule: LineRuleType.AUTO },
    keepNext: !!opts.keepNext,
  });
}

let h1n = 0, h2n = 0;
const ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"];
function H1(title) {
  h1n += 1; h2n = 0;
  return new Paragraph({
    children: runs(`${ROMAN[h1n - 1]}. ${title}`, { sc: true }),
    alignment: AlignmentType.CENTER,
    spacing: { before: pt(8) * 10, after: pt(4) * 10 },
    keepNext: true,
  });
}
function H1u(title) {   // unnumbered (Acknowledgment, References)
  return new Paragraph({
    children: runs(title, { sc: true }), alignment: AlignmentType.CENTER,
    spacing: { before: pt(8) * 10, after: pt(4) * 10 }, keepNext: true,
  });
}
function H2(title) {
  h2n += 1;
  return new Paragraph({
    children: runs(`${String.fromCharCode(64 + h2n)}. ${title}`, { i: true }),
    alignment: AlignmentType.LEFT,
    spacing: { before: pt(4) * 10, after: pt(2) * 10 },
    keepNext: true,
  });
}

let figN = 0, tabN = 0;
function figure(file, caption, widthIn = 3.45) {
  figN += 1;
  const buf = fs.readFileSync(path.join(FIG, file));
  const w = buf.readUInt32BE(16), h = buf.readUInt32BE(20);          // PNG IHDR
  const pxW = Math.round(widthIn * 96), pxH = Math.round(pxW * h / w);
  return [
    new Paragraph({
      children: [new ImageRun({ type: "png", data: buf, transformation: { width: pxW, height: pxH },
        altText: { title: `Fig. ${figN}`, description: caption, name: file } })],
      alignment: AlignmentType.CENTER, spacing: { before: 120, after: 40 }, keepNext: true,
    }),
    new Paragraph({
      children: runs([{ t: `Fig. ${figN}.  ` }, ...[].concat(caption)], { size: pt(8) }),
      alignment: AlignmentType.JUSTIFIED, spacing: { after: 160 },
    }),
  ];
}

const thin = { style: BorderStyle.SINGLE, size: 4, color: "000000" };
const none = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
// rows: array of arrays of cell specs; first row is the header. widths in DXA, summing to the table width.
function table(title, rows, widths, opts = {}) {
  tabN += 1;
  const total = widths.reduce((a, b) => a + b, 0);
  const trs = rows.map((row, ri) => new TableRow({
    tableHeader: ri === 0,
    cantSplit: true,
    children: row.map((cell, ci) => new TableCell({
      width: { size: widths[ci], type: WidthType.DXA },
      verticalAlign: VerticalAlign.CENTER,
      margins: { top: 20, bottom: 20, left: 50, right: 50 },
      borders: {
        top: ri === 0 ? thin : none,
        bottom: ri === 0 || ri === rows.length - 1 ? thin : none,
        left: none, right: none,
      },
      children: [new Paragraph({
        children: runs(cell, { size: pt(8), b: ri === 0 }),
        alignment: (opts.align ? opts.align[ci] === "l" : ci === 0) ? AlignmentType.LEFT : AlignmentType.CENTER,
        keepNext: ri < rows.length - 1,      // keep the whole table in one column
      })],
    })),
  }));
  return [
    new Paragraph({ children: runs(`TABLE ${ROMAN[tabN - 1]}`, { size: pt(8), sc: true }), alignment: AlignmentType.CENTER, spacing: { before: 120 }, keepNext: true }),
    new Paragraph({ children: runs(title, { size: pt(8), sc: true }), alignment: AlignmentType.CENTER, spacing: { after: 60 }, keepNext: true }),
    new Table({ rows: trs, width: { size: total, type: WidthType.DXA }, columnWidths: widths, alignment: AlignmentType.CENTER }),
    new Paragraph({ children: [], spacing: { after: 120 } }),
  ];
}

// numbered list rendered as hanging paragraphs (IEEE style uses inline numbering)
function item(label, spec) {
  return new Paragraph({
    children: runs([label + "\u00A0", ...[].concat(spec)]),
    alignment: AlignmentType.JUSTIFIED, indent: { left: 216, hanging: 216 }, spacing: { after: 20 },
  });
}

module.exports = { P, H1, H1u, H2, figure, table, item, it, bd, code, runs, R, CAMERA, FONT, pt,
  PAGE, MARGIN, COL_GAP, COL_W, Document, Packer, Paragraph, TextRun, AlignmentType, SectionType, LineRuleType };

if (require.main === module) {
  const content = require("./paper_content.js")(module.exports);
  const doc = new Document({
    creator: CAMERA ? "Author" : "Anonymous",
    title: content.title,
    description: "IEEE SCSE 2027 manuscript",
    styles: { default: { document: { run: { font: FONT, size: pt(10) } } } },
    sections: [
      {
        properties: { page: { size: PAGE, margin: MARGIN }, column: { count: 1 } },
        children: content.front,
      },
      {
        properties: { type: SectionType.CONTINUOUS, page: { size: PAGE, margin: MARGIN },
          column: { count: 2, space: COL_GAP, equalWidth: true } },
        children: content.body,
      },
    ],
  });
  const out = path.join(HERE, CAMERA ? "HEART_SCSE2027_camera_ready.docx" : "HEART_SCSE2027_submission_blind.docx");
  Packer.toBuffer(doc).then((b) => { fs.writeFileSync(out, b); console.log("wrote", out); });
}
