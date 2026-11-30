// Builds docs/workflow_overview.pptx: the GRTHub sequencing data flow, from an
// iLab request to Nextcloud delivery, contrasted with the HPC3 workflow.
//
//   npm install pptxgenjs@3.12.0      (once, anywhere on NODE_PATH)
//   node docs/workflow_overview_slides.js [out.pptx]
//
// Content lives in this file; edit and rebuild rather than editing the .pptx.
const path = require("path");
const pptxgen = require("pptxgenjs");

const OUT = process.argv[2] || path.join(__dirname, "workflow_overview.pptx");

const COLOR = {
  ink: "1D2B36",      // body text
  teal: "0F4C5C",     // dominant
  tint: "E3EEF0",     // card fill
  mid: "5F7F8A",      // muted text
  accent: "E36414",   // one sharp accent
  white: "FFFFFF",
};
const HEAD = "Cambria";
const BODY = "Calibri";

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9"; // 10 x 5.625 in
pres.title = "GRTHub sequencing data flow";
pres.author = "GRTHub";

pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: COLOR.white },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 9, h: 0.75,
      fontFace: HEAD, fontSize: 28, bold: true, color: COLOR.teal, valign: "middle", margin: 0 },
      text: "" } },
    { text: { text: "GRTHub · BCL conversion workflow", options: { x: 0.5, y: 5.2, w: 6, h: 0.3,
      fontFace: BODY, fontSize: 10, color: COLOR.mid, margin: 0 } } },
  ],
  slideNumber: { x: 9.0, y: 5.2, w: 0.5, h: 0.3, fontFace: BODY, fontSize: 10, color: COLOR.mid, align: "right" },
});

function titled(title) {
  const slide = pres.addSlide({ masterName: "CONTENT" });
  slide.addText(title, { placeholder: "title" });
  return slide;
}

// A row of numbered step boxes joined by arrows.
function flow(slide, steps, { y = 1.5, h = 1.1, x0 = 0.5, width = 9, highlight = -1, fontSize = 12 } = {}) {
  const gap = 0.22;
  const w = (width - gap * (steps.length - 1)) / steps.length;
  steps.forEach((label, i) => {
    const x = x0 + i * (w + gap);
    const on = i === highlight;
    slide.addShape(pres.shapes.ROUNDED_RECTANGLE, {
      x, y, w, h, rectRadius: 0.08,
      fill: { color: on ? COLOR.accent : COLOR.teal }, line: { color: on ? COLOR.accent : COLOR.teal },
      objectName: `step ${i + 1}`,
    });
    slide.addText(label, { x, y, w, h, isTextBox: true, align: "center", valign: "middle",
      fontFace: BODY, fontSize, bold: true, color: COLOR.white, margin: 0.04 });
    if (i < steps.length - 1) {
      slide.addShape(pres.shapes.RIGHT_ARROW, {
        x: x + w + 0.04, y: y + h / 2 - 0.08, w: gap - 0.08, h: 0.16,
        fill: { color: COLOR.mid }, line: { color: COLOR.mid },
      });
    }
  });
}

// Cards in a grid: [{ head, lines: [] }]
function cards(slide, items, { y = 1.35, cols = 3, h = 3.5, x0 = 0.5, width = 9, bodySize = 13 } = {}) {
  const gap = 0.3;
  const rows = Math.ceil(items.length / cols);
  const w = (width - gap * (cols - 1)) / cols;
  const ch = (h - gap * (rows - 1)) / rows;
  items.forEach((item, i) => {
    const x = x0 + (i % cols) * (w + gap);
    const yy = y + Math.floor(i / cols) * (ch + gap);
    slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: yy, w, h: ch, rectRadius: 0.06,
      fill: { color: COLOR.tint }, line: { color: COLOR.tint }, objectName: `card ${i + 1}` });
    const runs = [{ text: item.head, options: { bold: true, color: COLOR.teal, fontSize: bodySize + 2, breakLine: true } }];
    item.lines.forEach((line, j) => runs.push({ text: line, options: {
      bullet: true, color: COLOR.ink, fontSize: bodySize, paraSpaceBefore: 3, breakLine: j < item.lines.length - 1 } }));
    slide.addText(runs, { x: x + 0.15, y: yy + 0.12, w: w - 0.3, h: ch - 0.24, isTextBox: true,
      fontFace: BODY, valign: "top", margin: 0 });
  });
}

function note(slide, text, y = 4.65) {
  slide.addText(text, { x: 0.5, y, w: 9, h: 0.65, isTextBox: true, fontFace: BODY, fontSize: 12,
    italic: true, color: COLOR.mid, margin: 0 });
}

