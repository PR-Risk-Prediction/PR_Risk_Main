import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(scriptDir, "..");
const config = JSON.parse(await fs.readFile(path.join(root, "config", "dataset.json"), "utf8"));
const dataDir = path.join(root, "data", config.dataset_version);
const reportDir = path.join(root, "reports", config.dataset_version);
const outputDir = path.join(root, "outputs", `pr_risk_taxonomy_${config.snapshot_date.replaceAll("-", "")}`);
await fs.mkdir(outputDir, { recursive: true });

function parseCsv(text) {
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { field += '"'; i += 1; }
      else if (char === '"') quoted = false;
      else field += char;
    } else if (char === '"') quoted = true;
    else if (char === ",") { row.push(field); field = ""; }
    else if (char === "\n") { row.push(field.replace(/\r$/, "")); rows.push(row); row = []; field = ""; }
    else field += char;
  }
  if (field.length || row.length) { row.push(field); rows.push(row); }
  return rows.filter((values, index) => index === 0 || values.some((value) => value !== ""));
}

function colName(index) {
  let value = index + 1;
  let result = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    result = String.fromCharCode(65 + remainder) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result;
}

function typedValue(header, value) {
  if (typeof value === "string") value = value.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, " ");
  if (value === "") return null;
  if (/(_count|_number|pilot_order)$/.test(header) || ["pr_count", "issue_count", "merged_pr_count", "szz_row_count", "candidate_link_count", "eligible_candidate_link_count", "candidate_episode_count"].includes(header)) {
    const number = Number(value);
    return Number.isFinite(number) ? number : value;
  }
  if (/_pct$/.test(header)) {
    const number = Number(value);
    return Number.isFinite(number) ? number / 100 : value;
  }
  // Keep source dates as ISO text. This preserves empty values as blank cells and
  // avoids spreadsheet engines rendering missing dates as the 1900 epoch.
  if (/_at$|_earliest$|_latest$/.test(header) && /^\d{4}-\d{2}-\d{2}/.test(value)) return `${value.slice(0, 10)} UTC`;
  if (value === "true") return true;
  if (value === "false") return false;
  return value;
}

function rowsToObjects(matrix) {
  const headers = matrix[0];
  return matrix.slice(1).map((row) => Object.fromEntries(headers.map((header, index) => [header, typedValue(header, row[index] ?? "")])));
}

function applyBase(sheet, usedRange) {
  sheet.showGridLines = false;
  usedRange.format.font = { name: "Arial", size: 10, color: "#222222" };
  usedRange.format.verticalAlignment = "center";
}

function styleRawTable(sheet, matrix, tableName) {
  const headers = matrix[0];
  const typed = [headers, ...matrix.slice(1).map((row) => headers.map((header, index) => typedValue(header, row[index] ?? "")))];
  const lastCol = colName(headers.length - 1);
  const lastRow = typed.length;
  const range = sheet.getRange(`A1:${lastCol}${lastRow}`);
  range.values = typed;
  applyBase(sheet, range);
  sheet.getRange(`A1:${lastCol}1`).format = {
    fill: "#1F4E78",
    font: { name: "Arial", size: 10, bold: true, color: "#FFFFFF" },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    wrapText: true,
    borders: { preset: "inside", style: "thin", color: "#FFFFFF" }
  };
  sheet.getRange(`A1:${lastCol}${lastRow}`).format.rowHeight = 18;
  sheet.getRange(`A1:${lastCol}${lastRow}`).format.autofitColumns();
  for (let index = 0; index < headers.length; index += 1) {
    const header = headers[index];
    const column = colName(index);
    let width = 15;
    if (/notes|description|excerpt|reason/.test(header)) width = 38;
    else if (/url/.test(header)) width = 28;
    else if (/database|collection|repository|tenant/.test(header)) width = 24;
    else if (/date|_at$|earliest|latest/.test(header)) width = 19;
    else if (/status|resolution|stratum|methods/.test(header)) width = 20;
    sheet.getRange(`${column}1:${column}${lastRow}`).format.columnWidth = width;
    if (/_pct$/.test(header)) sheet.getRange(`${column}2:${column}${lastRow}`).format.numberFormat = "0.0%";
  }
  sheet.freezePanes.freezeRows(1);
  return { headers, lastCol, lastRow };
}

