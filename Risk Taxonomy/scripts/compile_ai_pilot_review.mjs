import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(scriptDir, "..");
const config = JSON.parse(await fs.readFile(path.join(root, "config", "dataset.json"), "utf8"));
const pilotPath = path.join(root, "data", config.dataset_version, "pilot_review.csv");
const reviewDir = path.join(root, "review");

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

function csvCell(value) {
  if (value === null || value === undefined) return "";
  const text = String(value);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

const matrix = parseCsv(await fs.readFile(pilotPath, "utf8"));
const headers = matrix[0];
const pilotRows = matrix.slice(1).map((values) => Object.fromEntries(headers.map((header, index) => [header, values[index] ?? ""])));
const reviewFiles = ["ai_reviewer_1_part1.jsonl", "ai_reviewer_1_part2.jsonl", "ai_reviewer_1_addendum.jsonl"];
const reviews = [];
for (const file of reviewFiles) {
  const lines = (await fs.readFile(path.join(reviewDir, file), "utf8")).split(/\r?\n/).filter(Boolean);
  for (const line of lines) reviews.push({ ...JSON.parse(line), source_file: file });
}

const currentIds = new Set(pilotRows.map((row) => row.link_id));
const byLink = new Map();
for (const review of reviews) if (currentIds.has(review.link_id)) byLink.set(review.link_id, review);
const reviewHeaders = [
  "ai_status", "ai_reason_code", "ai_reason", "ai_problem_described", "ai_pr_addresses_problem",
  "ai_pr_merged", "ai_text_sufficient", "ai_coordinated_prs_needed", "ai_duplicate_backport_or_entangled",
  "reviewer_type", "ai_review_source"
];
const outputHeaders = [...headers, ...reviewHeaders];
const outputRows = pilotRows.map((row) => {
  const review = byLink.get(row.link_id);
  return [
    ...headers.map((header) => row[header]),
    review?.status, review?.reason_code, review?.reason, review?.problem_described, review?.pr_addresses_problem,
    review?.pr_merged, review?.text_sufficient, review?.coordinated_prs_needed, review?.duplicate_backport_or_entangled,
    review?.reviewer_type, review?.source_file
  ];
});
const csv = [outputHeaders, ...outputRows].map((row) => row.map(csvCell).join(",")).join("\n") + "\n";
await fs.writeFile(path.join(reviewDir, "ai_assisted_pilot_review.csv"), csv, "utf8");

const statusCounts = {};
for (const review of byLink.values()) statusCounts[review.status] = (statusCounts[review.status] ?? 0) + 1;
const summary = {
  dataset_version: config.dataset_version,
  pilot_rows: pilotRows.length,
  ai_reviewed_current_rows: byLink.size,
  coverage_complete: byLink.size === pilotRows.length,
  status_counts: statusCounts,
  missing_current_rows: pilotRows.filter((row) => !byLink.has(row.link_id)).map((row) => ({ pilot_order: Number(row.pilot_order), link_id: row.link_id, jira_key: row.jira_key, pr_id: row.pr_id })),
  superseded_review_rows: reviews.filter((review) => !currentIds.has(review.link_id)).length,
  warning: "AI-assisted recommendations are not human review decisions and are not applied to canonical links or episodes."
};
await fs.writeFile(path.join(reviewDir, "ai_assisted_pilot_review_summary.json"), `${JSON.stringify(summary, null, 2)}\n`, "utf8");
console.log(JSON.stringify(summary, null, 2));