// 1. Title ---------------------------------------------------------------------
{
  const slide = pres.addSlide();
  slide.background = { color: COLOR.teal };
  slide.addText("From iLab request to delivered FASTQs", { x: 0.6, y: 1.2, w: 8.8, h: 1.5, isTextBox: true,
    fontFace: HEAD, fontSize: 36, bold: true, color: COLOR.white, margin: 0 });
  slide.addText("GRTHub sequencing data flow on the DRAGEN server, and how it differs on HPC3",
    { x: 0.6, y: 2.85, w: 8.8, h: 0.9, isTextBox: true, fontFace: BODY, fontSize: 18, color: COLOR.tint, margin: 0 });
  slide.addText("bcl_conversion pipeline · NovaSeqX / MiSeq i100", { x: 0.6, y: 4.7, w: 8.8, h: 0.4,
    isTextBox: true, fontFace: BODY, fontSize: 12, color: COLOR.tint, margin: 0 });
}

// 2. Overview --------------------------------------------------------------------
{
  const slide = titled("The whole flow at a glance");
  flow(slide, ["iLab request", "Metadata workbook", "Run setup", "Processing", "Publish", "Backups", "Nextcloud + email"],
    { y: 1.45, h: 1.0, fontSize: 11 });
  const who = [
    ["Customer", 0, 1], ["GRTHub staff", 1, 3], ["Pipeline, launched by cron", 3, 7],
  ];
  const gap = 0.22, w = (9 - gap * 6) / 7;
  who.forEach(([label, a, b]) => {
    const x = 0.5 + a * (w + gap);
    const ww = (b - a) * (w + gap) - gap;
    slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 2.65, w: ww, h: 0.4, rectRadius: 0.05,
      fill: { color: COLOR.tint }, line: { color: COLOR.tint } });
    slide.addText(label, { x, y: 2.65, w: ww, h: 0.4, isTextBox: true, align: "center", valign: "middle",
      fontFace: BODY, fontSize: 12, color: COLOR.teal, bold: true, margin: 0 });
  });
  slide.addText([
    { text: "Manual: ", options: { bold: true, color: COLOR.accent } },
    { text: "building the workbook and running setup. ", options: { color: COLOR.ink, breakLine: true } },
    { text: "Automatic: ", options: { bold: true, color: COLOR.teal } },
    { text: "everything from CopyComplete.txt onward, one run at a time.", options: { color: COLOR.ink } },
  ], { x: 0.5, y: 3.4, w: 9, h: 0.9, isTextBox: true, fontFace: BODY, fontSize: 15, margin: 0 });
}

// 3. iLab -> workbook (today) -------------------------------------------------------
{
  const slide = titled("Today: staff build the workbook by hand");
  flow(slide, ["iLab request form", "Staff read it", "Workbook (.xlsx)"], { y: 1.3, h: 0.75, width: 5.2, highlight: 1, fontSize: 12 });
  cards(slide, [
    { head: "Summary sheet", lines: ["Lane, group, project name", "Masking (R1/I1/I2/R2 cycles)", "Sample-sheet tab per project"] },
    { head: "Per-project tabs", lines: ["Sample names", "i7 / i5 barcodes as submitted", "Lab ID + order ID (e.g. 1126I-25)"] },
  ], { x0: 0.5, y: 2.3, width: 5.2, cols: 2, h: 2.2, bodySize: 12 });
  slide.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 6.1, y: 1.3, w: 3.4, h: 3.2, rectRadius: 0.06,
    fill: { color: COLOR.white }, line: { color: COLOR.accent, width: 1.5 } });
  slide.addText([
    { text: "No iLab API access", options: { bold: true, color: COLOR.accent, fontSize: 16, breakLine: true } },
    { text: "Everything is copied by hand from the request form.", options: { bullet: true, breakLine: true } },
    { text: "Barcode errors surface only after conversion, as near-empty samples.", options: { bullet: true, breakLine: true } },
    { text: "pixi run validate catches format and collision problems, not wrong sequences.", options: { bullet: true } },
  ], { x: 6.25, y: 1.42, w: 3.1, h: 2.95, isTextBox: true, fontFace: BODY, fontSize: 13, color: COLOR.ink,
    valign: "top", paraSpaceAfter: 4, margin: 0 });
}

// 4. Run setup ---------------------------------------------------------------------
{
  const slide = titled("Run setup on the DRAGEN server");
  flow(slide, ["git clone → run dir", "copy workbook to metadata/", "pixi run init", "pixi run validate", "pixi run dry-run", "add cron lines"],
    { y: 1.4, h: 1.0, fontSize: 12 });
  cards(slide, [
    { head: "Config", lines: ["init prefills library, metadata, data_dir", "Operator sets email addresses"] },
    { head: "Cron", lines: ["Every 30 min until CopyComplete.txt", "Then all → publish → backups"] },
    { head: "Guards", lines: ["One run converts at a time (host lock)", "WAIT_FOR=<previous run> fixes order"] },
  ], { y: 2.7, h: 1.85, bodySize: 12 });
}