const inventoryMatrix = parseCsv(await fs.readFile(path.join(dataDir, "data_inventory.csv"), "utf8"));
const pilotMatrix = parseCsv(await fs.readFile(path.join(dataDir, "pilot_review.csv"), "utf8"));
const observedMatrix = parseCsv(await fs.readFile(path.join(dataDir, "observed_status_resolution_values.csv"), "utf8"));
const validation = JSON.parse(await fs.readFile(path.join(reportDir, "validation_report.json"), "utf8"));
const manifest = JSON.parse(await fs.readFile(path.join(dataDir, "dataset_manifest.json"), "utf8"));
const inventoryObjects = rowsToObjects(inventoryMatrix);

const workbook = Workbook.create();
const summary = workbook.worksheets.add("Summary");
const pilot = workbook.worksheets.add("Pilot Review");
const inventory = workbook.worksheets.add("Inventory");
const observed = workbook.worksheets.add("Observed Values");
const checks = workbook.worksheets.add("Checks");
const readme = workbook.worksheets.add("ReadMe");

async function exportCheckpoint(label) {
  if (process.env.PRRT_WORKBOOK_CHECKPOINT !== label) return;
  workbook.recalculate();
  const checkpoint = await SpreadsheetFile.exportXlsx(workbook);
  await checkpoint.save(path.join(outputDir, `checkpoint_${label}.xlsx`));
  console.log(`Workbook checkpoint exported: ${label}`);
  process.exit(0);
}

summary.tabColor = "#1F4E78";
pilot.tabColor = "#D6A84B";
readme.tabColor = "#7F8C8D";

// Summary
summary.showGridLines = false;
summary.getRange("A2:K25").format.font = { name: "Arial", size: 10, color: "#222222" };
summary.getRange("A2").values = [["PR risk taxonomy dataset inventory"]];
summary.getRange("A2").format.font = { name: "Arial", size: 14, bold: true, color: "#1F1F1F" };
summary.getRange("A3:K3").format.borders = { bottom: { style: "thin", color: "#9FBAD0" } };
summary.getRange("A4").values = [[`Dataset ${config.dataset_version}. Snapshot ${config.snapshot_date}. Provisional candidates pending human review.`]];
summary.getRange("A4:K4").format.font = { name: "Arial", size: 10, italic: true, color: "#5B6573" };

summary.getRange("A6:B10").values = [
  ["Jira records", manifest.measured_counts.jira_records],
  ["Pull requests", manifest.measured_counts.pr_records],
  ["Base SZZ rows", manifest.measured_counts.base_szz_rows],
  ["Available projects", inventoryObjects.filter((row) => row.source_available === true).length],
  ["Configured projects", inventoryObjects.length]
];
summary.getRange("D6:E10").values = [
  ["Detected relationships", manifest.measured_counts.candidate_links],
  ["Provisional episodes", manifest.measured_counts.provisional_episodes],
  ["Related groups", validation.counts.related_groups],
  ["Pilot relationships", validation.counts.pilot_rows],
  ["Accepted links", validation.counts.accepted_links]
];
for (const rangeName of ["A6:B10", "D6:E10"]) {
  const range = summary.getRange(rangeName);
  range.format.borders = { preset: "outside", style: "thin", color: "#B8C5D1" };
  range.format.rowHeight = 22;
}
summary.getRange("A6:A10").format.fill = "#EAF0F5";
summary.getRange("D6:D10").format.fill = "#EAF0F5";
summary.getRange("B6:B10").format.font = { name: "Arial", size: 11, bold: true, color: "#1F4E78" };
summary.getRange("E6:E10").format.font = { name: "Arial", size: 11, bold: true, color: "#1F4E78" };
summary.getRange("B6:B10").format.numberFormat = "#,##0";
summary.getRange("E6:E10").format.numberFormat = "#,##0";

const availableProjects = inventoryObjects
  .filter((row) => row.source_available === true)
  .sort((a, b) => (b.candidate_episode_count ?? 0) - (a.candidate_episode_count ?? 0));
const projectTable = [["Project", "Jira records", "Pull requests", "Merged PRs", "Eligible links", "Episodes"]];
for (const row of availableProjects) projectTable.push([row.project, row.issue_count, row.pr_count, row.merged_pr_count, row.eligible_candidate_link_count, row.candidate_episode_count]);
summary.getRange(`A13:F${12 + projectTable.length}`).values = projectTable;
summary.getRange("A13:F13").format = { fill: "#1F4E78", font: { name: "Arial", size: 10, bold: true, color: "#FFFFFF" }, horizontalAlignment: "center", borders: { preset: "inside", style: "thin", color: "#FFFFFF" } };
summary.getRange(`A14:F${12 + projectTable.length}`).format.numberFormat = "#,##0";
summary.getRange(`A13:F${12 + projectTable.length}`).format.borders = { preset: "outside", style: "thin", color: "#B8C5D1" };
summary.getRange(`A13:F${12 + projectTable.length}`).format.rowHeight = 20;
summary.getRange("A1:A25").format.columnWidth = 22;
summary.getRange("B1:F25").format.columnWidth = 15;
summary.getRange("D1:D25").format.columnWidth = 23;
summary.getRange("E1:E25").format.columnWidth = 16;
summary.getRange("H6:I9").values = [
  ["Review gate", validation.status],
  ["Split status", "Provisional"],
  ["Formula/data checks", `${validation.checks.filter((check) => check.passed).length}/${validation.checks.length} passed`],
  ["Required action", "Complete human link review before modeling"]
];
summary.getRange("H6:H9").format.fill = "#FFF2CC";
summary.getRange("H6:I9").format.borders = { preset: "outside", style: "thin", color: "#D6A84B" };
summary.getRange("H1:H25").format.columnWidth = 22;
summary.getRange("I1:I25").format.columnWidth = 34;

