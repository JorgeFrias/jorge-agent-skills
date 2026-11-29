#!/usr/bin/env bash
set -euo pipefail

# Determine repository and skills paths
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_DIR="${SCRIPT_DIR}/skills"

if [[ ! -d "${SKILLS_DIR}" ]]; then
  echo "Error: skills directory not found at ${SKILLS_DIR}" >&2
  exit 1
fi

CONFIG_DIR="${HOME}/.gemini/config"
SKILLS_JSON="${CONFIG_DIR}/skills.json"
CLAUDE_SKILLS_DIR="${HOME}/.claude/skills"

mkdir -p "${CONFIG_DIR}"

# 1. Create Antigravity & open-standard global discovery symlinks
echo "Configuring Antigravity & global discovery directories..."
ln -sfn "${SKILLS_DIR}" "${CONFIG_DIR}/skills"
mkdir -p "${HOME}/.agents"
ln -sfn "${SKILLS_DIR}" "${HOME}/.agents/skills"
if [[ -d "${HOME}/.gemini/antigravity" ]]; then
  ln -sfn "${SKILLS_DIR}" "${HOME}/.gemini/antigravity/skills"
fi

# 2. Configure Claude Code personal skills (~/.claude/skills/<skill-name>)
# Keep ~/.claude/skills as a real directory and symlink individual skills to avoid
# Claude Code's directory-symlink startup validation warning and preserve other skills.
echo "Configuring Claude Code global skills directory..."
mkdir -p "${CLAUDE_SKILLS_DIR}"

# Prune dangling symlinks inside ~/.claude/skills that previously pointed into this repo
for existing in "${CLAUDE_SKILLS_DIR}"/*; do
  if [[ -L "${existing}" && ! -e "${existing}" ]]; then
    target="$(readlink "${existing}" || true)"
    if [[ "${target}" == "${SKILLS_DIR}/"* ]]; then
      rm -f "${existing}"
    fi
  fi
done

for skill_path in "${SKILLS_DIR}"/*; do
  if [[ -d "${skill_path}" ]]; then
    skill_name="$(basename "${skill_path}")"
    dest="${CLAUDE_SKILLS_DIR}/${skill_name}"
    # a real folder here is the user's own copy: ln would nest the link inside it and the old copy would win
    if [[ -e "${dest}" && ! -L "${dest}" ]]; then
      echo "Warning: skipped ${skill_name}: ${dest} is a real folder that shadows this repo's skill. Move it away and re-run." >&2
      continue
    fi
    ln -sfn "${skill_path}" "${dest}"
  fi
done

# 2b. Claude Code subagents (~/.claude/agents/<name>.md), which skills delegate to by name
AGENTS_DIR="${SCRIPT_DIR}/agents"
CLAUDE_AGENTS_DIR="${HOME}/.claude/agents"
if [[ -d "${AGENTS_DIR}" ]]; then
  echo "Configuring Claude Code subagents..."
  mkdir -p "${CLAUDE_AGENTS_DIR}"
  for existing in "${CLAUDE_AGENTS_DIR}"/*; do
    if [[ -L "${existing}" && ! -e "${existing}" && "$(readlink "${existing}" || true)" == "${AGENTS_DIR}/"* ]]; then
      rm -f "${existing}"
    fi
  done
  for agent_path in "${AGENTS_DIR}"/*.md; do
    dest="${CLAUDE_AGENTS_DIR}/$(basename "${agent_path}")"
    if [[ -e "${dest}" && ! -L "${dest}" ]]; then
      echo "Warning: skipped ${dest}: a real file shadows this repo's agent. Move it away and re-run." >&2
    elif [[ -e "${agent_path}" ]]; then
      ln -sfn "${agent_path}" "${dest}"
    fi
  done
fi

# 3. Register portable path in Antigravity ~/.gemini/config/skills.json
if [[ "${SKILLS_DIR}" == "${HOME}"* ]]; then
  PORTABLE_PATH="~${SKILLS_DIR#"${HOME}"}"
else
  PORTABLE_PATH="${SKILLS_DIR}"
fi

echo "Registering skills path in JSON config: ${PORTABLE_PATH}"

python3 - <<EOF
import json
import os
import sys

config_path = "${SKILLS_JSON}"
portable_path = "${PORTABLE_PATH}"

data = {"entries": []}
if os.path.exists(config_path) and os.path.getsize(config_path) > 0:
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"Warning: Could not parse existing skills.json ({e}). Creating new config.", file=sys.stderr)
        data = {"entries": []}

if "entries" not in data or not isinstance(data["entries"], list):
    data["entries"] = []

exists = any(
    isinstance(entry, dict) and entry.get("path") == portable_path
    for entry in data["entries"]
)

if not exists:
    data["entries"].append({"path": portable_path})
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    print(f"Added entry for {portable_path} to {config_path}")
else:
    print(f"Entry {portable_path} is already present in {config_path}")
EOF

echo "✓ Global skills configured for Antigravity and Claude Code!"
echo "Antigravity skills folder: ${CONFIG_DIR}/skills -> ${SKILLS_DIR}"
echo "Antigravity JSON config:   ${SKILLS_JSON}"
echo "Claude Code skills folder: ${CLAUDE_SKILLS_DIR}"
echo "Claude Code agents folder: ${CLAUDE_AGENTS_DIR}"
