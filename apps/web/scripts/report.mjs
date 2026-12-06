// Builds docs/report/report.pdf from the section files: `pnpm report` (see docs/report/README.md).
// Markdown becomes one HTML page with a cover, which Chromium prints to A4. A missing section
// prints as "To be written", so the PDF can be built before every section is in.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {chromium} from "@playwright/test";
import {marked} from "marked";

const DIR = path.resolve(import.meta.dirname, "../../../docs/report");

// File, role, and the title used while the file does not exist. Read in this order.
const SECTIONS = [
    ["introduction.md", "Role 4 · Front-end"],
    ["pipeline.md", "Role 1 · Pipeline and worker"],
    ["backend.md", "Role 3 · Back-end, database and infrastructure", "Back-end, database and API"],
    ["ml.md", "Role 2 · Machine learning"],
    ["frontend.md", "Role 4 · Front-end"],
];

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
const contents = [];
const body = SECTIONS.map(([file, role, fallback], i) => {
    const n = i + 1;
    const f = path.join(DIR, file);
    let md = fs.existsSync(f) ? fs.readFileSync(f, "utf8") : `# ${fallback}\n\n*To be written.*\n`;
    const title = md.match(/^# (.+)$/m)[1];
    contents.push([n, title, role]);
    md = md.replace(/^# .+$/m, "");
    // Each file numbers its own sections ("## 2. Scoring logic"); in the PDF that is "4.2 Scoring logic".
    md = md.replace(/^## (\d+)\. /gm, (_, k) => `## ${n}.${k} `);
    return `<section><h1><span class="num">${n}</span>${esc(title)}</h1><p class="role">${role}</p>${marked.parse(md)}</section>`;
}).join("\n");

const html = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<base href="${pathToFileURL(DIR).href}/">
<style>
@page { size: A4; margin: 20mm 19mm 18mm; }
body { font: 10.5pt/1.5 "Segoe UI", Arial, sans-serif; color: #222; }
h1 { font-size: 20pt; margin: 0 0 2pt; color: #111; }
h1 .num { color: #1d4ed8; margin-right: 10pt; }
.role { color: #666; margin: 0 0 14pt; font-size: 10pt; }
h2 { font-size: 13pt; color: #1d4ed8; margin: 16pt 0 5pt; break-after: avoid; }
h3 { font-size: 11pt; margin: 12pt 0 4pt; break-after: avoid; }
p, li { margin: 0 0 6pt; } ul { padding-left: 16pt; margin: 0 0 8pt; }
section + section { margin-top: 26pt; }
section > h1 { break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9.5pt; break-inside: avoid; }
th, td { border: 1px solid #d9d9d9; padding: 3pt 6pt; text-align: left; vertical-align: top; }
th { background: #eef2fb; }
code { font: 9pt Consolas, monospace; color: #1e3a8a; }
pre { background: #f5f7fb; padding: 7pt 9pt; font-size: 8.5pt; break-inside: avoid; white-space: pre-wrap; }
pre code { color: #222; }
img { display: block; max-width: 100%; max-height: 120mm; margin: 8pt auto 2pt; border: 1px solid #e3e3e3; }
img[src*="ui-"] { max-height: 92mm; } img[src*="ui-phone"] { max-height: 82mm; }
p:has(> img) { break-inside: avoid; break-after: avoid; margin: 0; }
p:has(> em:only-child) { font-size: 9pt; color: #555; text-align: center; }
.cover { height: 240mm; display: flex; flex-direction: column; justify-content: center; break-after: page; }
.cover .brand { color: #1d4ed8; font-weight: 700; font-size: 15pt; }
.cover h1 { font-size: 32pt; margin: 6pt 0 10pt; }
.cover p { color: #555; font-size: 12pt; max-width: 140mm; }
.toc { margin-top: 26pt; } .toc li { list-style: none; margin: 0 0 5pt; font-size: 11pt; }
.toc .n { color: #1d4ed8; font-weight: 700; display: inline-block; width: 18pt; }
.toc .r { color: #777; font-size: 9.5pt; margin-left: 6pt; }
</style></head><body>
<div class="cover">
  <div class="brand">SmartHelix</div>
  <h1>One directory for Greek SMEs, young entrepreneurs and freelancers</h1>
  <p>Final report · Hackathon Project 2 · December 2026</p>
  <ul class="toc">${contents.map(([n, t, r]) => `<li><span class="n">${n}</span>${esc(t)}<span class="r">${r}</span></li>`).join("")}</ul>
</div>
${body}
</body></html>`;

// The page loads the figures from docs/report, so it is written as a file and opened from disk.
const page = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "report-")), "report.html");
fs.writeFileSync(page, html);
const browser = await chromium.launch({channel: process.env.PW_CHANNEL || undefined});
try {
    const tab = await browser.newPage();
    await tab.goto(pathToFileURL(page).href, {waitUntil: "networkidle"});
    await tab.pdf({
        path: path.join(DIR, "report.pdf"),
        format: "A4",
        displayHeaderFooter: true,
        headerTemplate: "<span></span>",
        footerTemplate: '<div style="width:100%;text-align:center;font:8pt Arial;color:#888"><span class="pageNumber"></span></div>',
        margin: {top: "20mm", bottom: "18mm", left: "19mm", right: "19mm"},
        printBackground: true,
    });
} finally {
    await browser.close();
    fs.rmSync(path.dirname(page), {recursive: true, force: true});
}
console.log(`written ${path.join(DIR, "report.pdf")}`);
