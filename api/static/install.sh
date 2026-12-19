#!/usr/bin/env bash
# ModelMeter tester installer (Ubuntu/Debian). No root needed.
# Usage:  curl -fsSL https://mm.vabist.com/install.sh | sh
set -eu

REPO="https://github.com/sviktor75/modelmeter"

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required: apt install curl" >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "installing uv (python tool manager, user-local)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
[ -f "$HOME/.local/bin/env" ] && . "$HOME/.local/bin/env" 2>/dev/null || true

echo "installing modelmeter..."
uv tool install --reinstall "modelmeter @ git+${REPO}#subdirectory=runner" >/dev/null

case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *)
    echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
    echo "(added ~/.local/bin to PATH in ~/.bashrc)"
    ;;
esac

modelmeter --version
cat <<'DONE'

modelmeter installed. If your current terminal says 'command not found':
  source ~/.profile      (or just open a new terminal)

Next steps:
  modelmeter detect
  modelmeter doctor --endpoint http://127.0.0.1:8080/v1   # your already-running model
  modelmeter init-config --endpoint http://127.0.0.1:8080/v1 -o my-model.yaml
  modelmeter run --config my-model.yaml
  modelmeter push results/<file>.json   # url/key: ~/.config/modelmeter/config.toml
                                        # or --url https://mm.vabist.com --key <key>
DONE
