#!/usr/bin/env python3
"""Fetch a Claude Code plugin from GitHub.

Accepts a GitHub URL pointing at:
  - a single plugin directory (contains .claude-plugin/plugin.json), or
  - a marketplace directory (subdirs each containing .claude-plugin/plugin.json), or
  - a repo root (search for plugins under common paths).

Performs a shallow sparse-checkout to keep transfer minimal. Outputs a JSON
document on stdout describing what was found; logs progress on stderr.

Usage:
    python -m scripts.fetch_plugin <github-url> <dest-dir>
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


GITHUB_URL_RE = re.compile(
    r'^https?://github\.com/'
    r'(?P<owner>[^/]+)/'
    r'(?P<repo>[^/]+?)(?:\.git)?'
    r'(?:/tree/(?P<branch>[^/]+)(?:/(?P<path>.+?))?)?'
    r'/?$'
)


def log(*args, **kwargs):
    print(*args, file=sys.stderr, **kwargs)


def parse_github_url(url):
    m = GITHUB_URL_RE.match(url.strip())
    if not m:
        raise ValueError(
            f"Not a recognised GitHub URL: {url!r}. "
            "Expected something like https://github.com/owner/repo[/tree/branch[/path]]"
        )
    return {
        'owner': m.group('owner'),
        'repo': m.group('repo'),
        'branch': m.group('branch') or 'main',
        'path': m.group('path') or '',
    }


def run(cmd, **kwargs):
    """Run a subprocess, capture output, raise with useful detail on failure."""
    log(f"  $ {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed (exit {result.returncode}): {' '.join(cmd)}\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )
    return result


def clone(info, dest):
    """Shallow sparse clone of the requested branch + path."""
    clone_url = f"https://github.com/{info['owner']}/{info['repo']}.git"
    dest = Path(dest)

    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Try the requested branch first; fall back to default if not 'main'.
    try:
        run(['git', 'clone', '--depth', '1', '--filter=blob:none', '--sparse',
             '--branch', info['branch'], clone_url, str(dest)])
    except RuntimeError as e:
        if info['branch'] == 'main':
            # Try master as a common fallback
            log("  main branch not found, trying master...")
            run(['git', 'clone', '--depth', '1', '--filter=blob:none', '--sparse',
                 '--branch', 'master', clone_url, str(dest)])
            info['branch'] = 'master'
        else:
            raise

    if info['path']:
        run(['git', '-C', str(dest), 'sparse-checkout', 'set', info['path']])

    sha = run(['git', '-C', str(dest), 'rev-parse', 'HEAD']).stdout.strip()
    return sha


def discover_plugins(root_dir):
    """Find directories containing .claude-plugin/plugin.json under root_dir.

    Searches up to 3 levels deep. Returns a list of plugin directory paths.
    """
    root = Path(root_dir)
    plugins = []

    # The root itself
    if (root / '.claude-plugin' / 'plugin.json').exists():
        return [root]

    # Walk up to 3 levels
    for depth in range(1, 4):
        pattern = '/'.join(['*'] * depth) + '/.claude-plugin/plugin.json'
        for manifest in root.glob(pattern):
            plugin_dir = manifest.parent.parent
            if plugin_dir not in plugins:
                plugins.append(plugin_dir)

    return sorted(plugins)


def read_plugin_manifest(plugin_dir):
    manifest_path = Path(plugin_dir) / '.claude-plugin' / 'plugin.json'
    try:
        return json.loads(manifest_path.read_text())
    except Exception as e:
        return {'_error': f"could not parse: {e}"}


def summarise_plugin(plugin_dir):
    """Build a dict describing one plugin's contents."""
    plugin_dir = Path(plugin_dir)
    manifest = read_plugin_manifest(plugin_dir)

    skills_dir = plugin_dir / 'skills'
    skills = []
    if skills_dir.exists():
        for d in sorted(skills_dir.iterdir()):
            if d.is_dir() and (d / 'SKILL.md').exists():
                skills.append(d.name)

    commands_dir = plugin_dir / 'commands'
    commands = []
    if commands_dir.exists():
        for f in sorted(commands_dir.glob('*.md')):
            commands.append(f.stem)

    hooks = []
    hooks_file = plugin_dir / 'hooks' / 'hooks.json'
    if hooks_file.exists():
        try:
            hook_data = json.loads(hooks_file.read_text())
            if isinstance(hook_data, list):
                hooks = hook_data
        except Exception:
            pass

    return {
        'plugin_dir': str(plugin_dir),
        'manifest': manifest,
        'skills': skills,
        'commands': commands,
        'hooks_count': len(hooks),
    }


def main():
    if len(sys.argv) != 3:
        print("Usage: python -m scripts.fetch_plugin <github-url> <dest-dir>",
              file=sys.stderr)
        sys.exit(1)

    url = sys.argv[1]
    dest = sys.argv[2]

    log(f"Parsing URL: {url}")
    info = parse_github_url(url)
    log(f"  owner={info['owner']} repo={info['repo']} "
        f"branch={info['branch']} path={info['path'] or '(root)'}")

    log(f"Cloning into {dest}...")
    clone_root = Path(dest) / info['repo']
    sha = clone(info, clone_root)
    log(f"  HEAD = {sha}")

    # Where to look for plugins: at the requested path, or repo root
    search_root = clone_root / info['path'] if info['path'] else clone_root

    log(f"Discovering plugins under {search_root}...")
    plugin_dirs = discover_plugins(search_root)
    log(f"  found {len(plugin_dirs)} plugin(s)")

    result = {
        'source_url': url,
        'commit_sha': sha[:7],
        'full_commit_sha': sha,
        'branch': info['branch'],
        'owner': info['owner'],
        'repo': info['repo'],
        'path': info['path'],
        'clone_root': str(clone_root),
        'plugins': [summarise_plugin(d) for d in plugin_dirs],
    }

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
