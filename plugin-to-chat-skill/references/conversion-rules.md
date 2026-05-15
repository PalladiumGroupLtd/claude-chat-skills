# Conversion rules

Detailed reference for what `plugin-to-chat-skill` does with each piece of a Claude Code plugin. Load this only when the conversion produces unexpected output, when the plugin has unusual structure, or when the user asks why something was dropped.

## Plugin layout (input)

```
<plugin-root>/
├── .claude-plugin/
│   └── plugin.json              # required: { name, version, description, author }
├── commands/                    # slash commands (.md with YAML frontmatter)
├── hooks/
│   └── hooks.json               # event hook definitions (often [])
├── skills/                      # bundled skills
│   └── <skill-name>/
│       ├── SKILL.md
│       ├── scripts/             # (optional)
│       ├── references/          # (optional)
│       └── assets/              # (optional)
└── README.md                    # (optional)
```

## Per-artefact handling

| Artefact | Action | Why |
|---|---|---|
| `.claude-plugin/plugin.json` | Read for name + version → embedded in provenance; original file dropped | Manifest format doesn't apply in chat |
| `skills/<n>/SKILL.md` | Converted to YAML-frontmatter format | Plugin format and chat-skill format differ; see below |
| `skills/<n>/scripts/` | Copied verbatim | Bundled scripts work identically in chat sandbox |
| `skills/<n>/references/` | Copied verbatim | Progressive disclosure works the same way |
| `skills/<n>/assets/` | Copied verbatim | Templates/fonts/icons work the same way |
| `commands/*.md` | Dropped, reported | Slash commands don't exist in claude.ai chat |
| `hooks/hooks.json` | Dropped, reported (if non-empty) | No hook event surface in chat |
| `agents/` (subagents) | Dropped, reported | Chat sandbox is single-agent |
| `mcp.json` or MCP configs | Dropped, reported | Chat skills can't bring their own MCP wiring |
| `README.md` | Ignored | Skill-internal docs only; not a chat skill concern |
| Anything else | Reported as "other top-level files", not copied | Conservative default |

## The SKILL.md conversion specifically

Two source formats are common.

**Format A — already chat-compliant:**

```
---
name: skill-name
description: ...
---
# Heading
body...
```

This is preserved as-is with two modifications:
1. The provenance block is inserted between the frontmatter and the body.
2. If no `compatibility` field is present, one is added pointing at the chat sandbox.

**Format B — Claude Code plugin format** (used by the PE plugin and most current examples):

```
# Title Case Heading

description: A prose description, possibly long, that describes when this skill
triggers and what it does. May wrap across multiple lines.

## Workflow
...
```

This requires conversion:

1. **Name** is taken from the directory name. If the directory name isn't kebab-case, the conversion fails — chat-skill validation requires it.
2. **Description** is extracted from the `description:` line (matched case-insensitively, with optional bold markers). Continuation lines are collected until a blank line, a markdown header, or another `field:` line.
3. **Title** (the `# H1` heading) is preserved as the first body element.
4. **Body** is everything else, with the original `description:` line removed.
5. **Frontmatter** is generated as YAML with `name`, `description`, and `compatibility`.

## Sanitisation applied to descriptions

- Angle brackets (`<`, `>`) are replaced with parentheses. The chat-skill validator forbids them in descriptions because they can confuse YAML parsing and trigger XML-like interpretation downstream.
- Multiple whitespace characters (including newlines from wrapped continuation lines) are collapsed to single spaces.
- If the description exceeds 1024 characters, it's truncated at the nearest sentence boundary before position 1020. If no sentence break is found in the last 200 chars, it's hard-truncated with `...`.

When sanitisation changes anything material, the conversion report notes it for that skill.

## Provenance block

Inserted as HTML comments between the frontmatter and the first heading:

```html
<!-- plugin-to-chat-skill provenance — do not edit by hand -->
<!-- source-url: https://github.com/owner/repo/tree/branch/path -->
<!-- plugin-name: private-equity -->
<!-- plugin-version: 0.1.0 -->
<!-- source-skill-path: skills/dd-checklist/SKILL.md -->
<!-- commit-sha: abc1234 -->
<!-- converted-at: 2026-05-14T10:30:00Z -->
```

Why HTML comments rather than YAML metadata fields:
- The chat-skill validator restricts frontmatter to a known set of keys; arbitrary `provenance:` blocks would be rejected.
- The `metadata` key technically allows nested data, but adding several plugin-specific fields there pollutes a generic key with skill-specific semantics.
- HTML comments are invisible when the skill is rendered, easy to grep on, and don't interfere with anything.