console.log("Workbook stage: summary complete");
await exportCheckpoint("summary");

// Raw/review sheets
const pilotInfo = styleRawTable(pilot, pilotMatrix, "PilotReviewTable");
pilot.freezePanes.freezeColumns(4);
const pilotHeaderIndex = Object.fromEntries(pilotInfo.headers.map((header, index) => [header, index]));
for (const header of ["reviewer_1_status", "reviewer_1_reason_code", "reviewer_1_reason", "reviewer_2_status", "reviewer_2_reason_code", "reviewer_2_reason", "adjudicated_status", "adjudicated_reason_code", "adjudicated_reason"]) {
  const index = pilotHeaderIndex[header];
  if (index === undefined) continue;
  const column = colName(index);
  const range = pilot.getRange(`${column}2:${column}${pilotInfo.lastRow}`);
  range.format.fill = "#FFF2CC";
}
for (const header of ["jira_description_excerpt", "pr_body_excerpt", "evidence_excerpt"]) {
  const index = pilotHeaderIndex[header];
  if (index === undefined) continue;
  const column = colName(index);
  pilot.getRange(`${column}2:${column}${pilotInfo.lastRow}`).format.wrapText = true;
  pilot.getRange(`${column}2:${column}${pilotInfo.lastRow}`).format.verticalAlignment = "top";
}
pilot.getRange(`A2:${pilotInfo.lastCol}${pilotInfo.lastRow}`).format.rowHeight = 54;
console.log("Workbook stage: pilot complete");
await exportCheckpoint("pilot");

styleRawTable(inventory, inventoryMatrix, "InventoryTable");
styleRawTable(observed, observedMatrix, "ObservedValuesTable");
console.log("Workbook stage: source tables complete");
await exportCheckpoint("sources");

// Checks
checks.showGridLines = false;
checks.getRange("A2").values = [["Dataset validation checks"]];
checks.getRange("A2").format.font = { name: "Arial", size: 14, bold: true, color: "#1F1F1F" };
checks.getRange("A3:D3").format.borders = { bottom: { style: "thin", color: "#9FBAD0" } };
checks.getRange("A4").values = [[`Validation status: ${validation.status}. All links remain pending human review.`]];
checks.getRange("A6:D6").values = [["Check", "Passed", "Severity", "Details"]];
const checkRows = validation.checks.map((check) => [check.id, check.passed, check.severity, check.details]);
checks.getRange(`A7:D${6 + checkRows.length}`).values = checkRows;
checks.getRange("A6:D6").format = { fill: "#1F4E78", font: { name: "Arial", size: 10, bold: true, color: "#FFFFFF" }, horizontalAlignment: "center", borders: { preset: "inside", style: "thin", color: "#FFFFFF" } };
checks.getRange(`A6:D${6 + checkRows.length}`).format.font = { name: "Arial", size: 10 };
checks.getRange(`A6:D${6 + checkRows.length}`).format.borders = { preset: "outside", style: "thin", color: "#B8C5D1" };
checks.getRange(`A1:A${6 + checkRows.length}`).format.columnWidth = 32;
checks.getRange(`B1:C${6 + checkRows.length}`).format.columnWidth = 12;
checks.getRange(`D1:D${6 + checkRows.length}`).format.columnWidth = 58;
checks.freezePanes.freezeRows(6);
console.log("Workbook stage: checks complete");
await exportCheckpoint("checks");

