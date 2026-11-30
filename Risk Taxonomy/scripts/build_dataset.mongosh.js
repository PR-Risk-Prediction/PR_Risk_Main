/*
 * Read-only PR risk-taxonomy dataset extraction.
 * Run from the project root with mongosh against localhost.
 * MongoDB is never mutated; all generated files stay under Risk Taxonomy/.
 */

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const root = path.resolve(process.cwd(), "Risk Taxonomy");
const projectsConfig = JSON.parse(fs.readFileSync(path.join(root, "config", "projects.json"), "utf8"));
const datasetConfig = JSON.parse(fs.readFileSync(path.join(root, "config", "dataset.json"), "utf8"));
const statusResolutionConfig = JSON.parse(fs.readFileSync(path.join(root, "config", "status_resolution_mappings.json"), "utf8"));
const configuredIssueKeyPattern = new RegExp(`\\b(?:${projectsConfig.projects.map((project) => project.project_key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})-\\d+\\b`, "gi");
const version = datasetConfig.dataset_version;
const snapshotDate = datasetConfig.snapshot_date;
const rawRoot = path.join(root, "raw", snapshotDate);
const dataRoot = path.join(root, "data", version);
const methodRoot = path.join(root, "method_inputs", version);
const reportRoot = path.join(root, "reports", version);
const reviewCandidateRoot = path.join(root, "review", "candidates", version);

function assertInsideRoot(target) {
  const resolved = path.resolve(target);
  if (resolved !== root && !resolved.startsWith(root + path.sep)) throw new Error(`Refusing to write outside Risk Taxonomy: ${resolved}`);
}

function prepareGeneratedDir(target) {
  assertInsideRoot(target);
  const marker = path.join(target, ".generated_by_prrt");
  if (fs.existsSync(target)) {
    if (!fs.existsSync(marker)) throw new Error(`Existing directory is not marked as generated and will not be replaced: ${target}`);
    fs.rmSync(target, { recursive: true, force: true });
  }
  fs.mkdirSync(target, { recursive: true });
  fs.writeFileSync(marker, `${version}\n`, "utf8");
}

prepareGeneratedDir(rawRoot);
prepareGeneratedDir(dataRoot);
prepareGeneratedDir(methodRoot);
prepareGeneratedDir(reportRoot);
prepareGeneratedDir(reviewCandidateRoot);
for (const sub of ["jira", "prs", "szz"]) fs.mkdirSync(path.join(rawRoot, sub), { recursive: true });
for (const method of ["bertopic", "topicgpt", "lloom", "llm_itl"]) fs.mkdirSync(path.join(methodRoot, method), { recursive: true });

class LineWriter {
  constructor(filePath, threshold = 1024 * 1024) {
    assertInsideRoot(filePath);
    this.filePath = filePath;
    this.threshold = threshold;
    this.buffer = "";
    fs.mkdirSync(path.dirname(filePath), { recursive: true });
    fs.writeFileSync(filePath, "", "utf8");
  }
  write(value) {
    this.buffer += JSON.stringify(value) + "\n";
    if (this.buffer.length >= this.threshold) this.flush();
  }
  flush() {
    if (!this.buffer) return;
    fs.appendFileSync(this.filePath, this.buffer, "utf8");
    this.buffer = "";
  }
  close() { this.flush(); }
}

function sha256(value) { return crypto.createHash("sha256").update(String(value), "utf8").digest("hex"); }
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
  } finally { fs.closeSync(fd); }
  return hash.digest("hex");
}

function canonicalize(value) {
  if (value === null || value === undefined) return null;
  if (value instanceof Date) return value.toISOString();
  if (Array.isArray(value)) return value.map(canonicalize);
  if (typeof value === "object") {
    const result = {};
    for (const key of Object.keys(value).sort()) result[key] = canonicalize(value[key]);
    return result;
  }
  return value;
}
function stableJson(value) { return JSON.stringify(canonicalize(value)); }

