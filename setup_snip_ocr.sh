#!/usr/bin/env bash
# One-time setup for snip_ocr.py and Label Studio on macOS (Apple Silicon).
# Safe to re-run: every step checks whether it is already done.
#
# What it does:
#   1. Python venv with requirements.txt (uv)
#   2. Ollama, installed with Homebrew and run as a login service
#   3. The glm-ocr model, patched so it stops instead of looping
#      (ollama/ollama PR #17195; the stock GGUF lacks an end-of-turn token)
#   4. A test OCR on a generated test image
#
# Two settings still have to be changed by hand; they are printed at the end.
set -euo pipefail
cd "$(dirname "$0")"

MODEL=glm-ocr
OLLAMA_API=http://127.0.0.1:11434

step() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
quiet() {
  local log
  log=$(mktemp)
  if ! "$@" >"$log" 2>&1; then
    cat "$log" >&2
    rm -f "$log"
    die "Failed: $*"
  fi
  rm -f "$log"
}

[[ "$(uname)" == Darwin ]] || die "macOS only (uses screencapture, sips, pbcopy)."
command -v brew >/dev/null || die "Homebrew is required: https://brew.sh"

step "Python environment"
command -v uv >/dev/null || brew install uv
[[ -x .venv/bin/python ]] || uv venv
uv pip install -q -r requirements.txt

step "Ollama"
command -v ollama >/dev/null || brew install ollama
brew services start ollama >/dev/null
for _ in $(seq 1 30); do
  curl -sf "$OLLAMA_API/api/version" >/dev/null && break
  sleep 1
done
curl -sf "$OLLAMA_API/api/version" >/dev/null || die "Ollama didn't start. Try: brew services restart ollama"

step "Model: $MODEL"
if ! ollama list | awk 'NR > 1 {print $1}' | grep -qx "$MODEL:latest"; then
  ollama pull "$MODEL"
fi

blob=$(ollama show "$MODEL" --modelfile | awk '/^FROM /{print $2}')
[[ -f "$blob" ]] || die "Couldn't find the model file for $MODEL."

has_eot() {
  uv run -q --no-project --with gguf python - "$1" <<'EOF'
import sys
from gguf import GGUFReader
sys.exit(0 if "tokenizer.ggml.eot_token_id" in GGUFReader(sys.argv[1]).fields else 1)
EOF
}

if has_eot "$blob"; then
  echo "Already patched."
else
  echo "Patching the model to stop at <|user|> (needs ~2.3 GB free temporarily)..."
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  quiet uvx -q --from gguf gguf-new-metadata --special-token eot '<|user|>' "$blob" "$tmp/patched.gguf"
  cat > "$tmp/Modelfile" <<EOF
FROM $tmp/patched.gguf
TEMPLATE {{ .Prompt }}
RENDERER glm-ocr
PARSER glm-ocr
PARAMETER temperature 0
EOF
  quiet ollama create "$MODEL-patched" -f "$tmp/Modelfile"
  quiet ollama rm "$MODEL"
  quiet ollama cp "$MODEL-patched" "$MODEL"
  quiet ollama rm "$MODEL-patched"
  rm -rf "$tmp"
  blob=$(ollama show "$MODEL" --modelfile | awk '/^FROM /{print $2}')
  has_eot "$blob" || die "Patch didn't take."
  echo "Patched."
fi

step "Test OCR on a synthetic image (overwrites your clipboard)"
test_png=$(mktemp -t snip_ocr_test).png
uv run -q --no-project --with pillow python - "$test_png" <<'EOF'
import sys
from PIL import Image, ImageDraw, ImageFont
font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 32)
im = Image.new("RGB", (900, 120), "white")
ImageDraw.Draw(im).text((10, 40), "The quick brown fox OCR test.", fill=(30, 30, 30), font=font)
im.save(sys.argv[1])
EOF
result=$(.venv/bin/python snip_ocr.py --file "$test_png" --no-notify 2>/dev/null) || die "Test OCR failed. Run: .venv/bin/python snip_ocr.py --file $test_png"
rm -f "$test_png"
echo "Got: $result"
[[ "$result" == *"The quick brown fox"* ]] || die "Unexpected OCR output."

cat <<'EOF'

==> Done. Two settings to change by hand:

  1. Screen Recording: System Settings > Privacy & Security > Screen Recording,
     turn on the app you run snip_ocr.py from (VS Code, Terminal, iTerm),
     then quit and reopen that app.
  2. Handoff off: System Settings > General > AirDrop & Handoff, turn off
     "Allow Handoff between this Mac and your iCloud devices".

Each session:
  ./run_label_studio.sh                    # then open http://localhost:8080
  .venv/bin/python snip_ocr.py --loop      # Enter, drag a box, paste

Never run `ollama pull glm-ocr` again: it replaces the patched model.
If that happens, re-run this script.
EOF