When checking for updates, parse these comments to find the source commit. If the upstream commit hasn't moved, no update is needed.

## Edge cases the parser handles

- **Description on multiple lines.** Continuation logic walks forward until a blank line, a new `#` heading, or another `field:` line.
- **Bold description marker.** `**Description:**` matches the same as `description:`.
- **Description before the title.** If the `description:` line appears before any `# H1`, it's still found (the parser searches the whole document, not just post-title).
- **No description at all.** If neither YAML frontmatter nor a `description:` line is found, the parser falls back to using the first non-heading paragraph. If even that fails, it generates a placeholder noting the description was missing. The conversion report flags this as a quality issue — the resulting skill will trigger poorly.
- **Existing frontmatter with unexpected keys.** Unknown keys are silently dropped; the validator would reject them anyway. Known optional keys (`license`, `allowed-tools`, `metadata`, `compatibility`) are preserved.

## Description quality assessment

After each skill is converted, its description is scored as `good`, `weak`, or `missing`. The classifier is intentionally cautious — it would rather false-flag a borderline description than let a genuinely weak one through, because the cost of an unnecessary review pass is much lower than the cost of a converted skill that fails to trigger.

Reason markers attached to a `weak`/`missing` rating:

| Marker | Trigger | What it suggests |
|---|---|---|
| `placeholder_inserted` | Description contains "source did not specify a description" | The source skill had no description at all; the script fell back to a placeholder. Always treat as `missing`. |
| `short` | Description under 80 chars | Probably a title fragment or one-liner; unlikely to fire reliably without trigger phrases. |
| `no_trigger_phrase` | No occurrence of "use this", "use when", "trigger", "when the user", "whenever", "invoke", etc. | Description states what the skill *is* but not *when to call it*. |
| `vague_opener` | Starts with "A skill for", "Helper for", "This skill", etc., and is under 200 chars | Generic template phrasing with no specificity. |
| `no_sentence_punctuation` | No `.`, `!`, or `?` in a description >40 chars | Looks like a title fragment that got promoted to description by the fallback path. |

Skills tagged `good` are passed through untouched. Skills tagged `weak` or `missing` are listed in the report's "Description quality — enrichment candidates" section along with any inbound commands that referenced them — that section is the brief for Claude's enrichment pass.

## Cross-skill dependency detection

After all skills in a plugin are converted, the converter scans each one's body for word-boundary occurrences of every other skill's kebab-case name. Matches are recorded in two complementary fields:

- `references_skills` — names found inside this skill's body.
- `referenced_by_skills` — the reverse index (which other skills mention this one).

The match is deliberately permissive (any word-boundary occurrence, with no requirement to be in a "skill"-context phrase). False positives are cheap — they appear in the report, where a reviewer can discount obviously incidental hits. False negatives are expensive — they mean a real dependency goes unnoticed and the user finds out only when a converted skill says "first run the X skill" and X doesn't exist.

The converter also joins each slash command's `referenced_skill` field back onto the corresponding skill entry as `invoked_by_commands`. Inbound commands are the single best raw material for enriching a weak description, since the command description was written explicitly to invoke the skill.

Chat skills don't compose programmatically the way Claude Code skills can — there's no "now invoke skill X" mechanism. So cross-references are surfaced as *documentation*, not rewired into anything. If a referenced skill was dropped or renamed during conversion, surface that to the user so they can decide whether to update the prose.

## What is *not* handled (intentionally)

- **Rewriting weak descriptions automatically.** The converter scores quality and surfaces enrichment material, but the rewrite itself is done by Claude in the enrichment stage of the pipeline — not by the script. This keeps the rewrite informed by full conversation context (the user's domain, related skills, etc.) rather than mechanical templating.
- **Splitting overlong skills.** A 2000-line SKILL.md will validate with a warning but isn't auto-split. Recommend the user move detail into `references/` themselves.
- **Auto-rewriting cross-skill references.** Detection is done; substitution is not. If skill A says "first run the `b` skill" and `b` was dropped during conversion, the converter flags the orphaned reference but doesn't excise or rephrase it.
- **MCP-equivalent fallbacks.** If a plugin relies on MCP for, say, Asana access, this skill doesn't synthesise an equivalent. Just drops the wiring and notes it.

## When a skill is already chat-compliant

If the source uses YAML frontmatter (Format A), preserve the original description text verbatim. Don't apply the sanitisation pass except angle-bracket replacement and the 1024-char limit — the original author wrote it that way intentionally. Provenance is still added.
