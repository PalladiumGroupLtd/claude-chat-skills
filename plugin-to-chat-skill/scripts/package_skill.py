#!/usr/bin/env python3
"""Package a skill folder into a .skill file (zip).

Adapted from chat-skill-creator/scripts/package_skill.py. The validator
itself is imported from chat-skill-creator at runtime — this skill
depends on chat-skill-creator being installed alongside it.
"""

import fnmatch
import importlib.util
import sys
import zipfile
from pathlib import Path

# chat-skill-creator is a sibling skill the user must have installed. Look in
# the standard chat-sandbox skill mount points; fail loud if it isn't there.
_VALIDATOR_CANDIDATES = [
    Path("/mnt/skills/user/chat-skill-creator/scripts/quick_validate.py"),
    Path("/mnt/skills/public/chat-skill-creator/scripts/quick_validate.py"),
]


def _load_validator():
    for path in _VALIDATOR_CANDIDATES:
        if path.is_file():
            spec = importlib.util.spec_from_file_location(
                "chat_skill_creator_quick_validate", path
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module.validate_skill
    looked_at = "\n  ".join(str(p) for p in _VALIDATOR_CANDIDATES)
    raise ImportError(
        "plugin-to-chat-skill requires the chat-skill-creator skill "
        "to be installed (it provides the validator). Could not find "
        "quick_validate.py at any of:\n  " + looked_at + "\n"
        "Install chat-skill-creator first via "
        "claude.ai → Settings → Capabilities → Skills → Upload."
    )


validate_skill = _load_validator()

EXCLUDE_DIRS = {"__pycache__", "node_modules"}
EXCLUDE_GLOBS = {"*.pyc"}
EXCLUDE_FILES = {".DS_Store"}
ROOT_EXCLUDE_DIRS = {"evals"}


def should_exclude(rel_path: Path) -> bool:
    parts = rel_path.parts
    if any(part in EXCLUDE_DIRS for part in parts):
        return True
    if len(parts) > 1 and parts[1] in ROOT_EXCLUDE_DIRS:
        return True
    name = rel_path.name
    if name in EXCLUDE_FILES:
        return True
    return any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_GLOBS)


def package_skill(skill_path, output_dir=None):
    skill_path = Path(skill_path).resolve()

    if not skill_path.exists():
        print(f"Error: skill folder not found: {skill_path}", file=sys.stderr)
        return None
    if not skill_path.is_dir():
        print(f"Error: path is not a directory: {skill_path}", file=sys.stderr)
        return None
    if not (skill_path / "SKILL.md").exists():
        print(f"Error: SKILL.md not found in {skill_path}", file=sys.stderr)
        return None

    print(f"Validating {skill_path.name}...", file=sys.stderr)
    valid, message = validate_skill(skill_path)
    if not valid:
        print(f"Validation failed: {message}", file=sys.stderr)
        return None
    print(f"  {message}", file=sys.stderr)

    skill_name = skill_path.name
    output_path = Path(output_dir).resolve() if output_dir else Path.cwd()
    output_path.mkdir(parents=True, exist_ok=True)
    skill_filename = output_path / f"{skill_name}.skill"

    try:
        with zipfile.ZipFile(skill_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for file_path in skill_path.rglob('*'):
                if not file_path.is_file():
                    continue
                arcname = file_path.relative_to(skill_path.parent)
                if should_exclude(arcname):
                    continue
                zipf.write(file_path, arcname)
        print(f"Packaged: {skill_filename}", file=sys.stderr)
        # Stdout = the path, so callers can capture it
        print(skill_filename)
        return skill_filename
    except Exception as e:
        print(f"Error creating .skill file: {e}", file=sys.stderr)
        return None


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m scripts.package_skill <skill-folder> [output-dir]",
              file=sys.stderr)
        sys.exit(1)
    skill_path = sys.argv[1]
    output_dir = sys.argv[2] if len(sys.argv) > 2 else None
    result = package_skill(skill_path, output_dir)
    sys.exit(0 if result else 1)


if __name__ == "__main__":
    main()
