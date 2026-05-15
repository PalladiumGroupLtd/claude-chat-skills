#!/usr/bin/env python3
"""Convert a fetched Claude Code plugin into chat-compliant skill directories.

For each skill in <plugin-dir>/skills/, this script:
  1. Reads the source SKILL.md
  2. Detects format (YAML frontmatter vs Claude Code plugin format)
  3. Produces a chat-compliant SKILL.md (YAML frontmatter, kebab-case name
     matching directory, description in frontmatter not body)
  4. Embeds a provenance HTML comment block for update tracking
  5. Copies all other files in the skill directory verbatim
  6. Writes everything under <out-dir>/<skill-name>/

It also writes <out-dir>/conversion-report.md summarising what was preserved,
transformed, and dropped (commands, hooks, MCP wiring).

Usage:
    python -m scripts.convert_plugin <plugin-dir> <out-dir> \
        --source-url <url> --commit <sha>
"""

import argparse
import datetime
import json
import re
import shutil
import sys
from pathlib import Path

import yaml


# Match a "description:" line in plugin-format SKILL.md. Handles **bold**,
# 'Description:' capitalisation, and >, leading whitespace.
DESC_LINE_RE = re.compile(
    r'^\s*\*{0,2}\s*(?:description|Description)\s*\*{0,2}\s*:\s*(.+?)\s*$'
)


