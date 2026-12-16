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

mkdir -p "${CONFIG_DIR}"

# 1. Link each skill into the global discovery folders of Antigravity and other agents.
# Each folder is a real folder with one link per skill: tools like `npx skills` install into
# these folders, and a link to the whole skills/ folder would put their skills inside this repo.
link_skills_into() {
  local dir="$1" existing skill_path dest
  if [[ -L "${dir}" ]]; then
    rm -f "${dir}"
  fi
  mkdir -p "${dir}"
  for existing in "${dir}"/*; do
    if [[ -L "${existing}" && ! -e "${existing}" && "$(readlink "${existing}" || true)" == "${SKILLS_DIR}/"* ]]; then
      rm -f "${existing}"
    fi
  done
  for skill_path in "${SKILLS_DIR}"/*/; do
    skill_path="${skill_path%/}"
    dest="${dir}/$(basename "${skill_path}")"
    if [[ -e "${dest}" && ! -L "${dest}" ]]; then
      echo "Warning: skipped ${dest}: a real folder shadows this repo's skill. Move it away and re-run." >&2
      continue
    fi
    ln -sfn "${skill_path}" "${dest}"
  done
}

echo "Configuring Antigravity & global discovery directories..."
link_skills_into "${CONFIG_DIR}/skills"
link_skills_into "${HOME}/.agents/skills"
if [[ -d "${HOME}/.gemini/antigravity" ]]; then
  link_skills_into "${HOME}/.gemini/antigravity/skills"
fi

# 2. Claude Code: install this repo as the `jorge` plugin (skills become /jorge:<name>)
# Remove links an older install.sh made in ~/.claude, or every skill would show up twice.
for existing in "${HOME}/.claude/skills"/* "${HOME}/.claude/agents"/*; do
  if [[ -L "${existing}" && "$(readlink "${existing}" || true)" == "${SCRIPT_DIR}/"* ]]; then
    rm -f "${existing}"
  fi
done
if command -v claude >/dev/null 2>&1; then
  echo "Installing the jorge plugin for Claude Code..."
  if claude plugin list 2>/dev/null | grep -q "jorge@jorge-agent-skills"; then
    claude plugin update jorge@jorge-agent-skills
  else
    claude plugin install jorge --marketplace "${SCRIPT_DIR}"
  fi
else
  echo "Warning: claude CLI not found; skipped the Claude Code plugin. Install Claude Code and re-run." >&2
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
echo "Claude Code plugin:        jorge@jorge-agent-skills (skills are /jorge:<name>)"
