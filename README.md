> [!WARNING]
> **Pre-production.** Experimental, provided as-is, no warranty. Behaviour and outputs may change between releases. Validate converted skills before relying on them. Not affiliated with or endorsed by Anthropic.


# Claude chat skills: authoring and plugin conversion

Two [Agent Skills](https://agentskills.io) for use inside the **claude.ai chat sandbox** (the Code Execution / File Creation environment), one for authoring new skills end-to-end, one for porting existing Claude Code / Cowork plugins into chat-compatible `.skill` files.

- [`chat-skill-creator/`](./chat-skill-creator) — interactive skill author + validator + packager
- [`plugin-to-chat-skill/`](./plugin-to-chat-skill) — GitHub-plugin → `.skill` converter (depends on `chat-skill-creator`)

---

## Motivation

Agent Skills are an [open standard](https://github.com/agentskills/agentskills) released by Anthropic in December 2025 and now adopted across Claude Code, ChatGPT/Codex, Cursor, GitHub Copilot, VS Code, and others. The format is uniform on paper. The **runtime constraints**, however, differ sharply between surfaces — and the chat sandbox is the most constrained:

- Single-session, single-agent, ephemeral
- No subagents, no hooks, no slash commands, no per-skill MCP wiring
- Restricted network egress; no runtime package installation
- Manual upload via the UI — no `~/.claude/skills/` filesystem path, no CLI install

Two practical gaps follow:

1. **Authoring inside chat is awkward.** Anthropic's reference skill-creator workflow lives in Claude Code. There's no equivalent that runs end-to-end inside a claude.ai chat session — drafting, test-prompting, validating, and packaging into the zipped `.skill` artefact the UI accepts.
2. **Claude Code / Cowork plugins don't drop into chat as-is.** Plugin source trees mix `skills/`, `commands/`, `hooks/`, MCP server configs, and subagent definitions, and many use an inline `description:` line rather than YAML frontmatter. The chat sandbox rejects most of that. Hand-conversion is mechanical, error-prone, and loses the provenance needed to check for updates later.

This repo addresses both.

---

## Goal

A pair of skills that, once installed in claude.ai, let you:

| Skill | Does |
|---|---|
| `chat-skill-creator` | Walk a workflow → draft `SKILL.md` (with progressive disclosure, bundled scripts/references where they earn their place) → run test prompts in-session → validate frontmatter → emit an installable `.skill` zip. Holds its output to the standard's structural rules: kebab-case `name` matching the parent directory, `description` ≤1024 chars, no reserved `claude` token in the name. |
| `plugin-to-chat-skill` | Take a GitHub URL pointing at a Claude Code / Cowork plugin (anything with `.claude-plugin/plugin.json`), shallow-checkout, convert each bundled skill into chat-compliant form, drop incompatible pieces (commands, hooks, MCP, subagents) with an explicit conversion report, enrich weak descriptions using inbound command text as signal, validate against `chat-skill-creator`'s rules, package one `.skill` per source skill, and embed provenance (source URL + commit SHA) so the same plugin can be re-checked for updates later. |

Neither skill auto-installs the output. Both produce zipped `.skill` files for manual upload — that constraint comes from claude.ai, not the skills.

---

## Quick start

For someone who already has a claude.ai Pro/Max/Team/Enterprise account with Code Execution enabled:

1. Download both `.skill` files from the [latest release](https://github.com/<your-org>/<repo>/releases/latest).
2. In claude.ai, go to **Customize → Skills**, click **Upload skill**, select each file, toggle both on.
3. Start a new chat (Code Execution / File Creation enabled) and say:
   > "Convert `https://github.com/anthropics/financial-services/tree/main/plugins/vertical-plugins/private-equity` into chat skills."

When `.skill` files start appearing in the chat output (typically 1–3 minutes for a multi-skill plugin), both skills are working. Walk-through of what just happened is in [Worked example](#worked-example-converting-the-anthropic-pe-plugin) below.

---

## Prerequisites

| | Requirement | Source |
|---|---|---|
| Plan | claude.ai on **Pro, Max, Team, or Enterprise** | [platform.claude.com — Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) |
| Capability | **Code Execution and File Creation** enabled (under `Settings → Capabilities`) | [support.claude.com — Use Skills in Claude](https://support.claude.com/en/articles/12512180-use-skills-in-claude) |
| Inter-skill | `plugin-to-chat-skill` calls `chat-skill-creator`'s validator and packager directly. If you install the converter, install the author skill alongside it — the converter will fail loudly otherwise rather than vendor a substitute. | [`plugin-to-chat-skill/SKILL.md`](./plugin-to-chat-skill/SKILL.md) frontmatter |

Free-tier accounts can't currently upload custom skills (per the platform docs cited above). Claude Code users don't need these skills — Claude Code already has a filesystem-based skill story and Anthropic's own [skill-creator](https://github.com/anthropics/skills) workflow.

---

## Usage

### Install

**Recommended — download pre-packaged `.skill` files from Releases.** Each tagged release on this repo attaches both skills, pre-zipped and validated, ready for upload:

```bash
# Auto-redirects to the asset on the latest release
curl -LO https://github.com/<your-org>/<repo>/releases/latest/download/chat-skill-creator.skill
curl -LO https://github.com/<your-org>/<repo>/releases/latest/download/plugin-to-chat-skill.skill
```

Or browse the [Releases page](https://github.com/<your-org>/<repo>/releases/latest) and download via the browser. Release notes name the source commit and any behavioural changes since the previous release.

**Alternative — build from source.** If you've cloned the repo and edited a skill locally, package it yourself:

```bash
cd chat-skill-creator && zip -r ../chat-skill-creator.skill . -x "*.DS_Store" "__pycache__/*" && cd ..
cd plugin-to-chat-skill && zip -r ../plugin-to-chat-skill.skill . -x "*.DS_Store" "__pycache__/*" && cd ..
```

**Upload to claude.ai.** Go to **Customize → Skills** (Pro/Max) or **Settings → Features → Skills** (some org/plan variants — the path has shifted across UI revisions; both currently resolve to the same upload surface). Click **Upload skill**, select each `.skill` file, toggle each one on. Start a new chat with Code Execution / File Creation enabled.

### Invoke

The descriptions are written to trigger on natural phrasing. You shouldn't need to name the skill.

**Authoring a new skill:**
> "Make me a skill that cleans up Strava `.fit` files and produces a normalised CSV."
>
> "Turn the workflow we just walked through into a skill."
>
> "Here's a draft `SKILL.md` — review and package it."

**Converting a plugin:**
> "Convert `https://github.com/<owner>/<repo>/tree/main/plugins/<plugin-name>` into chat skills."
>
> "Install the `<plugin-name>` plugin in chat from `<url>`."
>
> "Re-pull the `<plugin-name>` plugin and tell me what changed."

Each session ends with one or more `.skill` files presented for download. Upload via the same path as above.

### Updating

`plugin-to-chat-skill` embeds an HTML-comment provenance block at the top of every converted `SKILL.md` containing the source URL and commit SHA. To check for updates: re-invoke with the same GitHub URL (or re-upload the previous `.skill` files for diffing) and the skill will compare commit SHAs and only re-emit skills whose source actually changed.

---

## What does and doesn't transfer (plugin conversion)

For honesty on the conversion side — these are dropped, not silently lost; the conversion report names each one:

| Plugin element | Chat skill equivalent |
|---|---|
| `skills/<name>/SKILL.md` | Converted to YAML-frontmatter format, name set from directory, provenance prepended, body preserved |
| `skills/<name>/scripts/`, `references/`, `assets/` | Copied verbatim |
| `commands/*.md` (slash commands) | **Dropped.** Slash commands don't exist in chat. Their descriptions are mined for trigger material when the referenced skill's description is weak. |
| `hooks/hooks.json` | **Dropped.** No hook surface in the chat sandbox. |
| MCP server configs | **Dropped.** Chat skills can't bring their own MCP wiring; users connect MCP servers separately via their account settings. |
| Subagent definitions | **Dropped.** Single-agent sandbox. |
| `.claude-plugin/plugin.json` | Read for name + version, then dropped. |

Cross-skill references inside skill bodies ("first run the X skill, then…") are preserved as prose but are not programmatic invocations — chat skills don't compose at the runtime layer, they compose because the model reads them.

---

## Worked example: converting the Anthropic PE plugin

A concrete walk-through using Anthropic's official Cowork plugin for private equity, [`anthropics/financial-services/plugins/vertical-plugins/private-equity`](https://github.com/anthropics/financial-services/tree/main/plugins/vertical-plugins/private-equity). It's a good test target because it exercises every conversion rule: real skills, real slash commands, a populated `hooks/` directory, and inherited MCP wiring from the core `financial-analysis` plugin.

**The invocation:**

> "Convert `https://github.com/anthropics/financial-services/tree/main/plugins/vertical-plugins/private-equity` into chat skills."

**What `plugin-to-chat-skill` does in order:**

1. **Fetch.** Shallow sparse-checkout via `git`. Detects `.claude-plugin/plugin.json` at the path, captures the commit SHA, names the plugin (`private-equity`) and reads the manifest description: *"Private equity deal sourcing and workflow tools: company discovery, CRM integration, and founder outreach"* ([source](https://github.com/anthropics/financial-services/blob/main/.claude-plugin/marketplace.json)).
2. **Discover.** Walks `skills/` and emits one chat-compliant skill folder per source skill — covering the PE workflows in the plugin (deal sourcing, screening, diligence prep, IC memos, portfolio monitoring and similar; the exact set is whatever's currently committed under [`skills/`](https://github.com/anthropics/financial-services/tree/main/plugins/vertical-plugins/private-equity), which evolves over time).
3. **Analyse and drop.** Surfaces everything that won't survive the chat sandbox. For this plugin specifically:
   - **`commands/*.md`** — every slash command (e.g. `/source`, `/screen-deal`, `/ic-memo`, `/portfolio`, …) gets dropped. Each command's description is harvested as enrichment material for the skill it references.
   - **`hooks/`** — dropped with a warning in the report. No hook surface in chat.
   - **`.mcp.json`** in the parent `financial-analysis` plugin (the 11 data connectors — Capital IQ, LSEG, etc.) — not present in `private-equity` itself, but if a user pointed at `financial-analysis`, those would all drop. Chat skills can't bring their own MCP wiring; the user wires MCP separately at the account level.
   - **`.claude-plugin/plugin.json`** — read for name and version, then dropped.
4. **Quality check the descriptions.** Each converted skill is tagged `good`, `weak`, or `missing`. For plugins authored to Anthropic's own conventions, most descriptions land `good`. Where a skill body is thin (some PE plugin skills are short workflow notes rather than full procedural docs), the converter rewrites the description using the inbound slash-command description as material — because that text was written specifically to invoke the skill, it's the cleanest trigger signal available.
5. **Validate.** Each skill runs through `chat-skill-creator`'s `quick_validate.py`: `name` kebab-case, `name` matches directory, `description` ≤1024 chars, no reserved `claude` token, no unexpected frontmatter keys.
6. **Package.** Emits one `.skill` zip per converted skill into `/mnt/user-data/outputs/`, with a provenance HTML comment at the top of each `SKILL.md` recording the source URL and commit SHA.

**What you receive in chat (rough shape — exact skill count depends on the repo state at the time you run it):**

```
Done. Converted the **private-equity** plugin (commit <sha>) into N chat skills.

Files (install each via Customize → Skills → Upload):
- deal-sourcing.skill — find target companies, screen them, draft founder outreach
- dd-checklist.skill — diligence request lists by sector and deal type
- ic-memo.skill — investment committee memo drafting
- portfolio-monitoring.skill — portfolio company KPI and covenant tracking
- ...

Dropped during conversion:
- 10 slash commands (their descriptions were used to enrich the related skills)
- hooks/ directory
- No MCP wiring was present at the plugin level (inherited from financial-analysis core)

Provenance is embedded in each skill. To check for updates, just say
"check the private-equity plugin for updates" and re-supply the URL.
```

**What you trade by moving to chat:**

- **Slash commands → natural-language invocation.** `/ic-memo Acme Corp` becomes "draft an IC memo for Acme Corp." Triggering should be close to equivalent if the source skill's description was enriched from the command description. Faster fallback in chat: just name the skill ("use the ic-memo skill on this").
- **Capital IQ / LSEG / other data connectors → manual wire-up.** The financial-services plugins assume the core `financial-analysis` plugin's MCP servers are connected. In claude.ai chat, you'd connect those MCPs via your account's connector settings instead. The skills themselves still know to use them; they just don't ship the wiring.
- **Sub-agents (if any) → single-agent execution.** The PE plugin doesn't rely heavily on subagents, but anything that did would degrade to inline execution.

**Updating later.** If Anthropic ships a new version of the plugin (the repo updates frequently — most recent edits were within the last few weeks at time of writing), re-invoke with the same URL. The skill diffs by commit SHA against the embedded provenance, re-emits only the skills whose source actually changed, and tells you which ones moved.

---

## Caveats

- **Manual upload is unavoidable.** No skill in claude.ai can install another skill into claude.ai. The output is always a `.skill` file you upload yourself.
- **Triggering accuracy depends on the description.** `chat-skill-creator` draws explicit attention to this and gives you a description-tightening pass; `plugin-to-chat-skill` enriches weak descriptions from inbound command text where it exists, but if the source plugin's skill bodies are thin, the converted description will be too. The skill will tell you which converted skills it thinks are weak.
- **Skills uploaded to claude.ai are private to the uploading account** on Pro/Max. Team and Enterprise plans can share, but sharing is off by default and requires an organisation owner to enable it ([source](https://support.claude.com/en/articles/12512180-use-skills-in-claude)).
- **The Agent Skills spec is deliberately small and under-specified in places** ([Simon Willison's notes](https://simonwillison.net/2025/Dec/19/agent-skills/) are a fair summary). Skills that work in chat are not guaranteed to work identically in Codex, Cursor, or Copilot — runtime constraints differ.

---

## Repository layout

```
.
├── README.md                       ← this file
├── chat-skill-creator/
│   ├── SKILL.md
│   ├── scripts/                    quick_validate.py, package_skill.py
│   └── references/                 (loaded on demand per progressive disclosure)
└── plugin-to-chat-skill/
    ├── SKILL.md
    ├── scripts/                    fetch_plugin.py, convert_plugin.py, package_skill.py
    └── references/
        └── conversion-rules.md
```
