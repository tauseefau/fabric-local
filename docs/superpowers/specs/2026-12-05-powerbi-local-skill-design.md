# powerbi-local skill: design

## Intent
A Power BI developer runs fabric-local on their own machine. Their agent (Claude Code, Codex, opencode,
Hermes, ...) hands it DAX and Power BI / Fabric questions. DAX is never handed over unchecked without saying so:
v4 writes correct DAX for 25/98 held-out requests (53/98 run), so checking is the point.

## Goals
- Schema from any of: Power BI Desktop (open model), a PBIP/TMDL folder, a published workspace model.
- DAX checked by running it where possible: Desktop (via powerbi-modeling-mcp) or workspace (pbi.py).
- Power BI / Fabric how-to questions through the existing tool loop (agent.py).
- Installable in Claude Code as a plugin; other agents copy the skill folder.

## Non-goals / anti-goals
- No writing measures into a model or PBIP files without the developer's OK.
- No bundling Microsoft's Fabric skills docs; users install that plugin.
- No MCP server of our own; no Python ADOMD connection to Desktop.

## Approaches
1. Skill folder in the fabric-local repo + Claude Code plugin manifests (picked: one repo, one link, reuses ask.py/pbi.py).
2. Separate self-contained skill repo (clean install, duplicated code that drifts).
3. Own MCP server (any MCP agent, much more code).

## Design
- ask.py: `--pbip PATH` (schema from `*.SemanticModel/definition/tables/*.tmdl` via pbi.schema),
  `--schema FILE` (pbi.schema-shaped JSON, e.g. built by the agent from powerbi-modeling-mcp),
  `--semantic-model WORKSPACE/MODEL` (schema if no other source, and runs the check). Without a check it prints
  `NOT CHECKED`. Default model `hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M`.
- skills/powerbi-local/SKILL.md: setup; when to use; per-source workflow (Desktop via powerbi-modeling-mcp:
  read schema -> --schema file -> ask -> run `EVALUATE` check through the MCP); rules: show check result,
  one retry with the error, then hand back; never write without asking; state measured accuracy.
- .claude-plugin/marketplace.json + plugin.json at repo root. README: install lines for Claude Code and others.

## Left to the builder
Exact SKILL.md wording; check query shape reuses dax_teach.check_query.
