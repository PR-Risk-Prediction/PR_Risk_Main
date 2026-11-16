# `config/` — pipeline configuration

Central configuration for the data-collection pipeline. Every stage reads from here rather than
holding its own constants, so a project switch is a config change and not a code change.

## Where it plugs in

Read by stages 1 to 6. Nothing writes to it at runtime.

```
config/  ──►  stage 1 Jira  ──►  stage 2 GitHub  ──►  stage 3 SZZ
              stage 4 mapping  ──►  stage 5 features  ──►  stage 6 filter
```

The graph side (`HeterogeneousGraphBuilding/`) does **not** use this. It takes its settings from CLI
flags, `db_name.json`, and `graph_training/model_config.py`.

## Files

| File | Purpose |
|---|---|
| `pipeline_config.yml` | All tunable values, grouped into six top-level sections |
| `config_loader.py` | YAML loader with a module-level cache, dot-notation `get()`, and typed accessors |

## `pipeline_config.yml`

| Section | Holds |
|---|---|
| `allow_env_overrides` | `false`. YAML wins over environment variables unless this is flipped |
| `jira` | `base_url`, JQL query, connection string |
| `szz` | Issue-key, version and SHA regexes. `extra_issue_key_regexes` extends matching without code changes |
| `pr_szz` | Maximum fixing files/lines and `selection: selected` or `all`; see the SZZ comparison README for paper-specific scope |
| `feature_extractor` | A deliberately separate regex block for linked-issue keyword features, so tuning feature extraction cannot disturb SZZ matching |
| `mapping` | `only_merged`, `observation_period_years` (2), `validate_commit_origin`, `require_observation_for_buggy_prs` |
| `naming` | Collection-name templates for every stage output |

### The one value you will change often

`jira.base_url` is per-tenant, and the pipeline covers three:

```yaml
base_url: "https://issues.apache.org/jira"     # Apache projects
# base_url: "https://issues.redhat.com"        # WildFly
# base_url: "https://hibernate.atlassian.net"  # Hibernate
```

Change it before a WildFly or Hibernate run and change it back afterwards. Pointing it at the wrong
tenant returns HTTP 410 for project keys it does not know, which looks like a network fault rather
than a config error.

## Using the loader

```python
from config import config_loader as cl

cl.load_config()
cl.get_jira_base_url()                              # 'https://issues.apache.org/jira'
cl.get_mapping('observation_period_years')          # 2
cl.format_collection('issues', PROJECT_KEY='KAFKA') # 'Issues_KAFKA'
cl.get('szz.issue_key_regex')                       # dot notation for anything
```

`format_collection()` is the single source of truth for collection names. Use it rather than
building names with f-strings, so a naming change stays in one place.

## Gotchas

**`get_mongo_connection_string()` and `get_db_name()` always return `None`.** They read
`mongodb.connection_string` and `mongodb.database_name`, but the YAML has no top-level `mongodb:`
key at all. The value actually used is the caller's hardcoded default, so editing the YAML has no
effect. Recorded as issue 6 in [KNOWN_ISSUES.md](../KNOWN_ISSUES.md).

**Three `mapping.*` keys are unreachable from YAML.** `pr_commit_mapper.py` reads them from its own
constants instead. Issue 17.

**`get_mapping()` is defined twice, identically.** Harmless, but a sign the file has not been
reviewed. Issue 19.

**`allow_env_overrides` is `false`.** Setting an environment variable will not override a YAML value.
`run_pipeline.py` works around this for Apache runs by passing `JIRA_BASE_URL` directly into the
stage-1 subprocess environment.