// 5. Processing ----------------------------------------------------------------------
{
  const slide = titled("Processing: pixi run all");
  flow(slide, ["Sample sheets per lane", "DRAGEN BCL Convert", "RC barcode check", "Rename FASTQs", "fastp QC + plots", "Reports + read counts"],
    { y: 1.4, h: 1.0, highlight: 2, fontSize: 12 });
  cards(slide, [
    { head: "Reverse complement", lines: ["Undetermined reads checked for flipped barcodes", "RC pass, then best pass per sample"] },
    { head: "Outputs", lines: ["output/laneN/<project>/ FASTQs + md5sums", "Per-order HTML/PDF report"] },
    { head: "Alerts", lines: ["Low-reads email to staff", "Read-count CSV to staff"] },
  ], { y: 2.7, h: 1.85, bodySize: 12 });
}

// 6. Publish --------------------------------------------------------------------------
{
  const slide = titled("Publish: mirror, then email each order");
  flow(slide, ["sync_run to JBOD mirror", "verify sizes", "snakemake --touch all", "send order emails"],
    { y: 1.4, h: 1.0, fontSize: 13 });
  cards(slide, [
    { head: "Where", lines: ["JBOD share: nextshare/bcl_convert/<run>", "The folder Nextcloud serves"] },
    { head: "Email receipts", lines: ["Reports/order_<id>/.email_receipt blocks repeats", "publish clears all receipts: re-mails every order"] },
  ], { y: 2.7, h: 1.85, cols: 2, bodySize: 13 });
}

// 7. Backups ----------------------------------------------------------------------------
{
  const slide = titled("Backups run after publish succeeds");
  cards(slide, [
    { head: "HPC3 raw", lines: ["backup_raw_run.sh", "BCLs → HPC3 NSRaw"] },
    { head: "HPC3 processed", lines: ["backup_processed_run.sh", "Run dir → NSProcessed", "Verified after copy"] },
    { head: "USB drive", lines: ["sync_usb.sh", "output/ only, flattened", "Verified against source"] },
  ], { y: 1.35, h: 2.2, bodySize: 13 });
  note(slide, "Each step leaves .post_<step>.done; a failed step retries on the next cron tick. Staging is deleted only when all copies verify.", 3.85);
}

// 8. Sharing ------------------------------------------------------------------------------
{
  const slide = titled("What the customer receives");
  flow(slide, ["Order email", "Order report (HTML/PDF)", "Nextcloud share link", "Download FASTQs"],
    { y: 1.4, h: 1.0, fontSize: 13 });
  cards(slide, [
    { head: "In the report", lines: ["Reads + QC plots per sample", "md5 checksums"] },
    { head: "Download options", lines: ["Browser", "wget / curl", "HPC instructions"] },
    { head: "Staff copies", lines: ["Read-count CSV email", "Low-reads alerts"] },
  ], { y: 2.7, h: 1.85, bodySize: 13 });
}

// 9. DRAGEN server vs HPC3 -------------------------------------------------------------------
{
  const slide = titled("DRAGEN server vs HPC3");
  const H = (t) => ({ text: t, options: { bold: true, color: COLOR.white, fill: { color: COLOR.teal } } });
  const L = (t) => ({ text: t, options: { bold: true, color: COLOR.teal } });
  const rows = [
    [H(""), H("DRAGEN server (this repo)"), H("HPC3 (bcl_conversion_hpc3)")],
    [L("Conversion"), "DRAGEN FPGA, local /staging", "bcl-convert in Singularity, Slurm jobs"],
    [L("Speed"), "Fast; one run at a time", "Slower; waits in the queue"],
    [L("Workflows"), "One Snakefile: convert → deliver", "Two: convert on HPC3, writes handoff/"],
    [L("Delivery"), "Same run: publish + emails", "rsync to DRAGEN server, then run_delivery.sh"],
    [L("Needs"), "DRAGEN licence, cron on server", "ucightf groups + Slurm account"],
    [L("Use when"), "Normal production runs", "DRAGEN busy or down; no FPGA needed"],
  ];
  slide.addTable(rows, { x: 0.5, y: 1.3, w: 9, colW: [1.5, 3.75, 3.75], fontFace: BODY, fontSize: 12,
    color: COLOR.ink, border: { type: "solid", pt: 0.75, color: "C9D9DD" }, rowH: 0.45, valign: "middle",
    fill: { color: COLOR.white } });
}

// 10. Alternative: iLab-fed metadata ------------------------------------------------------------
{
  const slide = titled("Alternative: feed the workflow from iLab");
  flow(slide, ["iLab API", "Export script", "Draft workbook", "Staff assign lanes + review", "pixi run validate", "Same pipeline"],
    { y: 1.3, h: 0.95, highlight: 3, fontSize: 12 });
  cards(slide, [
    { head: "Would gain", lines: ["No retyping of names and barcodes", "Order IDs + contacts straight from iLab", "Barcode kit names checked against known sets"] },
    { head: "Needs first", lines: ["iLab API access (not available today)", "Structured barcode fields on the request form", "Mapping from iLab fields to workbook columns"] },
    { head: "Still manual", lines: ["Lane + group packing", "Masking per run", "Final review before cron"] },
  ], { y: 2.5, h: 2.05, bodySize: 12 });
}

pres.writeFile({ fileName: OUT }).then((f) => console.log(`wrote ${f}`));
