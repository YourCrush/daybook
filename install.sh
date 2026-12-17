#!/bin/bash
# Sets up Daybook on a Mac: installs uv if needed, creates the app's private
# Python environment, downloads the speech and search models, and adds
# Daybook to your Applications folder (~/Applications).
#
# Everything stays inside this folder (.venv) and your user account: no admin
# rights, no system Python. Safe to run again; it only fills in what's missing.
#
#   ./install.sh                                  # standard install
#   ./install.sh --model cohere-transcribe-2-nano # smaller, faster speech model
#   ./install.sh --skip-model --no-app            # skip the download or the app
#   ./install.sh --local-ai gemma-4-12b           # no Claude: run the language model here too
#
# Linux works for development: run `uv sync` and `uv run daybook`.

set -euo pipefail

MODEL="cohere-transcribe-2"
SKIP_MODEL=0
NO_APP=0
LOCAL_AI=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="$2"; shift 2 ;;
    --skip-model) SKIP_MODEL=1; shift ;;
    --no-app) NO_APP=1; shift ;;
    --local-ai) LOCAL_AI="$2"; shift 2 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
step() { printf '\n\033[36m==> %s\033[0m\n' "$1"; }

if [ "$(uname -s)" != "Darwin" ]; then
  echo "This installer is for macOS. On Windows, run install.ps1. On Linux, run: uv sync && uv run daybook"
  exit 1
fi
if [ "$(uname -m)" != "arm64" ]; then
  echo "Note: this is an Intel Mac. Daybook runs, but transcription uses the CPU and is slow."
  echo "      The smaller model helps: ./install.sh --model cohere-transcribe-2-nano"
fi

# 1. uv (manages Python and the app's packages)
step "Checking for uv"
UV="$(command -v uv || true)"
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
if [ -z "$UV" ]; then
  if command -v brew >/dev/null 2>&1; then
    echo "Installing uv with Homebrew..."
    brew install uv
    UV="$(command -v uv)"
  else
    echo "Installing uv from astral.sh (the official installer)..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    UV="$HOME/.local/bin/uv"
  fi
fi
[ -x "$UV" ] || { echo "Couldn't install uv. Install it from https://docs.astral.sh/uv/ and run this again."; exit 1; }
echo "Using $UV"

# 2. Python environment (.venv in this folder)
step "Installing Daybook's Python packages (the first run downloads about 1 GB)"
"$UV" sync --frozen
PY="$ROOT/.venv/bin/python"

step "Checking the GPU"
"$PY" -c "import torch; print('GPU:', 'Apple Silicon (Metal)' if torch.backends.mps.is_available() else 'none found (transcription will use the CPU)')"

# 3. Models
if [ "$SKIP_MODEL" = 0 ]; then
  step "Downloading the speech and search models"
  "$PY" -m daybook.app --download-model "$MODEL" || { echo "Model download failed. Run this again to retry."; exit 1; }
fi

# 4. Optional: a language model to use instead of Claude
if [ -n "$LOCAL_AI" ]; then
  step "Downloading the local language model"
  "$PY" -m daybook.app --local-ai "$LOCAL_AI" || { echo "The local model didn't download. Run this again to pick up where it stopped."; exit 1; }
fi

# 5. Daybook.app in ~/Applications
if [ "$NO_APP" = 0 ]; then
  step "Adding Daybook to your Applications folder"
  APP="$HOME/Applications/Daybook.app"
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

  cat > "$APP/Contents/MacOS/Daybook" <<EOF
#!/bin/bash
# Starts Daybook from $ROOT. exec keeps this app as the "responsible" process,
# so macOS asks for microphone access on Daybook's behalf.
cd "$ROOT"
exec "$PY" -m daybook.app "\$@"
EOF
  chmod +x "$APP/Contents/MacOS/Daybook"

  cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Daybook</string>
  <key>CFBundleDisplayName</key><string>Daybook</string>
  <key>CFBundleIdentifier</key><string>local.daybook.app</string>
  <key>CFBundleExecutable</key><string>Daybook</string>
  <key>CFBundleIconFile</key><string>daybook</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$("$PY" -c 'import daybook; print(daybook.__version__)')</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Daybook records your journal entries from the microphone. Audio stays on this Mac.</string>
</dict>
</plist>
EOF

  # Icon: daybook-mac.png (1024 px) -> daybook.icns, with macOS's own tools.
  SRC="$ROOT/src/daybook/web/daybook-mac.png"
  if [ -f "$SRC" ]; then
    SET="$(mktemp -d)/daybook.iconset"
    mkdir -p "$SET"
    for s in 16 32 128 256 512; do
      sips -z $s $s "$SRC" --out "$SET/icon_${s}x${s}.png" >/dev/null
      sips -z $((s * 2)) $((s * 2)) "$SRC" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns "$SET" -o "$APP/Contents/Resources/daybook.icns"
    rm -rf "$(dirname "$SET")"
  fi
  touch "$APP"  # so Finder picks up the new icon
  echo "Added $APP. Drag it to the Dock to keep it handy."
fi

printf '\n\033[32mDaybook is ready.\033[0m\n'
echo "Open Daybook from your Applications folder, or run:  $PY -m daybook.app"
echo "The first time you record, macOS asks to let Daybook use the microphone."
echo "Your journal is kept in $HOME/Daybook"