def log(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def kebab_case_ok(name: str) -> bool:
    return bool(re.match(r'^[a-z0-9]+(-[a-z0-9]+)*$', name))


def parse_plugin_skill(content: str, dir_name: str) -> dict:
    """Parse a SKILL.md into structured components.

    Returns: {
      'name': str,
      'description': str,
      'body': str,           # markdown body, no frontmatter, no `description:` line
      'title': str | None,   # first H1 if present
      'has_frontmatter': bool,
      'extra_frontmatter': dict,   # other valid keys we should preserve
    }
    """
    # Case A: already has proper YAML frontmatter
    m = re.match(r'^---\n(.*?)\n---\n?(.*)$', content, re.DOTALL)
    if m:
        try:
            fm = yaml.safe_load(m.group(1)) or {}
            if isinstance(fm, dict):
                body = m.group(2).strip()
                title = None
                title_m = re.match(r'^# (.+)$', body, re.MULTILINE)
                if title_m:
                    title = title_m.group(1).strip()
                allowed_extra = {'license', 'allowed-tools', 'metadata',
                                 'compatibility'}
                return {
                    'name': fm.get('name', dir_name),
                    'description': fm.get('description', ''),
                    'body': body,
                    'title': title,
                    'has_frontmatter': True,
                    'extra_frontmatter': {k: v for k, v in fm.items()
                                          if k in allowed_extra},
                }
        except yaml.YAMLError:
            pass  # fall through

    # Case B: Claude Code plugin format — "# Title\n\ndescription: ..."
    lines = content.split('\n')

    # Find first H1 title
    title = None
    title_idx = None
    for i, line in enumerate(lines):
        if line.startswith('# '):
            title = line[2:].strip()
            title_idx = i
            break

    # Find description line (search anywhere in the doc, but most commonly
    # within ~15 lines of the title)
    desc_start = None
    desc_end = None
    description_text = None
    search_start = (title_idx + 1) if title_idx is not None else 0
    for j in range(search_start, len(lines)):
        line = lines[j]
        match = DESC_LINE_RE.match(line)
        if match:
            description_text = match.group(1).strip()
            desc_start = j
            # Collect continuation lines: non-empty, not starting a new section
            k = j + 1
            while k < len(lines):
                nxt = lines[k]
                if not nxt.strip():
                    break
                if nxt.startswith('#'):
                    break
                # Looks like another field? (e.g. 'allowed-tools:')
                if re.match(r'^\s*[a-zA-Z-]+\s*:\s', nxt):
                    break
                description_text += ' ' + nxt.strip()
                k += 1
            desc_end = k
            break

    # Build body: drop title line, drop description block
    body_lines = []
    for i, line in enumerate(lines):
        if title_idx is not None and i == title_idx:
            continue
        if desc_start is not None and desc_start <= i < desc_end:
            continue
        body_lines.append(line)

    # Trim leading/trailing blank lines
    body = '\n'.join(body_lines).strip()

    if not description_text:
        # Fallback: try to use the first paragraph as the description
        first_para = body.split('\n\n', 1)[0].strip()
        if first_para and not first_para.startswith('#'):
            description_text = first_para
        else:
            description_text = (
                f"Skill from the {dir_name} plugin. "
                f"(Source did not specify a description.)"
            )

    return {
        'name': dir_name,
        'description': description_text,
        'body': body,
        'title': title,
        'has_frontmatter': False,
        'extra_frontmatter': {},
    }


def sanitise_description(desc: str) -> str:
    """Apply chat-skill rules to a description: no angle brackets, max 1024 chars."""
    desc = desc.replace('<', '(').replace('>', ')')
    desc = re.sub(r'\s+', ' ', desc).strip()
    if len(desc) > 1024:
        # Truncate at last sentence boundary before 1020
        truncated = desc[:1020]
        cut = max(truncated.rfind('. '), truncated.rfind('! '), truncated.rfind('? '))
        if cut > 800:
            desc = truncated[:cut + 1]
        else:
            desc = truncated.rstrip() + '...'
    return desc


# Trigger-phrase markers — descriptions containing any of these tend to fire
# reliably in the chat sandbox because they signal *when* the skill should
# be invoked. Lowercased substring matches (not word-boundary) so things like
# "triggers" and "triggered" both match "trigger".
TRIGGER_MARKERS = (
    'use this', 'use when', 'use whenever', 'use for',
    'trigger', 'when the user', 'when a user', 'when asked',
    'whenever', 'for any task', 'for tasks',
    'invoke', 'apply when',
)

# Markers of vague/template-y openers that produce poor triggering.
WEAK_OPENERS = (
    'a skill for', 'helper for', 'helps with', 'utility for',
    'tool for', 'this skill', 'skill that',
)


def assess_description_quality(desc: str) -> dict:
    """Score a description for triggering quality.

    Returns {'quality': 'good'|'weak'|'missing', 'reasons': [str, ...]}.
    Heuristics are conservative — false-flag a borderline description rather
    than let a genuinely weak one through. The result is surfaced to the user
    in the conversion report so Claude can decide whether to enrich.
    """
    reasons = []
    d = desc.strip()
    d_lower = d.lower()

    # The script's own placeholder when no description was found upstream.
    if 'source did not specify a description' in d_lower:
        return {'quality': 'missing', 'reasons': ['placeholder_inserted']}

    if len(d) < 80:
        reasons.append('short')

    if not any(m in d_lower for m in TRIGGER_MARKERS):
        reasons.append('no_trigger_phrase')

    # Weak opener with nothing else compensating
    if any(d_lower.startswith(o) for o in WEAK_OPENERS) and len(d) < 200:
        reasons.append('vague_opener')

    # No sentence punctuation at all — usually means a title fragment got
    # promoted to a description by the fallback path.
    if '.' not in d and '!' not in d and '?' not in d and len(d) > 40:
        reasons.append('no_sentence_punctuation')

    if not reasons:
        return {'quality': 'good', 'reasons': []}
    return {'quality': 'weak', 'reasons': reasons}


def find_cross_skill_references(body: str, other_skill_names: set,
                                 self_name: str) -> list:
    """Find references to other plugin skills inside this skill's body.

    Looks for word-boundary occurrences of each other skill's kebab-case name.
    Returns a sorted list of referenced skill names (deduplicated).

    The match is intentionally permissive — false positives in the report
    are cheap, missed references are not. Reviewers (Claude + user) can
    discount obviously incidental hits.
    """
    found = set()
    for name in other_skill_names:
        if name == self_name:
            continue
        # Word-boundary match. Hyphens are word chars in `\b` for Python's
        # default regex flavour, so `\bdd-checklist\b` won't match inside
        # `dd-checklist-v2` — which is what we want.
        if re.search(rf'\b{re.escape(name)}\b', body):
            found.add(name)
    return sorted(found)


def build_provenance_block(meta: dict) -> str:
    return (
        "<!-- plugin-to-chat-skill provenance — do not edit by hand -->\n"
        f"<!-- source-url: {meta['source_url']} -->\n"
        f"<!-- plugin-name: {meta['plugin_name']} -->\n"
        f"<!-- plugin-version: {meta['plugin_version']} -->\n"
        f"<!-- source-skill-path: {meta['skill_path']} -->\n"
        f"<!-- commit-sha: {meta['commit_sha']} -->\n"
        f"<!-- converted-at: {meta['converted_at']} -->\n"
    )


def render_chat_skill_md(parsed: dict, provenance: str, *, default_compat: str) -> str:
    """Assemble the converted SKILL.md."""
    fm = {
        'name': parsed['name'],
        'description': parsed['description'],
    }
    # Carry forward compatibility if author set one; otherwise set our default
    extra = dict(parsed.get('extra_frontmatter', {}))
    if 'compatibility' not in extra:
        extra['compatibility'] = default_compat
    fm.update(extra)

    fm_text = yaml.safe_dump(fm, sort_keys=False, default_flow_style=False,
                             width=1000, allow_unicode=True).strip()

    title = parsed.get('title') or parsed['name'].replace('-', ' ').title()
    body = parsed['body'].strip()

    return (
        f"---\n{fm_text}\n---\n\n"
        f"{provenance}\n"
        f"# {title}\n\n"
        f"{body}\n"
    )


def convert_one_skill(src_skill_dir: Path, dest_root: Path, meta_base: dict,
                      report: list) -> dict:
    """Convert a single skill. Returns a report entry."""
    name = src_skill_dir.name
    entry = {'name': name, 'status': 'unknown', 'notes': []}

    if not kebab_case_ok(name):
        entry['status'] = 'failed'
        entry['notes'].append(
            f"Directory name '{name}' is not kebab-case; chat skills require "
            f"kebab-case names that match the directory."
        )
        return entry

    content = (src_skill_dir / 'SKILL.md').read_text()
    parsed = parse_plugin_skill(content, name)

    # Sanitise + warn if description was missing or had to be truncated
    original_desc = parsed['description']
    parsed['description'] = sanitise_description(original_desc)
    if len(original_desc) > 1024:
        entry['notes'].append(
            f"Description was {len(original_desc)} chars; truncated to "
            f"{len(parsed['description'])}."
        )
    if '<' in original_desc or '>' in original_desc:
        entry['notes'].append(
            "Angle brackets in description were replaced with parentheses "
            "(chat-skill validator forbids < and >)."
        )

    # Source path relative to plugin root (for provenance)
    skill_meta = dict(meta_base)
    skill_meta['skill_path'] = f"skills/{name}/SKILL.md"

    provenance = build_provenance_block(skill_meta)
    new_skill_md = render_chat_skill_md(
        parsed, provenance,
        default_compat='Designed for the Claude chat sandbox (Code Execution / File Creation)'
    )

    # Write out
    dest_skill_dir = dest_root / name
    if dest_skill_dir.exists():
        shutil.rmtree(dest_skill_dir)
    dest_skill_dir.mkdir(parents=True)

    (dest_skill_dir / 'SKILL.md').write_text(new_skill_md)

    # Copy everything else in the source skill dir (scripts/, references/,
    # assets/, etc.)
    copied = []
    for child in src_skill_dir.iterdir():
        if child.name == 'SKILL.md':
            continue
        dest_child = dest_skill_dir / child.name
        if child.is_dir():
            shutil.copytree(child, dest_child)
            copied.append(f"{child.name}/")
        else:
            shutil.copy2(child, dest_child)
            copied.append(child.name)

    entry['status'] = 'converted'
    entry['format'] = 'frontmatter' if parsed['has_frontmatter'] else 'plugin-style'
    entry['description_chars'] = len(parsed['description'])
    entry['description'] = parsed['description']  # for enrichment-pass context
    quality = assess_description_quality(parsed['description'])
    entry['description_quality'] = quality['quality']
    entry['description_quality_reasons'] = quality['reasons']
    # Stash the body so the post-conversion pass can scan for cross-refs.
    # Not written to disk; trimmed out before the JSON report is printed.
    entry['_body'] = parsed['body']
    if copied:
        entry['copied'] = copied

    return entry


def convert_plugin(plugin_dir: Path, out_dir: Path, *,
                   source_url: str, commit_sha: str) -> dict:
    """Convert one plugin. Returns a structured report dict."""
    plugin_dir = Path(plugin_dir).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = plugin_dir / '.claude-plugin' / 'plugin.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
    else:
        manifest = {}
    plugin_name = manifest.get('name', plugin_dir.name)
    plugin_version = manifest.get('version', 'unknown')

    meta_base = {
        'source_url': source_url,
        'commit_sha': commit_sha,
        'plugin_name': plugin_name,
        'plugin_version': plugin_version,
        'converted_at': datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ'),
    }

    report = {
        'plugin': plugin_name,
        'plugin_version': plugin_version,
        'source_url': source_url,
        'commit_sha': commit_sha,
        'skills': [],
        'dropped': {
            'commands': [],
            'hooks': 0,
            'other': [],
        },
    }

    # Convert skills
    skills_dir = plugin_dir / 'skills'
    if skills_dir.exists():
        for sd in sorted(skills_dir.iterdir()):
            if sd.is_dir() and (sd / 'SKILL.md').exists():
                log(f"Converting skill: {sd.name}")
                report['skills'].append(
                    convert_one_skill(sd, out_dir, meta_base, report))
    else:
        log("No skills/ directory in plugin — nothing to convert.")

    # Record commands (dropped)
    commands_dir = plugin_dir / 'commands'
    if commands_dir.exists():
        for cmd_file in sorted(commands_dir.glob('*.md')):
            try:
                cmd_content = cmd_file.read_text()
                # Try to extract the referenced skill name
                ref_skill_m = re.search(r'`([a-z][a-z0-9-]+)`\s+skill', cmd_content)
                ref_skill = ref_skill_m.group(1) if ref_skill_m else None
                # And the command's own description
                fm_m = re.match(r'^---\n(.*?)\n---', cmd_content, re.DOTALL)
                cmd_desc = ''
                if fm_m:
                    try:
                        cmd_fm = yaml.safe_load(fm_m.group(1)) or {}
                        cmd_desc = cmd_fm.get('description', '')
                    except yaml.YAMLError:
                        pass
                report['dropped']['commands'].append({
                    'name': cmd_file.stem,
                    'description': cmd_desc,
                    'referenced_skill': ref_skill,
                })
            except Exception as e:
                log(f"  warning: could not parse command {cmd_file.name}: {e}")

    # Record hooks (dropped)
    hooks_file = plugin_dir / 'hooks' / 'hooks.json'
    if hooks_file.exists():
        try:
            hooks = json.loads(hooks_file.read_text())
            if isinstance(hooks, list):
                report['dropped']['hooks'] = len(hooks)
        except Exception:
            pass

    # MCP config: check both .mcp.json (Claude Code) and mcp.json
    mcp_servers = None
    for candidate in ('.mcp.json', 'mcp.json'):
        mcp_path = plugin_dir / candidate
        if mcp_path.exists():
            try:
                mcp_data = json.loads(mcp_path.read_text())
                servers = mcp_data.get('mcpServers', {})
                mcp_servers = list(servers.keys())
            except Exception:
                mcp_servers = ['(unparseable)']
            break
    report['dropped']['mcp_servers'] = mcp_servers  # None | [] | [names...]

    # Record any other unrecognised top-level entries
    KNOWN = {'.claude-plugin', 'skills', 'commands', 'hooks', '.git',
             'README.md', 'LICENSE', '.gitignore', '.mcp.json', 'mcp.json',
             'agents'}
    other = []
    for child in plugin_dir.iterdir():
        if child.name not in KNOWN:
            other.append(child.name)
    report['dropped']['other'] = other

    # Agents (subagents) — Claude Code only
    agents_dir = plugin_dir / 'agents'
    if agents_dir.exists() and agents_dir.is_dir():
        agent_files = sorted(p.name for p in agents_dir.glob('*.md'))
        report['dropped']['agents'] = agent_files
    else:
        report['dropped']['agents'] = []

    # Post-conversion analysis: now that we know every skill name in the
    # plugin AND have the full dropped-commands list, we can:
    #   1. Detect cross-skill references in each body
    #   2. Join inbound commands back onto each skill
    # Both feed the description-enrichment story: weak descriptions paired
    # with strong command descriptions are the easiest wins.
    analyse_dependencies(report)

    # Strip the working `_body` field so it doesn't bloat the JSON report.
    for s in report['skills']:
        s.pop('_body', None)

    return report


def analyse_dependencies(report: dict) -> None:
    """Populate cross-skill references and inbound-command links on each skill.

    Mutates `report` in place. Safe to call when there are zero skills or
    zero commands.
    """
    skills = report.get('skills', [])
    converted = [s for s in skills if s.get('status') == 'converted']
    if not converted:
        return

    all_names = {s['name'] for s in converted}

    # 1. Cross-skill references: scan each body for other skill names.
    for s in converted:
        body = s.get('_body', '') or ''
        s['references_skills'] = find_cross_skill_references(
            body, all_names, s['name']
        )

    # 2. Inbound commands: for each command in dropped['commands'] whose
    #    referenced_skill is one we converted, attach a compact entry to
    #    that skill's `invoked_by_commands`.
    by_name = {s['name']: s for s in converted}
    for s in converted:
        s['invoked_by_commands'] = []
    for cmd in report.get('dropped', {}).get('commands', []):
        ref = cmd.get('referenced_skill')
        if ref and ref in by_name:
            by_name[ref]['invoked_by_commands'].append({
                'name': cmd.get('name'),
                'description': cmd.get('description', ''),
            })

    # Build a reverse index too: who references whom. This makes the
    # eventual report easier to read without recomputing.
    referenced_by = {name: set() for name in all_names}
    for s in converted:
        for target in s.get('references_skills', []):
            referenced_by[target].add(s['name'])
    for s in converted:
        s['referenced_by_skills'] = sorted(referenced_by.get(s['name'], set()))


def write_report_md(report: dict, out_path: Path):
    """Render the conversion report as markdown."""
    lines = [
        f"# Conversion report — {report['plugin']} v{report['plugin_version']}",
        "",
        f"- **Source:** {report['source_url']}",
        f"- **Commit:** `{report['commit_sha']}`",
        f"- **Converted:** {datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Skills converted",
        "",
    ]
    for s in report['skills']:
        line = f"- **{s['name']}** — {s['status']}"
        if s.get('format'):
            line += f" (source format: {s['format']})"
        if s.get('description_quality') and s['description_quality'] != 'good':
            line += f" — description: **{s['description_quality']}**"
        lines.append(line)
        if s.get('references_skills'):
            lines.append(
                f"  - references other skills: "
                + ", ".join(f"`{n}`" for n in s['references_skills'])
            )
        if s.get('referenced_by_skills'):
            lines.append(
                f"  - referenced by: "
                + ", ".join(f"`{n}`" for n in s['referenced_by_skills'])
            )
        if s.get('invoked_by_commands'):
            cmd_strs = [f"`/{c['name']}`" for c in s['invoked_by_commands']]
            lines.append(f"  - invoked in source plugin by: {', '.join(cmd_strs)}")
        for note in s.get('notes', []):
            lines.append(f"  - note: {note}")
    if not report['skills']:
        lines.append("_None._")

    # Description quality & enrichment section — only render if there's
    # something to act on.
    weak_skills = [s for s in report['skills']
                   if s.get('description_quality') in ('weak', 'missing')]
    if weak_skills:
        lines += [
            "",
            "## Description quality — enrichment candidates",
            "",
            "These skills have descriptions that may trigger poorly in the "
            "chat sandbox. Each entry lists the current description, the "
            "weakness markers detected, and any source-plugin commands that "
            "referenced this skill (those command descriptions are usually "
            "the strongest signal of how the author intended the skill to be "
            "invoked — good raw material for an enrichment rewrite).",
            "",
        ]
        for s in weak_skills:
            lines.append(f"### `{s['name']}`")
            lines.append("")
            lines.append(f"- **Current description ({s.get('description_chars', 0)} chars, {s['description_quality']}):**")
            lines.append(f"  > {s.get('description', '_(missing)_')}")
            reasons = s.get('description_quality_reasons', [])
            if reasons:
                lines.append(f"- **Markers:** {', '.join(reasons)}")
            cmds = s.get('invoked_by_commands', [])
            if cmds:
                lines.append("- **Inbound commands (use as enrichment material):**")
                for c in cmds:
                    desc = c.get('description', '') or '_(no description)_'
                    lines.append(f"  - `/{c['name']}`: {desc}")
            else:
                lines.append("- **Inbound commands:** none — enrich from body content only.")
            lines.append("")

    # Cross-skill reference summary — surfaces the dependency graph at a glance.
    cross_refs = [s for s in report['skills']
                  if s.get('references_skills') or s.get('referenced_by_skills')]
    if cross_refs:
        lines += [
            "",
            "## Cross-skill references",
            "",
            "These references were preserved literally in the converted "
            "bodies. Chat skills don't compose the way Claude Code plugins "
            "do (no programmatic skill-to-skill invocation), but the text "
            "references still serve as documentation. If a referenced skill "
            "was dropped or renamed, you'll want to update the prose.",
            "",
        ]
        for s in cross_refs:
            refs = s.get('references_skills', [])
            if refs:
                lines.append(
                    f"- `{s['name']}` → "
                    + ", ".join(f"`{n}`" for n in refs)
                )

    lines += ["", "## Dropped"]
    cmds = report['dropped']['commands']
    if cmds:
        lines.append(f"\n### Commands ({len(cmds)})")
        lines.append(
            "Slash commands don't exist in claude.ai chat. Users invoke "
            "skills by natural language instead — the skill descriptions "
            "already carry the relevant trigger phrases."
        )
        lines.append("")
        for c in cmds:
            ref = f" → `{c['referenced_skill']}`" if c['referenced_skill'] else ""
            lines.append(f"- `/{c['name']}`{ref}: {c['description']}")

    if report['dropped']['hooks']:
        lines.append(f"\n### Hooks: {report['dropped']['hooks']} (dropped — no hook surface in chat sandbox)")

    mcp_servers = report['dropped'].get('mcp_servers')
    if mcp_servers is not None:
        if mcp_servers:
            lines.append(f"\n### MCP server wiring (dropped)")
            lines.append(
                "Chat skills can't bundle their own MCP server configs. "
                "If skill bodies reference these services, the user needs "
                "to connect equivalents via Settings → Connectors:"
            )
            for s in mcp_servers:
                lines.append(f"- {s}")
        else:
            lines.append("\n### MCP config")
            lines.append("Source had an MCP config file but no servers defined. Nothing to drop.")

    agents = report['dropped'].get('agents', [])
    if agents:
        lines.append(f"\n### Subagents ({len(agents)}) (dropped)")
        lines.append(
            "The chat sandbox is single-agent. Workflows that relied on "
            "delegating to subagents need to be restructured as sequential "
            "steps performed by the main agent."
        )
        for a in agents:
            lines.append(f"- {a}")

    if report['dropped']['other']:
        lines.append("\n### Other top-level files (not copied)")
        for o in report['dropped']['other']:
            lines.append(f"- {o}")

    nothing_dropped = (
        not cmds and not report['dropped']['hooks']
        and not mcp_servers and not agents
        and not report['dropped']['other']
    )
    if nothing_dropped:
        lines.append("\n_Nothing dropped._")

    out_path.write_text('\n'.join(lines) + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('plugin_dir', help='Path to plugin source directory '
                    '(contains .claude-plugin/plugin.json)')
    ap.add_argument('out_dir', help='Output directory for converted skill folders')
    ap.add_argument('--source-url', required=True)
    ap.add_argument('--commit', required=True, help='Source commit SHA (short or long)')
    args = ap.parse_args()

    report = convert_plugin(
        Path(args.plugin_dir),
        Path(args.out_dir),
        source_url=args.source_url,
        commit_sha=args.commit,
    )

    write_report_md(report, Path(args.out_dir) / 'conversion-report.md')
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