// ReadMe and source note
readme.showGridLines = false;
readme.getRange("A2").values = [["Dataset use and review status"]];
readme.getRange("A2").format.font = { name: "Arial", size: 14, bold: true, color: "#1F1F1F" };
readme.getRange("A3:F3").format.borders = { bottom: { style: "thin", color: "#9FBAD0" } };
const readmeRows = [
  ["Dataset", config.dataset_version],
  ["Snapshot date", config.snapshot_date],
  ["Source", "Read-only local MongoDB snapshot; six available project databases"],
  ["Corpus status", "Provisional candidates pending human review"],
  ["Unit", "One Jira problem with one or more candidate fixing PRs"],
  ["Review rule", "Do not treat automated candidates as accepted links"],
  ["Method inputs", "Generate only after review and a frozen dataset version"],
  ["Coverage", "Observed defect-related risks; not every possible PR risk"],
  ["Raw snapshot", "Relationship-scoped source fields; original databases remain authoritative"],
  ["Citation", `Source: dataset manifest ${config.dataset_version}, snapshot ${config.snapshot_date}`]
];
readme.getRange(`A5:B${4 + readmeRows.length}`).values = readmeRows;
readme.getRange(`A5:A${4 + readmeRows.length}`).format = { fill: "#EAF0F5", font: { name: "Arial", size: 10, bold: true } };
readme.getRange(`A5:B${4 + readmeRows.length}`).format.borders = { preset: "outside", style: "thin", color: "#B8C5D1" };
readme.getRange(`A1:A${4 + readmeRows.length}`).format.columnWidth = 24;
readme.getRange(`B1:B${4 + readmeRows.length}`).format.columnWidth = 72;
readme.getRange(`A5:B${4 + readmeRows.length}`).format.rowHeight = 24;
console.log("Workbook stage: readme complete");
await exportCheckpoint("readme");

workbook.recalculate();
console.log("Workbook stage: recalculated");

console.log("Workbook stage: inspecting summary");
const summaryInspection = await workbook.inspect({ kind: "table", range: "Summary!A1:O25", include: "values,formulas", tableMaxRows: 25, tableMaxCols: 15, maxChars: 10000 });
await fs.writeFile(path.join(outputDir, "summary_inspection.ndjson"), summaryInspection.ndjson, "utf8");
console.log("Workbook stage: scanning formulas");
const errorInspection = await workbook.inspect({ kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: { useRegex: true, maxResults: 300 }, summary: "final formula error scan" });
await fs.writeFile(path.join(outputDir, "formula_error_scan.ndjson"), errorInspection.ndjson, "utf8");
console.log("Workbook stage: inspections complete");

const previews = [
  ["Summary", "A1:O25", "summary.png"],
  ["Pilot Review", "A1:AC12", "pilot_review.png"],
  ["Inventory", `A1:${colName(inventoryMatrix[0].length - 1)}10`, "inventory.png"],
  ["Observed Values", "A1:D15", "observed_values.png"],
  ["Checks", `A1:D${Math.min(24, 6 + checkRows.length)}`, "checks.png"],
  ["ReadMe", "A1:B15", "readme.png"]
];
for (const [sheetName, range, fileName] of previews) {
  console.log(`Workbook stage: rendering ${sheetName}`);
  const image = await workbook.render({ sheetName, range, scale: sheetName === "Pilot Review" || sheetName === "Inventory" ? 0.7 : 1.2, format: "png" });
  await fs.writeFile(path.join(outputDir, fileName), new Uint8Array(await image.arrayBuffer()));
}

console.log("Workbook stage: exporting xlsx");
const output = await SpreadsheetFile.exportXlsx(workbook);
const outputPath = path.join(outputDir, "pr_risk_taxonomy_inventory.xlsx");
await output.save(outputPath);

// Re-open the saved artifact so verification covers the actual XLSX delivered to
// the user, not only the in-memory workbook.
console.log("Workbook stage: re-opening saved xlsx");
const savedBlob = await FileBlob.load(outputPath);
const savedWorkbook = await SpreadsheetFile.importXlsx(savedBlob);
savedWorkbook.recalculate();
const savedSheets = await savedWorkbook.inspect({ kind: "sheet", include: "id,name" });
const savedErrors = await savedWorkbook.inspect({ kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: { useRegex: true, maxResults: 300 }, summary: "saved workbook formula error scan" });
await fs.writeFile(path.join(outputDir, "saved_workbook_verification.ndjson"), `${savedSheets.ndjson}\n${savedErrors.ndjson}`, "utf8");
const savedSummaryImage = await savedWorkbook.render({ sheetName: "Summary", range: "A1:O25", scale: 1.2, format: "png" });
await fs.writeFile(path.join(outputDir, "summary_saved.png"), new Uint8Array(await savedSummaryImage.arrayBuffer()));

console.log(JSON.stringify({ output: outputPath, previews: previews.map((item) => item[2]), validation_status: validation.status, saved_workbook_verified: true }, null, 2));

