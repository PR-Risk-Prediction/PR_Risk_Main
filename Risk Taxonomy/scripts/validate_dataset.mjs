import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(scriptDir, "..");
const datasetConfig = JSON.parse(fs.readFileSync(path.join(root, "config", "dataset.json"), "utf8"));
const projectsConfig = JSON.parse(fs.readFileSync(path.join(root, "config", "projects.json"), "utf8"));
const version = datasetConfig.dataset_version;
const rawRoot = path.join(root, "raw", datasetConfig.snapshot_date);
const dataRoot = path.join(root, "data", version);
const methodRoot = path.join(root, "method_inputs", version);
const reportRoot = path.join(root, "reports", version);
const reviewCandidateRoot = path.join(root, "review", "candidates", version);
const configuredIssueKeyPattern = new RegExp(`\\b(?:${projectsConfig.projects.map((project) => project.project_key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})-\\d+\\b`, "i");

function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

function hashFile(filePath) {
  const hash = crypto.createHash("sha256");
  const fd = fs.openSync(filePath, "r");
  const buffer = Buffer.allocUnsafe(1024 * 1024);
  try {
    let bytesRead = 0;
    do {
      bytesRead = fs.readSync(fd, buffer, 0, buffer.length, null);
      if (bytesRead > 0) hash.update(buffer.subarray(0, bytesRead));
    } while (bytesRead > 0);
  } finally {
    fs.closeSync(fd);
  }
  return hash.digest("hex");
}

function parseJsonl(filePath) {
  const text = fs.readFileSync(filePath, "utf8");
  const rows = [];
  for (const [index, line] of text.split("\n").entries()) {
    if (!line.trim()) continue;
    try {
      rows.push(JSON.parse(line));
    } catch (error) {
      throw new Error(`${path.relative(root, filePath)} line ${index + 1}: ${error.message}`);
    }
  }
  return rows;
}

function countJsonl(filePath) {
  if (!fs.existsSync(filePath)) return 0;
  const buffer = fs.readFileSync(filePath);
  let count = 0;
  for (const byte of buffer) if (byte === 10) count += 1;
  if (buffer.length && buffer[buffer.length - 1] !== 10) count += 1;
  return count;
}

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
  if (!rows.length) return [];
  const headers = rows[0];
  return rows.slice(1).filter((values) => values.some((value) => value !== "")).map((values) => Object.fromEntries(headers.map((header, index) => [header, values[index] ?? ""])));
}

function readCsv(filePath) {
  return parseCsv(fs.readFileSync(filePath, "utf8"));
}

function listFilesRecursive(directory) {
  const output = [];
  if (!fs.existsSync(directory)) return output;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    if (entry.name === ".generated_by_prrt") continue;
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) output.push(...listFilesRecursive(target));
    else output.push(target);
  }
  return output;
}

function percentile(sorted, probability) {
  if (!sorted.length) return null;
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(probability * sorted.length) - 1));
  return sorted[index];
}

function addCheck(checks, id, passed, details, severity = "error") {
  checks.push({ id, passed: Boolean(passed), severity, details });
}

function containsCrLf(filePath) {
  const buffer = fs.readFileSync(filePath);
  for (let i = 0; i < buffer.length - 1; i += 1) if (buffer[i] === 13 && buffer[i + 1] === 10) return true;
  return false;
}

function schemaErrors(value, schema, location = "$") {
  const errors = [];
  const allowedTypes = Array.isArray(schema.type) ? schema.type : schema.type ? [schema.type] : [];
  const actualType = value === null ? "null" : Array.isArray(value) ? "array" : Number.isInteger(value) ? "integer" : typeof value;
  const typeMatches = !allowedTypes.length || allowedTypes.includes(actualType) || (actualType === "integer" && allowedTypes.includes("number"));
  if (!typeMatches) return [`${location}: expected ${allowedTypes.join("|")}, received ${actualType}`];
  if (schema.enum && !schema.enum.includes(value)) errors.push(`${location}: value is not in enum`);
  if (typeof value === "string") {
    if (schema.minLength !== undefined && value.length < schema.minLength) errors.push(`${location}: shorter than minLength ${schema.minLength}`);
    if (schema.pattern && !new RegExp(schema.pattern).test(value)) errors.push(`${location}: does not match required pattern`);
  }
  if (Array.isArray(value)) {
    if (schema.minItems !== undefined && value.length < schema.minItems) errors.push(`${location}: fewer than ${schema.minItems} items`);
    if (schema.items) value.forEach((item, index) => errors.push(...schemaErrors(item, schema.items, `${location}[${index}]`)));
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const required of schema.required || []) if (!Object.prototype.hasOwnProperty.call(value, required)) errors.push(`${location}: missing required property ${required}`);
    for (const [key, propertySchema] of Object.entries(schema.properties || {})) if (Object.prototype.hasOwnProperty.call(value, key)) errors.push(...schemaErrors(value[key], propertySchema, `${location}.${key}`));
  }
  return errors;
}