function normalizeText(value) {
  if (value === null || value === undefined) return "";
  let text = "";
  if (typeof value === "string") text = value;
  else if (Array.isArray(value)) text = value.map(normalizeText).filter(Boolean).join("\n");
  else if (typeof value === "object") {
    if (typeof value.text === "string") text = value.text;
    else if (value.content) text = normalizeText(value.content);
    else text = Object.values(value).map(normalizeText).filter(Boolean).join("\n");
  } else text = String(value);
  return text.normalize("NFC").replace(/\r\n?/g, "\n").replace(/[\t\f\v]+/g, " ").replace(/[ ]{2,}/g, " ").replace(/\n{3,}/g, "\n\n").trim();
}
function toIso(value) {
  if (value === null || value === undefined || value === "") return null;
  if (value instanceof Date) return value.toISOString();
  const text = normalizeText(value);
  const jiraMatch = text.match(/^(\d{1,2})\/([A-Za-z]{3})\/(\d{4})\s+(\d{1,2}):(\d{2})(?:\s*(AM|PM))?$/i);
  if (jiraMatch) {
    const months = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };
    const day = Number(jiraMatch[1]); const month = months[jiraMatch[2].toLowerCase()]; const year = Number(jiraMatch[3]); let hour = Number(jiraMatch[4]); const minute = Number(jiraMatch[5]); const marker = (jiraMatch[6] || "").toUpperCase();
    if (marker && hour <= 12) { if (marker === "AM" && hour === 12) hour = 0; if (marker === "PM" && hour < 12) hour += 12; }
    if (month && day >= 1 && day <= 31 && hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59) return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00`;
  }
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}
function lower(value) { return normalizeText(value).toLowerCase(); }
function addCount(counts, value) { const key = normalizeText(value) || "(missing)"; counts[key] = (counts[key] || 0) + 1; }
function orderedObject(object) { return Object.fromEntries(Object.entries(object).sort((a, b) => a[0].localeCompare(b[0]))); }
function updateDateRange(stats, value, prefix) {
  const iso = toIso(value); if (!iso) return;
  const firstKey = `${prefix}_earliest`; const lastKey = `${prefix}_latest`;
  if (!stats[firstKey] || iso < stats[firstKey]) stats[firstKey] = iso;
  if (!stats[lastKey] || iso > stats[lastKey]) stats[lastKey] = iso;
}
function csvEscape(value) {
  if (value === null || value === undefined) return "";
  const stringValue = typeof value === "object" ? JSON.stringify(value) : String(value);
  return /[",\r\n]/.test(stringValue) ? `"${stringValue.replace(/"/g, '""')}"` : stringValue;
}
function writeCsv(filePath, headers, rows) {
  assertInsideRoot(filePath);
  const lines = [headers.map(csvEscape).join(",")];
  for (const row of rows) lines.push(headers.map((header) => csvEscape(row[header])).join(","));
  fs.writeFileSync(filePath, lines.join("\n") + "\n", "utf8");
}
function percent(count, denominator) { return denominator ? Number(((count / denominator) * 100).toFixed(2)) : null; }
function jiraUrl(project, issueKey) { return `${project.jira_tenant.replace(/\/$/, "")}/browse/${issueKey}`; }
function tenantId(url) {
  if (url.includes("issues.apache.org")) return "apache";
  if (url.includes("hibernate.atlassian.net")) return "hibernate";
  if (url.includes("issues.redhat.com")) return "redhat";
  return url.replace(/^https?:\/\//, "").replace(/[^a-z0-9]+/gi, "_").replace(/^_|_$/g, "").toLowerCase();
}
function episodeId(project, issueKey) { return `ep_${tenantId(project.jira_tenant)}_${issueKey.toUpperCase()}`; }
function linkId(project, issueKey, prNumber) { return `lnk_${sha256(`${project.jira_tenant}|${issueKey.toUpperCase()}|${project.repository}|${prNumber}|jira_pr`).slice(0, 24)}`; }
function excerpt(text, needle, radius = 140) {
  const normalized = normalizeText(text).replace(/\n/g, " "); if (!normalized) return "";
  const index = normalized.toLowerCase().indexOf(String(needle).toLowerCase());
  if (index < 0) return normalized.slice(0, radius * 2);
  const start = Math.max(0, index - radius); const end = Math.min(normalized.length, index + String(needle).length + radius);
  return `${start > 0 ? "…" : ""}${normalized.slice(start, end)}${end < normalized.length ? "…" : ""}`;
}
function hasFixVerbNear(text, issueKey) {
  const normalized = normalizeText(text); if (!normalized) return false;
  const keyLower = issueKey.toLowerCase(); const sourceLower = normalized.toLowerCase(); let start = 0;
  while (true) {
    const index = sourceLower.indexOf(keyLower, start); if (index < 0) return false;
    const window = sourceLower.slice(Math.max(0, index - 90), Math.min(sourceLower.length, index + keyLower.length + 90));
    if (/\b(fix|fixes|fixed|fixing|close|closes|closed|resolve|resolves|resolved|address|addresses|addressed|correct|corrects|corrected|repair|repairs|repaired)\b/.test(window)) return true;
    start = index + keyLower.length;
  }
}
function extractIssueKeys(text, projectKey) {
  const normalized = normalizeText(text); if (!normalized) return [];
  const escaped = projectKey.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const pattern = new RegExp(`\\b${escaped}-\\d+\\b`, "gi");
  return [...new Set((normalized.match(pattern) || []).map((value) => value.toUpperCase()))];
}
function isDefectIssueType(issueType) {
  const value = lower(issueType); if (!value) return false;
  return datasetConfig.defect_issue_types.some((type) => new RegExp(`(^|\\W)${type.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(\\W|$)`, "i").test(value));
}

const excludedResolutions = new Set(statusResolutionConfig.resolution.excluded_values.map((value) => value.toLowerCase()));
function projectMapping(projectKey) { return statusResolutionConfig.status.project_mappings[projectKey] || null; }
function mappingContains(values, value) { return (values || []).some((candidate) => lower(candidate) === lower(value)); }
function getResolution(doc) {
  const candidates = [doc.resolution, doc.raw_data && doc.raw_data.Resolution, doc.raw_data && doc.raw_data.resolution, doc.raw_data && doc.raw_data.fields && doc.raw_data.fields.resolution && (doc.raw_data.fields.resolution.name || doc.raw_data.fields.resolution.value)];
  for (const candidate of candidates) { const value = normalizeText(candidate && candidate.name ? candidate.name : candidate); if (value) return value; }
  return null;
}
function cleanForModel(text, issueKey, log) {
  let value = normalizeText(text); if (!value) return "";
  const originalLines = value.split("\n");
  const filteredLines = originalLines.filter((line) => !/^\s*(signed-off-by|co-authored-by|reviewed-by|reported-by|tested-by|acked-by|change-id|cc)\s*:/i.test(line));
  if (filteredLines.length !== originalLines.length) log.signature_lines_removed = (log.signature_lines_removed || 0) + (originalLines.length - filteredLines.length);
  value = filteredLines.join("\n");
  const beforeUrls = value; value = value.replace(/https?:\/\/\S+/gi, " "); if (value !== beforeUrls) log.urls_removed = (log.urls_removed || 0) + 1;
  const issueMatches = value.match(configuredIssueKeyPattern) || [];
  value = value.replace(configuredIssueKeyPattern, "[ISSUE]");
  if (issueMatches.length) log.issue_identifiers_masked = (log.issue_identifiers_masked || 0) + issueMatches.length;
  const beforeEmail = value; value = value.replace(/\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi, "[EMAIL]"); if (value !== beforeEmail) log.email_addresses_masked = (log.email_addresses_masked || 0) + 1;
  return normalizeText(value);
}
function buildModelText(issue, prs, issueKey) {
  const log = {}; const issueTitle = cleanForModel(issue.title, issueKey, log); const issueDescription = cleanForModel(issue.description, issueKey, log);
  const parts = [issueTitle, issueDescription].filter(Boolean); const normalizedIssueDescription = lower(issueDescription);
  for (const pr of prs) {
    parts.push(cleanForModel(pr.title, issueKey, log));
    let body = cleanForModel(pr.body, issueKey, log);
    if (normalizedIssueDescription.length >= 80 && lower(body).includes(normalizedIssueDescription)) {
      const index = lower(body).indexOf(normalizedIssueDescription);
      body = normalizeText(body.slice(0, index) + "\n" + body.slice(index + issueDescription.length));
      log.exact_issue_description_copies_removed = (log.exact_issue_description_copies_removed || 0) + 1;
    }
    if (body) parts.push(body);
  }
  return { model_text: parts.filter(Boolean).join("\n\n"), cleaning_log: orderedObject(log) };
}
function normalizedDuplicateKey(episode) { const text = lower(episode.jira_description).replace(/\s+/g, " ").trim(); return text.length >= 100 ? sha256(text) : null; }

class UnionFind {
  constructor(values) { this.parent = new Map(values.map((value) => [value, value])); this.rank = new Map(values.map((value) => [value, 0])); }
  find(value) { const parent = this.parent.get(value); if (parent !== value) this.parent.set(value, this.find(parent)); return this.parent.get(value); }
  union(a, b) {
    let rootA = this.find(a); let rootB = this.find(b); if (rootA === rootB) return;
    const rankA = this.rank.get(rootA); const rankB = this.rank.get(rootB); if (rankA < rankB) [rootA, rootB] = [rootB, rootA];
    this.parent.set(rootB, rootA); if (rankA === rankB) this.rank.set(rootA, rankA + 1);
  }
}
function provisionalSplit(groupId) {
  const value = parseInt(sha256(`${datasetConfig.sampling_seed}|${groupId}`).slice(0, 12), 16) / 0xffffffffffff;
  if (value < datasetConfig.split_ratios.discovery) return "discovery";
  if (value < datasetConfig.split_ratios.discovery + datasetConfig.split_ratios.development) return "development";
  return "held_out_evaluation";
}
function addEvidence(link, evidence) {
  const signature = `${evidence.method}|${evidence.source_field || ""}|${evidence.sha || ""}|${evidence.excerpt || ""}`;
  if (!link._evidence_signatures.has(signature)) { link._evidence_signatures.add(signature); link.evidence.push(evidence); }
}

const availableDatabases = new Set(db.adminCommand({ listDatabases: 1, nameOnly: true }).databases.map((item) => item.name));
const generatedAt = new Date().toISOString();
const inventoryRows = []; const observedRows = []; const allLinks = []; const allEpisodes = []; const allExclusions = []; const sourceMetadata = [];

for (const project of projectsConfig.projects) {
  const sourceAvailable = availableDatabases.has(project.actual_database);
  if (!sourceAvailable) {
    inventoryRows.push({ project: project.project, project_key: project.project_key, repository: project.repository, jira_tenant: project.jira_tenant, configured_database: project.configured_database, actual_database: project.actual_database, source_available: false, issues_collection: project.issues_collection, issue_count: null, unique_issue_count: null, issue_date_earliest: null, issue_date_latest: null, missing_issue_title_count: null, missing_issue_title_pct: null, missing_issue_description_count: null, missing_issue_description_pct: null, prs_collection: project.prs_collection, pr_count: null, merged_pr_count: null, merged_pr_pct: null, pr_date_earliest: null, pr_date_latest: null, missing_pr_title_count: null, missing_pr_title_pct: null, missing_pr_body_count: null, missing_pr_body_pct: null, szz_collection: project.szz_collection, szz_row_count: null, szz_unique_issue_count: null, szz_unique_fixing_commit_count: null, szz_unique_inducing_commit_count: null, candidate_link_count: 0, eligible_candidate_link_count: 0, candidate_episode_count: 0, notes: "Configured project database is not present in the local MongoDB snapshot. Counts remain unknown." });
    sourceMetadata.push({ ...project, source_available: false });
    continue;
  }

  print(`Extracting ${project.project} from ${project.actual_database}`);
  const sourceDb = db.getSiblingDB(project.actual_database); const collectionNames = new Set(sourceDb.getCollectionNames());
  const requiredCollectionsPresent = [project.issues_collection, project.prs_collection, project.szz_collection].every((name) => collectionNames.has(name));
  if (!requiredCollectionsPresent) {
    inventoryRows.push({ project: project.project, project_key: project.project_key, repository: project.repository, jira_tenant: project.jira_tenant, configured_database: project.configured_database, actual_database: project.actual_database, source_available: false, issues_collection: project.issues_collection, issue_count: null, unique_issue_count: null, issue_date_earliest: null, issue_date_latest: null, missing_issue_title_count: null, missing_issue_title_pct: null, missing_issue_description_count: null, missing_issue_description_pct: null, prs_collection: project.prs_collection, pr_count: null, merged_pr_count: null, merged_pr_pct: null, pr_date_earliest: null, pr_date_latest: null, missing_pr_title_count: null, missing_pr_title_pct: null, missing_pr_body_count: null, missing_pr_body_pct: null, szz_collection: project.szz_collection, szz_row_count: null, szz_unique_issue_count: null, szz_unique_fixing_commit_count: null, szz_unique_inducing_commit_count: null, candidate_link_count: 0, eligible_candidate_link_count: 0, candidate_episode_count: 0, notes: "Database exists but one or more required source collections are absent." });
    sourceMetadata.push({ ...project, source_available: false, missing_collections: [project.issues_collection, project.prs_collection, project.szz_collection].filter((name) => !collectionNames.has(name)) });
    continue;
  }

  const stats = { issue_count: 0, issue_keys: new Set(), issue_types: {}, issue_statuses: {}, issue_resolutions: {}, issue_sources: {}, missing_issue_title: 0, missing_issue_description: 0, unparseable_issue_dates: 0, pr_count: 0, pr_numbers: new Set(), pr_states: {}, merged_pr_count: 0, missing_pr_title: 0, missing_pr_body: 0, unparseable_pr_dates: 0, prs_with_100_commits: 0, szz_count: 0, szz_issue_keys: new Set(), szz_fixing_commits: new Set(), szz_inducing_commits: new Set() };
  const issueMap = new Map();
  const issueProjection = { _id: 0, issue_key: 1, title: 1, description: 1, issue_type: 1, status: 1, resolution: 1, created: 1, resolved: 1, updated: 1, source: 1, collected_at: 1, components: 1, labels: 1, priority: 1, "raw_data.Resolution": 1, "raw_data.fields.resolution": 1 };
  const issueCursor = sourceDb.getCollection(project.issues_collection).find({}, issueProjection).sort({ _id: 1 });
  while (issueCursor.hasNext()) {
    const doc = issueCursor.next();
    const key = normalizeText(doc.issue_key).toUpperCase(); if (!key) continue;
    const sourceValues = canonicalize({ issue_key: doc.issue_key, title: doc.title, description: doc.description, issue_type: doc.issue_type, status: doc.status, resolution: getResolution(doc), created: doc.created, resolved: doc.resolved, updated: doc.updated, source: doc.source, collected_at: doc.collected_at, components: doc.components, labels: doc.labels, priority: doc.priority });
    const record = { source_database: project.actual_database, source_collection: project.issues_collection, jira_tenant: project.jira_tenant, issue_key: key, title: normalizeText(doc.title) || null, description: normalizeText(doc.description) || null, issue_type: normalizeText(doc.issue_type) || null, status: normalizeText(doc.status) || null, resolution: getResolution(doc), created_at: toIso(doc.created), resolved_at: toIso(doc.resolved), updated_at: toIso(doc.updated), source_format: normalizeText(doc.source) || null, collected_at: toIso(doc.collected_at), components: Array.isArray(doc.components) ? doc.components.map(normalizeText).filter(Boolean) : [], labels: Array.isArray(doc.labels) ? doc.labels.map(normalizeText).filter(Boolean) : [], priority: normalizeText(doc.priority) || null, source_values: sourceValues };
    record.curated_snapshot_hash = sha256(stableJson(record)); issueMap.set(key, record);
    stats.issue_count += 1; stats.issue_keys.add(key); addCount(stats.issue_types, record.issue_type); addCount(stats.issue_statuses, record.status); addCount(stats.issue_resolutions, record.resolution); addCount(stats.issue_sources, record.source_format);
    if (!record.title) stats.missing_issue_title += 1; if (!record.description) stats.missing_issue_description += 1;
    for (const [original, normalized] of [[doc.created, record.created_at], [doc.resolved, record.resolved_at], [doc.updated, record.updated_at]]) if (original !== null && original !== undefined && normalizeText(original) && !normalized) stats.unparseable_issue_dates += 1;
    updateDateRange(stats, record.created_at, "issue_date");
  }
  const fixingCommitMap = new Map(); const issueSzzMap = new Map(); const szzRecordsByIssue = new Map(); const szzSeen = new Set();
  const szzProjection = { _id: 0, issue_key: 1, bug_fixing_commit: 1, bug_fixing_commit_message: 1, bug_fixing_date: 1, bug_introducing_commit: 1, bug_introducing_commit_message: 1, bug_introducing_date: 1, found_via: 1, files: 1 };
  const szzCursor = sourceDb.getCollection(project.szz_collection).find({}, szzProjection).sort({ _id: 1 });
  while (szzCursor.hasNext()) {
    const doc = szzCursor.next();
    const issueKey = normalizeText(doc.issue_key).toUpperCase(); const fixingSha = lower(doc.bug_fixing_commit); const inducingSha = lower(doc.bug_introducing_commit); const signature = `${issueKey}|${fixingSha}|${inducingSha}`;
    const record = { source_database: project.actual_database, source_collection: project.szz_collection, issue_key: issueKey || null, bug_fixing_commit: fixingSha || null, bug_fixing_commit_message: normalizeText(doc.bug_fixing_commit_message) || null, bug_fixing_date: toIso(doc.bug_fixing_date), bug_introducing_commit: inducingSha || null, bug_introducing_commit_message: normalizeText(doc.bug_introducing_commit_message) || null, bug_introducing_date: toIso(doc.bug_introducing_date), found_via: normalizeText(doc.found_via) || null, files: Array.isArray(doc.files) ? doc.files.map(normalizeText).filter(Boolean) : [], source_values: canonicalize({ issue_key: doc.issue_key, bug_fixing_commit: doc.bug_fixing_commit, bug_fixing_commit_message: doc.bug_fixing_commit_message, bug_fixing_date: doc.bug_fixing_date, bug_introducing_commit: doc.bug_introducing_commit, bug_introducing_commit_message: doc.bug_introducing_commit_message, bug_introducing_date: doc.bug_introducing_date, found_via: doc.found_via, files: doc.files }) };
    record.curated_snapshot_hash = sha256(stableJson(record)); stats.szz_count += 1;
    if (issueKey) stats.szz_issue_keys.add(issueKey); if (fixingSha) stats.szz_fixing_commits.add(fixingSha); if (inducingSha) stats.szz_inducing_commits.add(inducingSha);
    if (issueKey) { if (!szzRecordsByIssue.has(issueKey)) szzRecordsByIssue.set(issueKey, []); szzRecordsByIssue.get(issueKey).push(record); }
    if (!szzSeen.has(signature)) {
      szzSeen.add(signature);
      if (issueKey) { if (!issueSzzMap.has(issueKey)) issueSzzMap.set(issueKey, []); issueSzzMap.get(issueKey).push(record); }
      if (issueKey && fixingSha) { if (!fixingCommitMap.has(fixingSha)) fixingCommitMap.set(fixingSha, []); fixingCommitMap.get(fixingSha).push(record); }
    }
  }
  const linkMap = new Map(); const commitToPr = new Map(); const prMap = new Map(); const prCandidateIssueCount = new Map();
  const upsertLink = (issueKey, pr, evidence) => {
    const normalizedKey = issueKey.toUpperCase(); const key = `${normalizedKey}|${pr.pr_number}`;
    if (!linkMap.has(key)) linkMap.set(key, { link_id: linkId(project, normalizedKey, pr.pr_number), dataset_version: version, schema_version: datasetConfig.schema_version, project: project.project, project_key: project.project_key, jira_tenant: project.jira_tenant, jira_key: normalizedKey, jira_url: jiraUrl(project, normalizedKey), repository: project.repository, pr_number: pr.pr_number, pr_id: `${project.repository}#${pr.pr_number}`, pr_url: pr.url, pr_state: pr.state, pr_merged_at: pr.merged_at, pr_merge_commit_sha: pr.merge_commit_sha, relationship: "references", evidence: [], detection_rule_version: datasetConfig.link_rule_version, link_review_status: "pending", link_review_reason: null, automated_screen_status: null, automated_screen_reasons: [], _evidence_signatures: new Set(), _pr: pr });
    const link = linkMap.get(key); addEvidence(link, evidence); if (evidence.method === "explicit_fix_reference" || evidence.method === "fixing_commit_match") link.relationship = "fixes";
  };
  const prProjection = { _id: 0, pr_number: 1, url: 1, title: 1, body: 1, state: 1, createdAt: 1, closedAt: 1, mergedAt: 1, updatedAt: 1, merge_commit_sha: 1, commits: 1, collected_at: 1 };
  const prCursor = sourceDb.getCollection(project.prs_collection).find({}, prProjection).sort({ _id: 1 });
  while (prCursor.hasNext()) {
    const doc = prCursor.next();
    const prNumber = Number(doc.pr_number); if (!Number.isFinite(prNumber)) continue;
    const commits = Array.isArray(doc.commits) ? doc.commits.map((commit) => ({ sha: lower(commit && (commit.sha || commit.oid || commit.commit_sha || commit)), date: toIso(commit && (commit.date || commit.committedDate || commit.authoredDate)) })).filter((commit) => commit.sha) : [];
    const record = { source_database: project.actual_database, source_collection: project.prs_collection, repository: project.repository, pr_number: prNumber, url: normalizeText(doc.url) || `https://github.com/${project.repository}/pull/${prNumber}`, title: normalizeText(doc.title) || null, body: normalizeText(doc.body) || null, state: normalizeText(doc.state).toUpperCase() || null, created_at: toIso(doc.createdAt), closed_at: toIso(doc.closedAt), merged_at: toIso(doc.mergedAt), updated_at: toIso(doc.updatedAt), merge_commit_sha: lower(doc.merge_commit_sha) || null, commits, commit_count: commits.length, commit_collection_may_be_truncated: commits.length === 100, collected_at: toIso(doc.collected_at), source_values: canonicalize({ pr_number: doc.pr_number, url: doc.url, title: doc.title, body: doc.body, state: doc.state, createdAt: doc.createdAt, closedAt: doc.closedAt, mergedAt: doc.mergedAt, updatedAt: doc.updatedAt, merge_commit_sha: doc.merge_commit_sha, commits: Array.isArray(doc.commits) ? doc.commits.map((commit) => ({ sha: commit && (commit.sha || commit.oid || commit.commit_sha || commit), date: commit && (commit.date || commit.committedDate || commit.authoredDate) })) : [], collected_at: doc.collected_at }) };
    record.is_merged = Boolean(record.merged_at) || record.state === "MERGED"; record.curated_snapshot_hash = sha256(stableJson(record)); prMap.set(prNumber, record);
    stats.pr_count += 1; stats.pr_numbers.add(prNumber); addCount(stats.pr_states, record.state); if (record.is_merged) stats.merged_pr_count += 1; if (!record.title) stats.missing_pr_title += 1; if (!record.body) stats.missing_pr_body += 1; if (record.commit_collection_may_be_truncated) stats.prs_with_100_commits += 1;
    for (const [original, normalized] of [[doc.createdAt, record.created_at], [doc.closedAt, record.closed_at], [doc.mergedAt, record.merged_at], [doc.updatedAt, record.updated_at]]) if (original !== null && original !== undefined && normalizeText(original) && !normalized) stats.unparseable_pr_dates += 1;
    updateDateRange(stats, record.created_at, "pr_date");
    const allShas = [...new Set([...commits.map((commit) => commit.sha), record.merge_commit_sha].filter(Boolean))];
    for (const sha of allShas) { if (!commitToPr.has(sha)) commitToPr.set(sha, []); commitToPr.get(sha).push({ pr_id: `${project.repository}#${prNumber}`, repository: project.repository, pr_number: prNumber, pr_url: record.url, merged_at: record.merged_at }); }
    const titleKeys = extractIssueKeys(record.title, project.project_key); const bodyKeys = extractIssueKeys(record.body, project.project_key); const referencedKeys = [...new Set([...titleKeys, ...bodyKeys])]; prCandidateIssueCount.set(prNumber, referencedKeys.length);
    for (const issueKey of titleKeys) upsertLink(issueKey, record, { method: hasFixVerbNear(record.title, issueKey) ? "explicit_fix_reference" : "title_key_reference", source_field: "pr_title", excerpt: excerpt(record.title, issueKey) });
    for (const issueKey of bodyKeys) upsertLink(issueKey, record, { method: hasFixVerbNear(record.body, issueKey) ? "explicit_fix_reference" : "body_key_reference", source_field: "pr_body", excerpt: excerpt(record.body, issueKey) });
    for (const sha of allShas) for (const match of fixingCommitMap.get(sha) || []) upsertLink(match.issue_key, record, { method: "fixing_commit_match", source_field: sha === record.merge_commit_sha ? "pr_merge_commit_sha" : "pr_commits.sha", sha, excerpt: excerpt(match.bug_fixing_commit_message, match.issue_key) });
  }
  const projectLinks = []; const exclusions = [];
  const mapping = projectMapping(project.project_key);
  for (const link of [...linkMap.values()].sort((a, b) => a.jira_key.localeCompare(b.jira_key) || a.pr_number - b.pr_number)) {
    const issue = issueMap.get(link.jira_key); const pr = link._pr; const methods = new Set(link.evidence.map((item) => item.method)); const reasons = []; let status = "candidate_needs_review";
    if (!issue) { status = "excluded"; reasons.push("ISSUE_NOT_IN_SNAPSHOT"); }
    else if (!pr.is_merged) { status = "excluded"; reasons.push("PR_NOT_MERGED"); }
    else if (!isDefectIssueType(issue.issue_type)) { status = "out_of_scope"; reasons.push("NON_DEFECT_ISSUE_TYPE"); }
    else if (excludedResolutions.has(lower(issue.resolution))) { status = "excluded"; reasons.push("EXCLUDED_JIRA_RESOLUTION"); }
    else if (!mapping) { status = "excluded"; reasons.push("PROJECT_STATUS_RESOLUTION_MAPPING_MISSING"); }
    else if (!mappingContains(mapping.accepted_statuses, issue.status)) { status = "excluded"; reasons.push("JIRA_STATUS_NOT_CLOSED_OR_RESOLVED"); }
    else if (!mappingContains(mapping.accepted_resolutions, issue.resolution)) { status = "excluded"; reasons.push("JIRA_RESOLUTION_NOT_CONFIRMED_FIXED"); }
    else if (mapping.require_resolved_at && !issue.resolved_at) { status = "excluded"; reasons.push("JIRA_RESOLVED_DATE_MISSING_OR_UNPARSEABLE"); }
    else {
      const meaningfulCharacters = [issue.title, issue.description, pr.title, pr.body].map(normalizeText).join(" ").length;
      if (meaningfulCharacters < datasetConfig.minimum_meaningful_text_characters) { status = "excluded"; reasons.push("INSUFFICIENT_TEXT"); }
      else if (methods.has("explicit_fix_reference") || methods.has("fixing_commit_match")) { status = "strong_candidate"; reasons.push(methods.has("explicit_fix_reference") ? "EXPLICIT_FIX_LANGUAGE" : "FIXING_COMMIT_MATCH"); }
      else { status = "candidate_needs_review"; reasons.push("REFERENCE_REQUIRES_CONTEXT_REVIEW"); }
    }
    link.automated_screen_status = status; link.automated_screen_reasons = reasons; link.pr_candidate_issue_count = prCandidateIssueCount.get(link.pr_number) || 0; link.issue_type = issue ? issue.issue_type : null; link.issue_status = issue ? issue.status : null; link.issue_resolution = issue ? issue.resolution : null;
    if (status === "excluded" || status === "out_of_scope") { link.link_review_status = "not_applicable"; link.link_review_reason = reasons.join("; "); }
    delete link._evidence_signatures; delete link._pr; projectLinks.push(link); allLinks.push(link);
    if (status === "excluded" || status === "out_of_scope") {
      const exclusion = { exclusion_id: `exc_${sha256(`${link.link_id}|${reasons[0]}`).slice(0, 24)}`, entity_type: "jira_pr_link", identity: link.link_id, project: project.project, stage: "automated_screen", reason_code: reasons[0], reason_detail: reasons.join("; "), rule_version: datasetConfig.link_rule_version, dataset_version: version, snapshot_date: snapshotDate, can_revisit: true };
      exclusions.push(exclusion); allExclusions.push(exclusion);
    }
  }

  const eligibleLinks = projectLinks.filter((link) => link.automated_screen_status === "strong_candidate" || link.automated_screen_status === "candidate_needs_review");
  const linksByIssue = new Map(); for (const link of eligibleLinks) { if (!linksByIssue.has(link.jira_key)) linksByIssue.set(link.jira_key, []); linksByIssue.get(link.jira_key).push(link); }
  const projectEpisodes = [];
  for (const [issueKey, links] of [...linksByIssue.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
    const issue = issueMap.get(issueKey); const prs = links.map((link) => prMap.get(link.pr_number)).filter(Boolean).sort((a, b) => a.pr_number - b.pr_number); if (!issue || !prs.length) continue;
    const model = buildModelText(issue, prs, issueKey); const qualityFlags = [];
    if (!issue.description) qualityFlags.push("missing_jira_description"); if (prs.some((pr) => !pr.body)) qualityFlags.push("one_or_more_missing_pr_bodies"); if (prs.length > 1) qualityFlags.push("multiple_fixing_pr_candidates"); if (links.some((link) => link.pr_candidate_issue_count > 1)) qualityFlags.push("pr_references_multiple_issues"); if (prs.some((pr) => pr.commit_collection_may_be_truncated)) qualityFlags.push("pr_commit_collection_may_be_truncated"); if (links.every((link) => link.relationship === "references")) qualityFlags.push("reference_only_link_evidence");
    const candidateInducingPrs = []; const inducingSeen = new Set();
    for (const szz of issueSzzMap.get(issueKey) || []) {
      if (!szz.bug_introducing_commit) continue; const matches = commitToPr.get(szz.bug_introducing_commit) || [];
      if (!matches.length) { const signature = `${szz.bug_introducing_commit}|unresolved`; if (!inducingSeen.has(signature)) { inducingSeen.add(signature); candidateInducingPrs.push({ introducing_commit: szz.bug_introducing_commit, pr_id: null, provenance: "SZZ candidate introducing commit; no collected PR match", fixing_commit: szz.bug_fixing_commit }); } }
      for (const match of matches) { const signature = `${szz.bug_introducing_commit}|${match.pr_id}`; if (!inducingSeen.has(signature)) { inducingSeen.add(signature); candidateInducingPrs.push({ introducing_commit: szz.bug_introducing_commit, pr_id: match.pr_id, pr_url: match.pr_url, merged_at: match.merged_at, provenance: "SZZ candidate introducing commit matched to collected PR commit", fixing_commit: szz.bug_fixing_commit }); } }
    }
    const episode = { episode_id: episodeId(project, issueKey), dataset_version: version, schema_version: datasetConfig.schema_version, source_snapshot_date: snapshotDate, project: project.project, repository: project.repository, jira_tenant: project.jira_tenant, jira_key: issueKey, jira_url: jiraUrl(project, issueKey), jira_title: issue.title, jira_description: issue.description, jira_issue_type: issue.issue_type, jira_status: issue.status, jira_resolution: issue.resolution, created_at: issue.created_at, resolved_at: issue.resolved_at, collected_at: issue.collected_at, fixing_prs: prs.map((pr) => ({ pr_id: `${project.repository}#${pr.pr_number}`, repository: project.repository, pr_number: pr.pr_number, url: pr.url, title: pr.title, body: pr.body, state: pr.state, merged_at: pr.merged_at, merge_commit_sha: pr.merge_commit_sha, commit_shas: pr.commits.map((commit) => commit.sha), commit_collection_may_be_truncated: pr.commit_collection_may_be_truncated, curated_snapshot_hash: pr.curated_snapshot_hash })), link_ids: links.map((link) => link.link_id).sort(), link_evidence: links.map((link) => ({ link_id: link.link_id, relationship: link.relationship, evidence: link.evidence })), link_review_status: "pending", link_review_reason: null, candidate_inducing_prs: candidateInducingPrs, curated_source_fields: { jira_title: issue.title, jira_description: issue.description, fixing_pr_titles: prs.map((pr) => pr.title), fixing_pr_bodies: prs.map((pr) => pr.body) }, model_text: model.model_text, cleaning_policy_version: datasetConfig.cleaning_policy_version, cleaning_log: model.cleaning_log, quality_flags: [...new Set(qualityFlags)].sort(), truncation_info: { truncated: false, policy: `No source-length cap was applied in dataset version ${version}.` }, related_group_id: null, split: null, split_status: "provisional_pending_review", curated_snapshot_hashes: { jira: issue.curated_snapshot_hash, fixing_prs: prs.map((pr) => pr.curated_snapshot_hash) } };
    projectEpisodes.push(episode); allEpisodes.push(episode);
  }

  // Keep a compact, field-preserving source snapshot for provisional episode relationships.
  // Full tracker raw_data remains in MongoDB and would exceed the available workspace.
  const snapshotIssueKeys = new Set(eligibleLinks.filter((link) => issueMap.has(link.jira_key)).map((link) => link.jira_key));
  const snapshotPrNumbers = new Set(eligibleLinks.filter((link) => prMap.has(link.pr_number)).map((link) => link.pr_number));
  const issueWriter = new LineWriter(path.join(rawRoot, "jira", `${project.project}.jsonl`));
  for (const key of [...snapshotIssueKeys].sort()) issueWriter.write(issueMap.get(key));
  issueWriter.close();
  const prWriter = new LineWriter(path.join(rawRoot, "prs", `${project.project}.jsonl`));
  for (const number of [...snapshotPrNumbers].sort((a, b) => a - b)) prWriter.write(prMap.get(number));
  prWriter.close();
  const szzWriter = new LineWriter(path.join(rawRoot, "szz", `${project.project}.jsonl`));
  let snapshotSzzRows = 0;
  for (const key of [...snapshotIssueKeys].sort()) {
    for (const record of szzRecordsByIssue.get(key) || []) { szzWriter.write(record); snapshotSzzRows += 1; }
  }
  szzWriter.close();

  inventoryRows.push({ project: project.project, project_key: project.project_key, repository: project.repository, jira_tenant: project.jira_tenant, configured_database: project.configured_database, actual_database: project.actual_database, source_available: true, issues_collection: project.issues_collection, issue_count: stats.issue_count, unique_issue_count: stats.issue_keys.size, raw_snapshot_issue_count: snapshotIssueKeys.size, issue_date_earliest: stats.issue_date_earliest || null, issue_date_latest: stats.issue_date_latest || null, unparseable_issue_date_value_count: stats.unparseable_issue_dates, missing_issue_title_count: stats.missing_issue_title, missing_issue_title_pct: percent(stats.missing_issue_title, stats.issue_count), missing_issue_description_count: stats.missing_issue_description, missing_issue_description_pct: percent(stats.missing_issue_description, stats.issue_count), prs_collection: project.prs_collection, pr_count: stats.pr_count, merged_pr_count: stats.merged_pr_count, merged_pr_pct: percent(stats.merged_pr_count, stats.pr_count), raw_snapshot_pr_count: snapshotPrNumbers.size, pr_date_earliest: stats.pr_date_earliest || null, pr_date_latest: stats.pr_date_latest || null, unparseable_pr_date_value_count: stats.unparseable_pr_dates, missing_pr_title_count: stats.missing_pr_title, missing_pr_title_pct: percent(stats.missing_pr_title, stats.pr_count), missing_pr_body_count: stats.missing_pr_body, missing_pr_body_pct: percent(stats.missing_pr_body, stats.pr_count), szz_collection: project.szz_collection, szz_row_count: stats.szz_count, raw_snapshot_szz_row_count: snapshotSzzRows, szz_unique_issue_count: stats.szz_issue_keys.size, szz_unique_fixing_commit_count: stats.szz_fixing_commits.size, szz_unique_inducing_commit_count: stats.szz_inducing_commits.size, candidate_link_count: projectLinks.length, eligible_candidate_link_count: eligibleLinks.length, candidate_episode_count: projectEpisodes.length, notes: `${stats.prs_with_100_commits} PR(s) have exactly 100 stored commits and may be truncated. ${project.configured_database === project.actual_database ? "Configured and measured database names match." : "Configured database name differs from measured local database name."}` });
  for (const [category, counts] of [["issue_type", stats.issue_types], ["issue_status", stats.issue_statuses], ["issue_resolution", stats.issue_resolutions], ["issue_source_format", stats.issue_sources], ["pr_state", stats.pr_states]]) for (const [value, count] of Object.entries(orderedObject(counts))) observedRows.push({ project: project.project, category, value, count });
  sourceMetadata.push({ ...project, source_available: true, extracted_at: generatedAt, issue_count: stats.issue_count, pr_count: stats.pr_count, szz_count: stats.szz_count, raw_snapshot_issue_count: snapshotIssueKeys.size, raw_snapshot_pr_count: snapshotPrNumbers.size, raw_snapshot_szz_row_count: snapshotSzzRows, snapshot_policy: "Relationship-scoped curated snapshot. Exact projected values and normalized fields are retained; tracker-specific raw_data and personal author fields are omitted." });
}

const unionFind = new UnionFind(allEpisodes.map((episode) => episode.episode_id)); const prToEpisodes = new Map(); const commitToEpisodes = new Map(); const duplicateToEpisodes = new Map();
for (const episode of allEpisodes) {
  for (const pr of episode.fixing_prs) {
    if (!prToEpisodes.has(pr.pr_id)) prToEpisodes.set(pr.pr_id, []); prToEpisodes.get(pr.pr_id).push(episode.episode_id);
    for (const sha of [...new Set([...(pr.commit_shas || []), pr.merge_commit_sha].filter(Boolean))]) { if (!commitToEpisodes.has(sha)) commitToEpisodes.set(sha, []); commitToEpisodes.get(sha).push(episode.episode_id); }
  }
  const duplicateKey = normalizedDuplicateKey(episode); if (duplicateKey) { if (!duplicateToEpisodes.has(duplicateKey)) duplicateToEpisodes.set(duplicateKey, []); duplicateToEpisodes.get(duplicateKey).push(episode.episode_id); }
}
for (const ids of [...prToEpisodes.values(), ...commitToEpisodes.values(), ...duplicateToEpisodes.values()]) for (let i = 1; i < ids.length; i += 1) unionFind.union(ids[0], ids[i]);
const components = new Map(); for (const episode of allEpisodes) { const rootId = unionFind.find(episode.episode_id); if (!components.has(rootId)) components.set(rootId, []); components.get(rootId).push(episode.episode_id); }
const episodeGroup = new Map(); for (const ids of components.values()) { const sorted = [...ids].sort(); const groupId = `grp_${sha256(sorted.join("|")).slice(0, 20)}`; for (const id of sorted) episodeGroup.set(id, groupId); }
for (const episode of allEpisodes) { episode.related_group_id = episodeGroup.get(episode.episode_id); episode.split = provisionalSplit(episode.related_group_id); }
allLinks.sort((a, b) => a.project.localeCompare(b.project) || a.jira_key.localeCompare(b.jira_key) || a.pr_number - b.pr_number); allEpisodes.sort((a, b) => a.episode_id.localeCompare(b.episode_id)); allExclusions.sort((a, b) => a.project.localeCompare(b.project) || a.identity.localeCompare(b.identity));

const linksWriter = new LineWriter(path.join(dataRoot, "jira_pr_links.jsonl")); for (const link of allLinks) linksWriter.write(link); linksWriter.close();
const episodesWriter = new LineWriter(path.join(dataRoot, "episodes.jsonl")); for (const episode of allEpisodes) episodesWriter.write(episode); episodesWriter.close();
const pendingDocumentsWriter = new LineWriter(path.join(reviewCandidateRoot, "documents.pending_review.jsonl")); for (const episode of allEpisodes) pendingDocumentsWriter.write({ episode_id: episode.episode_id, related_group_id: episode.related_group_id, provisional_split: episode.split, link_review_status: episode.link_review_status, model_text: episode.model_text }); pendingDocumentsWriter.close();
const splitRows = allEpisodes.map((episode) => ({ episode_id: episode.episode_id, related_group_id: episode.related_group_id, split: episode.split, split_status: episode.split_status, review_status: episode.link_review_status, project: episode.project }));
const episodeByLink = new Map(); for (const episode of allEpisodes) for (const id of episode.link_ids) episodeByLink.set(id, episode);

function pilotStratum(link) {
  const episode = episodeByLink.get(link.link_id); const methods = new Set(link.evidence.map((item) => item.method));
  if ((episode && episode.fixing_prs.length > 1) || link.pr_candidate_issue_count > 1) return "many_to_many";
  const pr = episode && episode.fixing_prs.find((item) => item.pr_number === link.pr_number); if (pr && !pr.body) return "missing_pr_body";
  if (methods.has("fixing_commit_match") && !methods.has("explicit_fix_reference") && !methods.has("title_key_reference") && !methods.has("body_key_reference")) return "commit_only";
  if (methods.has("title_key_reference") && !methods.has("explicit_fix_reference")) return "title_reference";
  if (methods.has("body_key_reference") && !methods.has("explicit_fix_reference")) return "body_reference";
  if (methods.has("explicit_fix_reference")) return "explicit_fix";
  if (methods.has("fixing_commit_match")) return "commit_supported";
  return "other";
}
const eligiblePilotLinks = allLinks.filter((link) => episodeByLink.has(link.link_id)); const projectBuckets = new Map(); const stratumOrder = ["many_to_many", "missing_pr_body", "commit_only", "title_reference", "body_reference", "commit_supported", "explicit_fix", "other"];
for (const link of eligiblePilotLinks) { if (!projectBuckets.has(link.project)) projectBuckets.set(link.project, new Map()); const stratum = pilotStratum(link); if (!projectBuckets.get(link.project).has(stratum)) projectBuckets.get(link.project).set(stratum, []); projectBuckets.get(link.project).get(stratum).push(link); }
for (const strata of projectBuckets.values()) for (const links of strata.values()) links.sort((a, b) => sha256(`${datasetConfig.sampling_seed}|${a.link_id}`).localeCompare(sha256(`${datasetConfig.sampling_seed}|${b.link_id}`)));
const selectedPilot = []; const selectedIds = new Set(); const selectedEpisodeIds = new Set(); const activeProjects = [...projectBuckets.keys()].sort(); let cycle = 0;
while (selectedPilot.length < datasetConfig.pilot_size) {
  let added = false;
  for (const projectName of activeProjects) {
    const strata = projectBuckets.get(projectName);
    for (let offset = 0; offset < stratumOrder.length; offset += 1) {
      const stratum = stratumOrder[(cycle + offset) % stratumOrder.length]; const bucket = strata.get(stratum) || []; const candidate = bucket.find((link) => !selectedIds.has(link.link_id) && !selectedEpisodeIds.has(episodeByLink.get(link.link_id).episode_id));
      if (candidate) { selectedPilot.push({ link: candidate, stratum }); selectedIds.add(candidate.link_id); selectedEpisodeIds.add(episodeByLink.get(candidate.link_id).episode_id); added = true; break; }
    }
    if (selectedPilot.length >= datasetConfig.pilot_size) break;
  }
  cycle += 1; if (!added || cycle > datasetConfig.pilot_size * 2) break;
}

const pilotRows = []; const pilotPayloadWriter = new LineWriter(path.join(dataRoot, "pilot_payload.jsonl"));
for (const [index, selected] of selectedPilot.entries()) {
  const link = selected.link; const episode = episodeByLink.get(link.link_id); const pr = episode.fixing_prs.find((item) => item.pr_number === link.pr_number);
  pilotRows.push({ pilot_order: index + 1, selection_stratum: selected.stratum, link_id: link.link_id, episode_id: episode.episode_id, project: link.project, jira_key: link.jira_key, jira_url: link.jira_url, jira_title: episode.jira_title, jira_description_excerpt: normalizeText(episode.jira_description).slice(0, 600), pr_id: link.pr_id, pr_url: link.pr_url, pr_title: pr ? pr.title : null, pr_body_excerpt: pr ? normalizeText(pr.body).slice(0, 600) : null, evidence_methods: link.evidence.map((item) => item.method).join(";"), evidence_excerpt: link.evidence.map((item) => item.excerpt).filter(Boolean).join(" | ").slice(0, 800), automated_screen_status: link.automated_screen_status, problem_described: "", pr_addresses_problem: "", pr_merged: link.pr_merged_at ? "yes" : "unclear", text_sufficient: "", coordinated_prs_needed: "", duplicate_backport_or_entangled: "", reviewer_1_status: "", reviewer_1_reason_code: "", reviewer_1_reason: "", reviewer_2_status: "", reviewer_2_reason_code: "", reviewer_2_reason: "", adjudicated_status: "", adjudicated_reason_code: "", adjudicated_reason: "" });
  pilotPayloadWriter.write({ pilot_order: index + 1, selection_stratum: selected.stratum, link, jira: { title: episode.jira_title, description: episode.jira_description, issue_type: episode.jira_issue_type, status: episode.jira_status, resolution: episode.jira_resolution }, pr });
}
pilotPayloadWriter.close();

const inventoryHeaders = ["project", "project_key", "repository", "jira_tenant", "configured_database", "actual_database", "source_available", "issues_collection", "issue_count", "unique_issue_count", "raw_snapshot_issue_count", "issue_date_earliest", "issue_date_latest", "unparseable_issue_date_value_count", "missing_issue_title_count", "missing_issue_title_pct", "missing_issue_description_count", "missing_issue_description_pct", "prs_collection", "pr_count", "merged_pr_count", "merged_pr_pct", "raw_snapshot_pr_count", "pr_date_earliest", "pr_date_latest", "unparseable_pr_date_value_count", "missing_pr_title_count", "missing_pr_title_pct", "missing_pr_body_count", "missing_pr_body_pct", "szz_collection", "szz_row_count", "raw_snapshot_szz_row_count", "szz_unique_issue_count", "szz_unique_fixing_commit_count", "szz_unique_inducing_commit_count", "candidate_link_count", "eligible_candidate_link_count", "candidate_episode_count", "notes"];
writeCsv(path.join(dataRoot, "data_inventory.csv"), inventoryHeaders, inventoryRows);
writeCsv(path.join(dataRoot, "observed_status_resolution_values.csv"), ["project", "category", "value", "count"], observedRows);
writeCsv(path.join(dataRoot, "pilot_review.csv"), Object.keys(pilotRows[0] || { pilot_order: "" }), pilotRows);
writeCsv(path.join(dataRoot, "exclusions.csv"), ["exclusion_id", "entity_type", "identity", "project", "stage", "reason_code", "reason_detail", "rule_version", "dataset_version", "snapshot_date", "can_revisit"], allExclusions);
writeCsv(path.join(dataRoot, "splits.csv"), ["episode_id", "related_group_id", "split", "split_status", "review_status", "project"], splitRows);
fs.writeFileSync(path.join(rawRoot, "source_metadata.json"), JSON.stringify({ generated_at: generatedAt, snapshot_date: snapshotDate, sources: sourceMetadata }, null, 2) + "\n", "utf8");

const totalIssues = inventoryRows.reduce((sum, row) => sum + (Number(row.issue_count) || 0), 0); const totalPrs = inventoryRows.reduce((sum, row) => sum + (Number(row.pr_count) || 0), 0); const totalSzz = inventoryRows.reduce((sum, row) => sum + (Number(row.szz_row_count) || 0), 0);
const strongLinks = allLinks.filter((link) => link.automated_screen_status === "strong_candidate").length; const reviewLinks = allLinks.filter((link) => link.automated_screen_status === "candidate_needs_review").length; const excludedLinks = allLinks.filter((link) => link.automated_screen_status === "excluded").length; const outOfScopeLinks = allLinks.filter((link) => link.automated_screen_status === "out_of_scope").length; const unavailableProjects = inventoryRows.filter((row) => !row.source_available).map((row) => row.project);
const availableProjects = inventoryRows.filter((row) => row.source_available).map((row) => row.project);
const databaseNameMismatches = inventoryRows.filter((row) => row.source_available && row.configured_database !== row.actual_database).map((row) => `${row.project}: ${row.configured_database} != ${row.actual_database}`);
const splitCounts = allEpisodes.reduce((counts, episode) => { counts[episode.split] = (counts[episode.split] || 0) + 1; return counts; }, {});
const preparationReport = `# PR risk taxonomy dataset preparation report

Dataset version: ${version}  
Snapshot date: ${snapshotDate}  
Generated at: ${generatedAt}

## Outcome

The read-only audit measured ${totalIssues.toLocaleString()} Jira records, ${totalPrs.toLocaleString()} pull-request records, and ${totalSzz.toLocaleString()} base SZZ rows across ${inventoryRows.filter((row) => row.source_available).length} available project databases. Candidate generation detected ${allLinks.length.toLocaleString()} Jira-to-PR key or commit relationships. Automated scope and quality rules retained ${(strongLinks + reviewLinks).toLocaleString()} review-eligible relationships and formed ${allEpisodes.length.toLocaleString()} issue-level episodes. Eligible relationships remain pending human review; ${excludedLinks.toLocaleString()} excluded and ${outOfScopeLinks.toLocaleString()} out-of-scope relationships are marked not applicable.

The candidate links include ${strongLinks.toLocaleString()} strong automated candidates supported by explicit fixing language or a fixing-commit match, and ${reviewLinks.toLocaleString()} contextual references requiring closer review. Automated evidence categories are screening aids, not calibrated probabilities and not ground truth.

## Source coverage

Available configured projects: ${availableProjects.join(", ")}. ${unavailableProjects.length ? `Unavailable configured projects: ${unavailableProjects.join(", ")}; their counts remain unknown rather than being recorded as zero.` : "No configured project source is unavailable in this snapshot."}

${databaseNameMismatches.length ? `Configured and measured database names differ for: ${databaseNameMismatches.join("; ")}.` : "Configured and measured database names match for all available projects."} Project-level counts, date ranges, missingness, merge coverage, and commit-truncation warnings are recorded in \`data_inventory.csv\`; this preparation does not assume that the collected snapshots represent every historical source record.

The curated source snapshot preserves the exact projected values and normalized fields used for taxonomy preparation. It omits tracker-specific \`raw_data\` payloads and personal author fields. The original MongoDB databases remain the authoritative complete source.

## Preparation rules applied

- Every Jira key found in a PR title or body was retained.
- SZZ fixing commits were matched against collected PR commit SHAs and merge SHAs.
- Only merged PR candidates linked to defect-like issues with project-accepted closed/fixed workflow values and resolved timestamps entered the provisional episode corpus.
- Missing issues, unmerged PRs, explicitly excluded Jira resolutions, non-defect issue types, and insufficient text were logged in \`exclusions.csv\`.
- SZZ introducing commits were optional and never required for inclusion.
- No existing Bug, Security, Performance, or Maintainability annotation was added to discovery text.
- Source text was normalized conservatively. URLs, configured project issue keys, signature metadata, and email addresses were removed or masked in \`model_text\`; curated source fields remain separate.
- No source-length cap was applied. Document-length limits should be chosen only after reviewing the measured corpus.
- Episodes sharing a PR, any fixing commit SHA, or an exact long Jira description were assigned to one connected group before the provisional split.

## Provisional splits

Discovery: ${(splitCounts.discovery || 0).toLocaleString()} episodes.  
Development: ${(splitCounts.development || 0).toLocaleString()} episodes.  
Held-out evaluation: ${(splitCounts.held_out_evaluation || 0).toLocaleString()} episodes.

These assignments are deterministic and group-safe, but they are not frozen evaluation evidence while link review is incomplete. Pending documents are kept under \`review/candidates\`, outside method-input folders.

## Pilot

The pilot contains ${pilotRows.length} deterministically selected relationships from ${selectedEpisodeIds.size} distinct episodes and deliberately includes explicit fixes, commit-only matches, title/body references, missing PR bodies, and many-to-many cases where available. This difficult-case sample is for revising preparation rules. It is not an unbiased estimate of link accuracy.

## Limitations and required next actions

1. Complete the pilot review and independently double-review a subset.
2. Revise status/resolution mappings and link rules using the pilot findings.
3. Run a separate random audit to estimate link accuracy.
4. Review project-specific missing text, merge coverage, date ranges, and commit-truncation warnings before claiming cross-project completeness.
5. Freeze a new version only after accepted relationships, exclusions, connected groups, and splits are stable.
6. Generate BERTopic, TopicGPT, LLooM, and LLM-ITL inputs only from accepted episode IDs while preserving the same frozen splits.

The current corpus supports research on observed defect-related risks. It does not establish a complete taxonomy of every possible PR risk.
`;
fs.writeFileSync(path.join(dataRoot, "preparation_report.md"), preparationReport, "utf8"); fs.writeFileSync(path.join(reportRoot, "preparation_report.md"), preparationReport, "utf8");
const initialValidation = { dataset_version: version, generated_at: generatedAt, status: "pending_external_validation", counts: { inventory_projects: inventoryRows.length, available_projects: inventoryRows.filter((row) => row.source_available).length, links: allLinks.length, eligible_links: strongLinks + reviewLinks, episodes: allEpisodes.length, exclusions: allExclusions.length, pilot_rows: pilotRows.length }, warnings: ["All eligible links remain pending human review; excluded and out-of-scope links are not applicable.", "Provisional splits must not be treated as frozen evaluation partitions.", "Run scripts/validate_dataset.mjs before delivery."] };
fs.writeFileSync(path.join(reportRoot, "validation_report.json"), JSON.stringify(initialValidation, null, 2) + "\n", "utf8");

function listFilesRecursive(directory) {
  const output = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) { if (entry.name === ".generated_by_prrt") continue; const target = path.join(directory, entry.name); if (entry.isDirectory()) output.push(...listFilesRecursive(target)); else output.push(target); }
  return output;
}
const preManifestFiles = [rawRoot, dataRoot, methodRoot, reportRoot, reviewCandidateRoot].flatMap(listFilesRecursive).filter((filePath) => !filePath.endsWith("dataset_manifest.json") && !filePath.endsWith("SHA256SUMS")).sort();
const fileEntries = preManifestFiles.map((filePath) => ({ path: path.relative(root, filePath).replace(/\\/g, "/"), bytes: fs.statSync(filePath).size, sha256: hashFile(filePath) }));
const manifest = { dataset_version: version, schema_version: datasetConfig.schema_version, snapshot_date: snapshotDate, generated_at: generatedAt, corpus_status: "provisional_candidates_pending_human_review", scope: "Observed defect-related risks described by Jira issues and candidate fixing pull requests", source_scope: sourceMetadata, measured_counts: { jira_records: totalIssues, pr_records: totalPrs, base_szz_rows: totalSzz, detected_links: allLinks.length, candidate_links: allLinks.length, eligible_candidate_links: strongLinks + reviewLinks, automatically_excluded_links: excludedLinks, out_of_scope_links: outOfScopeLinks, provisional_episodes: allEpisodes.length, pilot_links: pilotRows.length, exclusions: allExclusions.length }, preparation: { sampling_seed: datasetConfig.sampling_seed, link_rule_version: datasetConfig.link_rule_version, cleaning_policy_version: datasetConfig.cleaning_policy_version, split_rule_version: datasetConfig.split_rule_version, split_ratios: datasetConfig.split_ratios, minimum_meaningful_text_characters: datasetConfig.minimum_meaningful_text_characters, source_snapshot_policy: "Relationship-scoped curated snapshot with exact projected source values and normalized preparation fields; original databases remain authoritative.", manual_review_complete: false, existing_taxonomy_labels_in_model_text: false }, files: fileEntries };
const manifestPath = path.join(dataRoot, "dataset_manifest.json"); fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + "\n", "utf8");
function writeChecksums(directory) { const files = listFilesRecursive(directory).filter((filePath) => !filePath.endsWith("SHA256SUMS")).sort(); const lines = files.map((filePath) => `${hashFile(filePath)}  ${path.relative(directory, filePath).replace(/\\/g, "/")}`); fs.writeFileSync(path.join(directory, "SHA256SUMS"), lines.join("\n") + "\n", "utf8"); }
writeChecksums(rawRoot); writeChecksums(dataRoot);
const methodReadme = `# Method inputs for ${version}\n\nNo method inputs are generated for the provisional dataset. Pending documents stay under review/candidates to reduce accidental evaluation leakage. Generate method-specific inputs only after human review and a frozen dataset version.\n`;
for (const method of ["bertopic", "topicgpt", "lloom", "llm_itl"]) fs.writeFileSync(path.join(methodRoot, method, "README.md"), methodReadme, "utf8");
print(JSON.stringify({ dataset_version: version, available_projects: inventoryRows.filter((row) => row.source_available).length, jira_records: totalIssues, pr_records: totalPrs, szz_rows: totalSzz, candidate_links: allLinks.length, provisional_episodes: allEpisodes.length, pilot_rows: pilotRows.length, output: dataRoot }, null, 2));

