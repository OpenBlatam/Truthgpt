#!/usr/bin/env bash
# Development setup script for optimization_core (macOS & Linux)

set -e

SCRIPT_DIR="$( cd -P "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$SCRIPT_DIR"

echo "🚀 Setting up TruthGPT Optimization Core..."

OS="$(uname -s)"
if [ "$OS" = "Darwin" ]; then
    for BREW_DIR in /opt/homebrew/bin /usr/local/bin; do
        if [ -d "$BREW_DIR" ] && [[ ":$PATH:" != *":$BREW_DIR:"* ]]; then
            export PATH="$BREW_DIR:$PATH"
        fi
    done
fi

# Select Python 3.10+ (prefer 3.10-3.13 for ML wheel compatibility)
PYTHON_BIN=""
for cand in python3 python3.12 python3.11 python3.10 python3.13 python; do
    if [ "$OS" = "Darwin" ] && [ "$cand" = "python3" ]; then
        resolved="$(command -v "$cand" 2>/dev/null || true)"
        if [ "$resolved" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
            continue
        fi
    fi
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -c "import sys, venv; v = sys.version_info; sys.exit(0 if (3, 10) <= v[:2] <= (3, 13) else 1)" >/dev/null 2>&1; then
            PYTHON_BIN="$(command -v "$cand")"
            break
        fi
    fi
done
if [ -z "$PYTHON_BIN" ]; then
    for cand in python3 python python3.14; do
        if command -v "$cand" >/dev/null 2>&1; then
            if "$cand" -c "import sys, venv; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
                PYTHON_BIN="$(command -v "$cand")"
                break
            fi
        fi
    done
fi

if [ -z "$PYTHON_BIN" ]; then
    echo "❌ Error: Python 3.10+ with venv support is required."
    if [ "$OS" = "Darwin" ]; then
        echo "   Install via Homebrew: brew install python@3.12"
    fi
    exit 1
fi

python_version="$("$PYTHON_BIN" --version 2>&1)"
echo "Python version: $python_version ($PYTHON_BIN)"

# Create virtual environment if it doesn't exist or is broken
VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
if [ -d "$VENV_DIR" ] && { [ ! -x "$VENV_PYTHON" ] || ! "$VENV_PYTHON" -c "import sys" >/dev/null 2>&1; }; then
    echo "⚠️  Existing .venv is broken; recreating..."
    rm -rf "$VENV_DIR"
fi
if [ ! -d "$VENV_DIR" ]; then
    echo "📦 Creating virtual environment..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

echo "✅ Virtual environment ready: $VENV_DIR"

# Upgrade pip via python -m pip (safe for paths with spaces on macOS)
echo "📦 Upgrading pip..."
"$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel

# Install TruthGPT in editable mode with all macOS/Linux compatible runtime dependencies
echo "📦 Installing TruthGPT package and dependencies (editable mode)..."
if [ "$OS" = "Darwin" ]; then
    echo "🍎 macOS detected - installing Apple Silicon/MPS compatible packages..."
fi
"$VENV_PYTHON" -m pip install -e .

# Create global wrapper script so 'truthgpt' and 'truth' work in any terminal
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"
cat << EOF > "$BIN_DIR/truthgpt"
#!/usr/bin/env bash
export TRUTHGPT_HOME="$SCRIPT_DIR"
export PYTHONPATH="$SCRIPT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$VENV_PYTHON" "$SCRIPT_DIR/truth_cli.py" "\$@"
EOF
chmod +x "$BIN_DIR/truthgpt"
ln -sf "$BIN_DIR/truthgpt" "$BIN_DIR/truth"

for SYS_BIN in /opt/homebrew/bin /usr/local/bin; do
    if [ -d "$SYS_BIN" ] && [ -w "$SYS_BIN" ]; then
        ln -sf "$BIN_DIR/truthgpt" "$SYS_BIN/truthgpt" 2>/dev/null || true
        ln -sf "$BIN_DIR/truthgpt" "$SYS_BIN/truth" 2>/dev/null || true
    fi
done

# Ensure ~/.local/bin is in PATH for zsh / bash
for RC in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile"; do
    if [ -f "$RC" ] || [ "$RC" = "$HOME/.zshrc" ]; then
        touch "$RC"
        if ! grep -q '^[^#]*\.local/bin' "$RC"; then
            echo '' >> "$RC"
            echo '# TruthGPT CLI path' >> "$RC"
            echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$RC"
        fi
    fi
done

export PATH="$BIN_DIR:$PATH"

# Validate installation
echo "🧪 Validating installation..."
"$VENV_PYTHON" -c "import torch; print(f'PyTorch: {torch.__version__}')"
"$VENV_PYTHON" -c "import transformers; print(f'Transformers: {transformers.__version__}')"
"$BIN_DIR/truthgpt" --help >/dev/null
TRUTHGPT_HEADLESS=1 "$BIN_DIR/truthgpt" >/dev/null
"$VENV_PYTHON" -c "from interface.interactive_dashboard import InteractiveDashboardApp; InteractiveDashboardApp(extended=True).get_layout()" >/dev/null

# Validate config
if [ -f "validate_config.py" ] && [ -f "configs/llm_default.yaml" ]; then
    echo "✅ Validating configuration..."
    "$VENV_PYTHON" validate_config.py configs/llm_default.yaml
fi

echo ""
echo "✅ Setup complete!"
echo "🚀 You can now run 'truthgpt' or 'truth' directly!"
echo "📖 Run 'make help' to see available commands"
