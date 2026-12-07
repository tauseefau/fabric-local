#!/usr/bin/env bash
# fabric-local installer (Linux, macOS, WSL). Run it again to update.
#   curl -fsSL https://raw.githubusercontent.com/tauseefau/fabric-local/main/install.sh | bash
# Gets the code, Microsoft's Skills for Fabric (the docs the model reads), the model, and the `fl` command.
set -euo pipefail
DIR=${FABRIC_LOCAL_HOME:-$HOME/fabric-local}
SKILLS=${FABRIC_SKILLS_HOME:-$HOME/skills-for-fabric}
OLLAMA=${OLLAMA_URL:-http://127.0.0.1:11434}
MODEL=hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M

for t in git python3 curl; do
  command -v $t >/dev/null || { echo "Please install $t first, then run this again."; exit 1; }
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or newer is needed."; exit 1; }

get() {  # clone, or update an existing clone
  if [ -d "$2/.git" ]; then git -C "$2" pull -q --ff-only; else git clone -q --depth 1 "$1" "$2"; fi
}
echo "Getting the code into $DIR"
get https://github.com/tauseefau/fabric-local.git "$DIR"
if [ -d "$HOME/.claude/plugins/cache/fabric-collection" ]; then
  echo "Using the Skills for Fabric from Claude Code's plugin cache"
else
  echo "Getting Microsoft's Skills for Fabric into $SKILLS"
  get https://github.com/microsoft/skills-for-fabric.git "$SKILLS"
fi

# DuckDB reads Excel/CSV for `fl preview`; system Python on Ubuntu refuses pip installs, so use a venv
if [ ! -x "$DIR/.venv/bin/python" ]; then
  python3 -m venv "$DIR/.venv" 2>/dev/null || { command -v uv >/dev/null && uv venv -q "$DIR/.venv"; } || true
fi
if [ -x "$DIR/.venv/bin/python" ]; then
  "$DIR/.venv/bin/python" -m pip install -q duckdb 2>/dev/null || { command -v uv >/dev/null && uv pip install -q --python "$DIR/.venv/bin/python" duckdb; } \
    || echo "Could not install duckdb: Excel/CSV preview won't work (everything else does)."
else
  echo "No Python venv (on Ubuntu: sudo apt install python3-venv, then run this again). Excel/CSV preview needs it."
fi

mkdir -p "$HOME/.local/bin"
ln -sf "$DIR/scripts/fl" "$HOME/.local/bin/fl"

if curl -sf -m 5 "$OLLAMA/api/tags" >/dev/null; then
  for m in "$MODEL" nomic-embed-text; do
    echo "Downloading $m in Ollama (about 2.5 GB the first time)"
    curl -sf "$OLLAMA/api/pull" -d "{\"model\":\"$m\",\"stream\":false}" >/dev/null
  done
else
  echo "Ollama is not running at $OLLAMA. Install it from https://ollama.com, start it, and run this again."
  exit 1
fi

echo "Indexing the Fabric docs for search: once, 10-20 minutes on a small GPU (later runs only add what changed)"
(cd "$DIR/scripts" && python3 -c "from agent import Docs; print(len(Docs('nomic-embed-text').vecs()), 'doc sections indexed')")

case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
  echo "Add ~/.local/bin to your PATH:  echo 'export PATH=\$HOME/.local/bin:\$PATH' >> ~/.bashrc && . ~/.bashrc" ;;
esac
echo
echo "Done. Try:  fl ask \"What is a Direct Lake semantic model?\""
echo "To use your Fabric workspaces: install the Azure CLI and the Fabric CLI, then az login and fab auth login."