function writeCsv(filePath, headers, rows) {
  const escape = (value) => {
    if (value === null || value === undefined) return "";
    const text = typeof value === "object" ? JSON.stringify(value) : String(value);
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const lines = [headers.map(escape).join(","), ...rows.map((row) => headers.map((header) => escape(row[header])).join(","))];
  fs.writeFileSync(filePath, lines.join("\n") + "\n", "utf8");
}

const checks = [];
const errors = [];
for (const required of [rawRoot, dataRoot, methodRoot, reportRoot, reviewCandidateRoot]) addCheck(checks, `directory:${path.relative(root, required)}`, fs.existsSync(required), fs.existsSync(required) ? "present" : "missing");

const linksPath = path.join(dataRoot, "jira_pr_links.jsonl");
const episodesPath = path.join(dataRoot, "episodes.jsonl");
const splitsPath = path.join(dataRoot, "splits.csv");
const inventoryPath = path.join(dataRoot, "data_inventory.csv");
const pilotPath = path.join(dataRoot, "pilot_review.csv");
const manifestPath = path.join(dataRoot, "dataset_manifest.json");

const links = parseJsonl(linksPath);
const episodes = parseJsonl(episodesPath);
const splits = readCsv(splitsPath);
const inventory = readCsv(inventoryPath);
const pilot = readCsv(pilotPath);
const pendingDocuments = parseJsonl(path.join(reviewCandidateRoot, "documents.pending_review.jsonl"));

const uniqueLinkIds = new Set(links.map((row) => row.link_id));
const uniqueEpisodeIds = new Set(episodes.map((row) => row.episode_id));
addCheck(checks, "unique_link_ids", uniqueLinkIds.size === links.length, `${uniqueLinkIds.size} unique IDs across ${links.length} links`);
addCheck(checks, "unique_episode_ids", uniqueEpisodeIds.size === episodes.length, `${uniqueEpisodeIds.size} unique IDs across ${episodes.length} episodes`);
addCheck(checks, "pilot_size", pilot.length === datasetConfig.pilot_size, `${pilot.length} rows; expected ${datasetConfig.pilot_size}`);
addCheck(checks, "pilot_unique_episodes", new Set(pilot.map((row) => row.episode_id)).size === pilot.length, `${new Set(pilot.map((row) => row.episode_id)).size} unique episodes across ${pilot.length} pilot rows`);
addCheck(checks, "pending_documents_reconcile", pendingDocuments.length === episodes.length, `${pendingDocuments.length} pending documents and ${episodes.length} episodes`);
addCheck(checks, "split_rows_reconcile", splits.length === episodes.length && new Set(splits.map((row) => row.episode_id)).size === episodes.length, `${splits.length} split rows and ${episodes.length} episodes`);

let brokenLinkReferences = 0;
let episodesWithoutMergedPr = 0;
let acceptedLinkCount = 0;
let unexpectedLabelFields = 0;
let temporalAnomalies = 0;
let modelTextsWithConfiguredIssueIds = 0;
let modelTextsWithSignatureLines = 0;
const groupSplits = new Map();
const commitSplits = new Map();
const modelTextHashes = new Map();
const documentLengths = [];
const projectEpisodeCounts = {};
const projectLinkCounts = {};
const evidenceMethodCounts = {};
const reviewStatusCounts = {};

for (const link of links) {
  projectLinkCounts[link.project] = (projectLinkCounts[link.project] || 0) + 1;
  reviewStatusCounts[link.link_review_status] = (reviewStatusCounts[link.link_review_status] || 0) + 1;
  if (link.link_review_status === "accepted") acceptedLinkCount += 1;
  for (const evidence of link.evidence || []) evidenceMethodCounts[evidence.method] = (evidenceMethodCounts[evidence.method] || 0) + 1;
}

for (const episode of episodes) {
  projectEpisodeCounts[episode.project] = (projectEpisodeCounts[episode.project] || 0) + 1;
  for (const linkId of episode.link_ids || []) if (!uniqueLinkIds.has(linkId)) brokenLinkReferences += 1;
  if (!(episode.fixing_prs || []).length || (episode.fixing_prs || []).some((pr) => !(pr.merged_at || pr.state === "MERGED"))) episodesWithoutMergedPr += 1;
  if (Object.prototype.hasOwnProperty.call(episode, "taxonomy_labels") || Object.prototype.hasOwnProperty.call(episode, "existing_labels") || Object.prototype.hasOwnProperty.call(episode, "label")) unexpectedLabelFields += 1;
  const splitSet = groupSplits.get(episode.related_group_id) || new Set(); splitSet.add(episode.split); groupSplits.set(episode.related_group_id, splitSet);
  const text = episode.model_text || ""; documentLengths.push(text.length); const textHash = sha256(text.toLowerCase().replace(/\s+/g, " ").trim()); modelTextHashes.set(textHash, (modelTextHashes.get(textHash) || 0) + 1);
  if (configuredIssueKeyPattern.test(text)) modelTextsWithConfiguredIssueIds += 1;
  if (/^\s*(signed-off-by|co-authored-by|reviewed-by|reported-by|tested-by|acked-by|change-id|cc)\s*:/im.test(text)) modelTextsWithSignatureLines += 1;
  for (const pr of episode.fixing_prs || []) for (const sha of new Set([...(pr.commit_shas || []), pr.merge_commit_sha].filter(Boolean))) { const values = commitSplits.get(sha) || new Set(); values.add(episode.split); commitSplits.set(sha, values); }
  const created = episode.created_at ? new Date(episode.created_at).getTime() : null;
  if (created) for (const pr of episode.fixing_prs || []) { const merged = pr.merged_at ? new Date(pr.merged_at).getTime() : null; if (merged && merged < created) temporalAnomalies += 1; }
}

addCheck(checks, "episode_link_referential_integrity", brokenLinkReferences === 0, `${brokenLinkReferences} broken episode-to-link references`);
addCheck(checks, "merged_fixing_pr_rule", episodesWithoutMergedPr === 0, `${episodesWithoutMergedPr} episodes have a missing or unmerged fixing PR candidate`);
addCheck(checks, "no_existing_taxonomy_label_fields", unexpectedLabelFields === 0, `${unexpectedLabelFields} episode records contain prohibited existing-label fields`);
const crossingGroups = [...groupSplits.values()].filter((values) => values.size > 1).length;
addCheck(checks, "group_safe_splits", crossingGroups === 0, `${crossingGroups} related groups cross partitions`);
const crossingCommits = [...commitSplits.values()].filter((values) => values.size > 1).length;
addCheck(checks, "shared_fixing_commits_do_not_cross_splits", crossingCommits === 0, `${crossingCommits} fixing commit identities cross partitions`);
const eligibleLinks = links.filter((link) => ["strong_candidate", "candidate_needs_review"].includes(link.automated_screen_status));
const ineligibleLinks = links.filter((link) => ["excluded", "out_of_scope"].includes(link.automated_screen_status));
addCheck(checks, "review_gate_active", acceptedLinkCount === 0 && eligibleLinks.every((link) => link.link_review_status === "pending") && ineligibleLinks.every((link) => link.link_review_status === "not_applicable"), `${eligibleLinks.length} eligible links pending; ${ineligibleLinks.length} ineligible links not applicable; ${acceptedLinkCount} accepted`, "warning");
addCheck(checks, "model_text_issue_ids_masked", modelTextsWithConfiguredIssueIds === 0, `${modelTextsWithConfiguredIssueIds} model texts retain configured project issue IDs`);
addCheck(checks, "model_text_signature_lines_removed", modelTextsWithSignatureLines === 0, `${modelTextsWithSignatureLines} model texts retain signature metadata lines`);

const exactDuplicateTextGroups = [...modelTextHashes.values()].filter((count) => count > 1).length;
const sortedLengths = documentLengths.sort((a, b) => a - b);

let rawCountMismatches = 0;
for (const row of inventory.filter((item) => item.source_available === "true")) {
  for (const [kind, expectedField, folder] of [["jira", "raw_snapshot_issue_count", "jira"], ["prs", "raw_snapshot_pr_count", "prs"], ["szz", "raw_snapshot_szz_row_count", "szz"]]) {
    const actual = countJsonl(path.join(rawRoot, folder, `${row.project}.jsonl`));
    const expected = Number(row[expectedField]);
    if (actual !== expected) { rawCountMismatches += 1; errors.push(`${row.project} ${kind}: ${actual} raw rows versus ${expected} inventory rows`); }
  }
}
addCheck(checks, "raw_inventory_reconciliation", rawCountMismatches === 0, `${rawCountMismatches} raw snapshot count mismatches`);

const generatedDataFiles = [linksPath, episodesPath, splitsPath, inventoryPath, pilotPath, path.join(dataRoot, "exclusions.csv"), path.join(dataRoot, "observed_status_resolution_values.csv")];
const crlfFiles = generatedDataFiles.filter(containsCrLf).map((filePath) => path.relative(root, filePath));
addCheck(checks, "lf_line_endings", crlfFiles.length === 0, crlfFiles.length ? `CRLF found in ${crlfFiles.join(", ")}` : "Generated core files use LF line endings");

const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
const linkSchema = JSON.parse(fs.readFileSync(path.join(root, "config", "schemas", "link.schema.json"), "utf8"));
const episodeSchema = JSON.parse(fs.readFileSync(path.join(root, "config", "schemas", "episode.schema.json"), "utf8"));
const manifestSchema = JSON.parse(fs.readFileSync(path.join(root, "config", "schemas", "manifest.schema.json"), "utf8"));
const linkSchemaFailures = links.reduce((count, row) => count + (schemaErrors(row, linkSchema).length ? 1 : 0), 0);
const episodeSchemaFailures = episodes.reduce((count, row) => count + (schemaErrors(row, episodeSchema).length ? 1 : 0), 0);
const manifestSchemaFailures = schemaErrors(manifest, manifestSchema).length;
addCheck(checks, "json_schema_links", linkSchemaFailures === 0, `${linkSchemaFailures} link records fail link.schema.json`);
addCheck(checks, "json_schema_episodes", episodeSchemaFailures === 0, `${episodeSchemaFailures} episode records fail episode.schema.json`);
addCheck(checks, "json_schema_manifest", manifestSchemaFailures === 0, `${manifestSchemaFailures} manifest schema errors`);

let priorManifestHashMismatches = 0;
let priorManifestMissingFiles = 0;
for (const entry of manifest.files || []) {
  const filePath = path.join(root, ...entry.path.split("/"));
  if (!fs.existsSync(filePath)) { priorManifestMissingFiles += 1; continue; }
  if (hashFile(filePath) !== entry.sha256) priorManifestHashMismatches += 1;
}
addCheck(checks, "prior_manifest_hashes", priorManifestHashMismatches === 0 && priorManifestMissingFiles === 0, `${priorManifestHashMismatches} hash mismatches and ${priorManifestMissingFiles} missing files before validation refresh`);

function verifyChecksums(directory) {
  const checksumPath = path.join(directory, "SHA256SUMS");
  if (!fs.existsSync(checksumPath)) return { missing: 1, mismatches: 0 };
  let missing = 0; let mismatches = 0;
  for (const line of fs.readFileSync(checksumPath, "utf8").split("\n")) {
    if (!line.trim()) continue;
    const match = line.match(/^([0-9a-f]{64})\s\s(.+)$/);
    if (!match) { mismatches += 1; continue; }
    const filePath = path.join(directory, ...match[2].split("/"));
    if (!fs.existsSync(filePath)) missing += 1;
    else if (hashFile(filePath) !== match[1]) mismatches += 1;
  }
  return { missing, mismatches };
}
const rawChecksums = verifyChecksums(rawRoot);
const dataChecksums = verifyChecksums(dataRoot);
addCheck(checks, "prior_checksum_files", rawChecksums.missing + rawChecksums.mismatches + dataChecksums.missing + dataChecksums.mismatches === 0, `raw missing/mismatch ${rawChecksums.missing}/${rawChecksums.mismatches}; data missing/mismatch ${dataChecksums.missing}/${dataChecksums.mismatches}`);
addCheck(checks, "manifest_version", manifest.dataset_version === version, `${manifest.dataset_version} versus ${version}`);
addCheck(checks, "manifest_counts", manifest.measured_counts.candidate_links === links.length && manifest.measured_counts.provisional_episodes === episodes.length, `${manifest.measured_counts.candidate_links}/${links.length} links and ${manifest.measured_counts.provisional_episodes}/${episodes.length} episodes`);

const qualityRows = [];
for (const project of [...new Set([...Object.keys(projectLinkCounts), ...Object.keys(projectEpisodeCounts)])].sort()) {
  qualityRows.push({ project, candidate_links: projectLinkCounts[project] || 0, provisional_episodes: projectEpisodeCounts[project] || 0 });
}
writeCsv(path.join(reportRoot, "data_quality_summary.csv"), ["project", "candidate_links", "provisional_episodes"], qualityRows);

const status = checks.some((check) => check.severity === "error" && !check.passed) ? "failed" : "passed_with_review_gate";
const validation = {
  dataset_version: version,
  validated_at: new Date().toISOString(),
  status,
  counts: {
    links: links.length,
    episodes: episodes.length,
    related_groups: groupSplits.size,
    pilot_rows: pilot.length,
    accepted_links: acceptedLinkCount,
    exact_duplicate_model_text_groups: exactDuplicateTextGroups,
    temporal_anomalies_flagged: temporalAnomalies,
    configured_issue_id_leaks: modelTextsWithConfiguredIssueIds,
    signature_line_leaks: modelTextsWithSignatureLines,
    fixing_commit_split_crossings: crossingCommits
  },
  document_length_characters: {
    minimum: sortedLengths[0] ?? null,
    p50: percentile(sortedLengths, 0.5),
    p90: percentile(sortedLengths, 0.9),
    p95: percentile(sortedLengths, 0.95),
    p99: percentile(sortedLengths, 0.99),
    maximum: sortedLengths.at(-1) ?? null
  },
  evidence_method_counts: evidenceMethodCounts,
  review_status_counts: reviewStatusCounts,
  project_link_counts: projectLinkCounts,
  project_episode_counts: projectEpisodeCounts,
  checks,
  errors,
  limitations: [
    "All candidate links remain pending human review.",
    "Provisional splits are deterministic and group-safe but are not frozen evaluation partitions.",
    "Near-duplicate semantic detection is not performed; exact normalized text duplicates are grouped.",
    "Timeline anomalies are flagged for review and are not silently corrected."
  ]
};
fs.writeFileSync(path.join(reportRoot, "validation_report.json"), JSON.stringify(validation, null, 2) + "\n", "utf8");

// Refresh manifest hashes after validation outputs are written. The manifest does not hash itself.
const artifactFiles = [rawRoot, dataRoot, methodRoot, reportRoot, reviewCandidateRoot]
  .flatMap(listFilesRecursive)
  .filter((filePath) => !filePath.endsWith("dataset_manifest.json") && !filePath.endsWith("SHA256SUMS"))
  .sort();
manifest.validated_at = validation.validated_at;
manifest.validation_status = status;
manifest.files = artifactFiles.map((filePath) => ({
  path: path.relative(root, filePath).replace(/\\/g, "/"),
  bytes: fs.statSync(filePath).size,
  sha256: hashFile(filePath)
}));
fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n", "utf8");

function writeChecksums(directory) {
  const files = listFilesRecursive(directory).filter((filePath) => !filePath.endsWith("SHA256SUMS")).sort();
  fs.writeFileSync(path.join(directory, "SHA256SUMS"), files.map((filePath) => `${hashFile(filePath)}  ${path.relative(directory, filePath).replace(/\\/g, "/")}`).join("\n") + "\n", "utf8");
}
writeChecksums(rawRoot);
writeChecksums(dataRoot);

console.log(JSON.stringify({ status, checks_passed: checks.filter((check) => check.passed).length, checks_total: checks.length, links: links.length, episodes: episodes.length, pilot_rows: pilot.length, report: path.join(reportRoot, "validation_report.json") }, null, 2));
if (status === "failed") process.exitCode = 1;

