import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(scriptDir, "..");
const config = JSON.parse(await fs.readFile(path.join(root, "config", "dataset.json"), "utf8"));
const dataDir = path.join(root, "data", config.dataset_version);
const reviewDir = path.join(root, "review", "candidates", config.dataset_version);
await fs.mkdir(reviewDir, { recursive: true });

async function readJsonl(file) {
  return (await fs.readFile(file, "utf8")).split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line));
}

function excerpt(value, max = 700) {
  const clean = String(value ?? "").replace(/\s+/g, " ").trim();
  return clean.length <= max ? clean : `${clean.slice(0, max - 1)}…`;
}

function csvCell(value) {
  if (value === null || value === undefined) return "";
  const text = String(value);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

const links = await readJsonl(path.join(dataDir, "jira_pr_links.jsonl"));
const episodes = await readJsonl(path.join(dataDir, "episodes.jsonl"));
const eligible = links.filter((link) => link.link_review_status === "pending");
const episodeByLink = new Map();
for (const episode of episodes) for (const linkId of episode.link_ids) episodeByLink.set(linkId, episode);

const headers = [
  "review_order", "link_id", "episode_id", "related_group_id", "project", "jira_key", "jira_url",
  "jira_title", "jira_description_excerpt", "pr_id", "pr_url", "pr_title", "pr_body_excerpt",
  "evidence_methods", "evidence_excerpt", "automated_screen_status", "automated_screen_reasons",
  "human_decision", "reason_code", "reason", "reviewer_id", "reviewed_at"
];
const rows = eligible
  .sort((a, b) => a.project.localeCompare(b.project) || a.jira_key.localeCompare(b.jira_key) || a.pr_id.localeCompare(b.pr_id))
  .map((link, index) => {
    const episode = episodeByLink.get(link.link_id);
    if (!episode) throw new Error(`Eligible link has no episode: ${link.link_id}`);
    const pr = episode.fixing_prs.find((candidate) => candidate.pr_id === link.pr_id);
    if (!pr) throw new Error(`Eligible link has no fixing PR in episode: ${link.link_id}`);
    return [
      index + 1, link.link_id, episode.episode_id, episode.related_group_id, link.project, link.jira_key, link.jira_url,
      episode.jira_title, excerpt(episode.jira_description), link.pr_id, link.pr_url, pr.title, excerpt(pr.body),
      link.evidence.map((item) => item.method).join(";"), link.evidence.map((item) => excerpt(item.excerpt, 350)).join(" | "),
      link.automated_screen_status, link.automated_screen_reasons.join(";"), "", "", "", "", ""
    ];
  });

const csv = [headers, ...rows].map((row) => row.map(csvCell).join(",")).join("\n") + "\n";
const outputPath = path.join(reviewDir, "full_link_review.csv");
await fs.writeFile(outputPath, csv, "utf8");
await fs.writeFile(path.join(reviewDir, "full_link_review.README.md"), `# Full Jira–PR link review\n\nDataset: \`${config.dataset_version}\`\n\nThis file contains ${rows.length.toLocaleString("en-US")} machine-eligible relationships. Complete only the final five columns. Use \`accepted\`, \`rejected\`, or \`unclear\` in \`human_decision\`; \`unclear\` must be adjudicated before a reviewed dataset can be frozen. Preserve \`link_id\` and all evidence columns. AI-assisted pilot recommendations are not human decisions.\n`, "utf8");
console.log(JSON.stringify({ output: outputPath, rows: rows.length }, null, 2));
