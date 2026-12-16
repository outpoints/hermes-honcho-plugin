#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
hermes_python="${HERMES_PYTHON:-}"

cd "$project_dir"

node --check desktop/plugin.js
node --check dashboard/dist/index.js
node --test tests/*.test.mjs

if [[ -z "$hermes_python" ]] && command -v hermes >/dev/null 2>&1; then
  # Managed installs compose dependency layers at launch. A bare Python (even
  # an old venv still on disk) does not carry that environment.
  if hermes --print-runtime-command >/dev/null 2>&1; then
    exec hermes --run-module unittest discover -s tests -p 'test_*.py' -v
  fi
  # The desktop app's bundled payload. Its launcher's --run-module skips
  # hermes_bootstrap, which adds the plugin dependency layers (honcho-ai), so
  # run the payload's Python the way the launcher does, plus the bootstrap.
  launcher="$(command -v hermes)"
  while [[ -L "$launcher" ]]; do
    target="$(readlink "$launcher")"
    case "$target" in
      /*) launcher="$target" ;;
      *) launcher="$(dirname "$launcher")/$target" ;;
    esac
  done
  payload="$(cd "$(dirname "$launcher")/.." && pwd)"
  store_python=("$payload"/tools/python-*/bin/python3)
  site_packages=("$payload"/venv/lib/python3.*/site-packages)
  if [[ -f "$payload/manifest.json" && -d "$payload/hermes-agent" && -x "${store_python[0]}" && -d "${site_packages[0]}" ]]; then
    unset PYTHONHOME
    export PYTHONPATH="$payload/hermes-agent:${site_packages[0]}" HERMES_SITE="${site_packages[0]}"
    exec "${store_python[0]}" -P -c "import os, runpy, site; site.addsitedir(os.environ['HERMES_SITE']); import hermes_bootstrap; runpy.run_module('unittest', run_name='__main__', alter_sys=True)" discover -s tests -p 'test_*.py' -v
  fi
  hermes_python="$(dirname "$launcher")/python"
fi
if [[ -z "$hermes_python" ]]; then
  hermes_python="$(command -v python3)"
fi

if [[ ! -x "$hermes_python" ]]; then
  printf '%s\n' 'Set HERMES_PYTHON to the Python executable that runs Hermes.' >&2
  exit 1
fi

"$hermes_python" -m unittest discover -s tests -p 'test_*.py' -v
