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

# 1. Create global discovery symlinks so Antigravity UI slash commands auto-detect skills immediately
echo "Configuring global discovery directories..."
ln -sfn "${SKILLS_DIR}" "${CONFIG_DIR}/skills"
mkdir -p "${HOME}/.agents"
ln -sfn "${SKILLS_DIR}" "${HOME}/.agents/skills"
if [[ -d "${HOME}/.gemini/antigravity" ]]; then
  ln -sfn "${SKILLS_DIR}" "${HOME}/.gemini/antigravity/skills"
fi

# 2. Determine portable path (prefer ~/ relative if inside $HOME)
if [[ "${SKILLS_DIR}" == "${HOME}"* ]]; then
  PORTABLE_PATH="~${SKILLS_DIR#"${HOME}"}"
else
  PORTABLE_PATH="${SKILLS_DIR}"
fi

echo "Registering skills path in JSON config: ${PORTABLE_PATH}"

# Use Python to safely inspect and update skills.json without clobbering existing configuration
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

# Check if path already registered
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

echo "✓ Antigravity global skills successfully configured!"
echo "Global skills folder: ${CONFIG_DIR}/skills -> ${SKILLS_DIR}"
echo "Global configuration file: ${SKILLS_JSON}"
