#!/usr/bin/env bash
# ==============================================================================
# 🛠️ TruthGPT SOTA - Universal Installer for macOS and Linux
# This script installs TruthGPT and enables the 'truthgpt' and 'truth' commands globally.
# ==============================================================================

set -e

# Formatting helpers
RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m' # No Color

echo -e "\n${CYAN}${BOLD}=== Starting TruthGPT Industrial Installation (macOS & Linux) ===${NC}\n"

# 1. Detect OS & Architecture
OS="$(uname -s)"
ARCH="$(uname -m)"
echo -e "Platform detected: ${BOLD}${OS} (${ARCH})${NC}"

if [ "$OS" = "Darwin" ]; then
    for BREW_DIR in /opt/homebrew/bin /usr/local/bin; do
        if [ -d "$BREW_DIR" ] && [[ ":$PATH:" != *":$BREW_DIR:"* ]]; then
            export PATH="$BREW_DIR:$PATH"
        fi
    done
    for PY_KEG in /opt/homebrew/opt/python@3.12/libexec/bin /opt/homebrew/opt/python@3.11/libexec/bin /opt/homebrew/opt/python@3.10/libexec/bin /usr/local/opt/python@3.12/libexec/bin /usr/local/opt/python@3.11/libexec/bin; do
        if [ -d "$PY_KEG" ] && [[ ":$PATH:" != *":$PY_KEG:"* ]]; then
            export PATH="$PATH:$PY_KEG"
        fi
    done
fi

# 2. Check Python 3.10+
echo -e "Checking Python environment..."
PYTHON_BIN=""
_check_python_candidate() {
    local cand="$1"
    local max_minor="${2:-99}"
    if [ -z "$cand" ]; then
        return 1
    fi
    if [ "$OS" = "Darwin" ] && [ "$cand" = "python3" ]; then
        local resolved
        resolved="$(command -v "$cand" 2>/dev/null || true)"
        if [ "$resolved" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
            return 1
        fi
    fi
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -c "import sys, venv; v = sys.version_info; sys.exit(0 if (3, 10) <= v[:2] <= (3, $max_minor) else 1)" >/dev/null 2>&1; then
            PYTHON_BIN="$(command -v "$cand")"
            return 0
        fi
    fi
    return 1
}

# Prefer Python 3.10 - 3.13 first for ML wheel compatibility, then any >= 3.10
for cand in python3 python3.12 python3.11 python3.10 python3.13 python; do
    if _check_python_candidate "$cand" 13; then
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    for cand in python3 python python3.14; do
        if _check_python_candidate "$cand" 99; then
            break
        fi
    done
fi

if [ -z "$PYTHON_BIN" ]; then
    echo -e "${RED}✗ Error: Python 3.10 or higher (with venv support) is required.${NC}"
    if [ "$OS" = "Darwin" ]; then
        echo -e "${YELLOW}On macOS, you can install it using Homebrew:${NC}"
        echo -e "    brew install python@3.12"
    else
        echo -e "${YELLOW}On Debian/Ubuntu:${NC}"
        echo -e "    sudo apt-get update && sudo apt-get install -y python3 python3-pip python3-venv"
    fi
    exit 1
fi

PY_VER="$("$PYTHON_BIN" --version 2>&1)"
echo -e "${GREEN}✓ Python found: ${PY_VER} ($PYTHON_BIN)${NC}"

# 3. Define Installation Directory
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$( cd -P "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
else
    SCRIPT_DIR="$(pwd)"
fi

if [ -f "$SCRIPT_DIR/pyproject.toml" ] && [ -f "$SCRIPT_DIR/truth_cli.py" ] && [ -f "$SCRIPT_DIR/main.py" ]; then
    INSTALL_DIR="$SCRIPT_DIR"
    echo -e "Using current directory: ${BOLD}$INSTALL_DIR${NC}"
elif [ -f "$(pwd)/pyproject.toml" ] && [ -f "$(pwd)/truth_cli.py" ] && [ -f "$(pwd)/main.py" ]; then
    INSTALL_DIR="$(pwd)"
    echo -e "Using current working directory: ${BOLD}$INSTALL_DIR${NC}"
else
    INSTALL_DIR="$HOME/.truthgpt"
    echo -e "Installation target directory: ${BOLD}$INSTALL_DIR${NC}"
    mkdir -p "$INSTALL_DIR"

    # Download / Clone codebase
    REPO_URL="https://github.com/OpenBlatam/IA-Models-Clone.git"
    if command -v git >/dev/null 2>&1; then
        echo -e "Git detected. Syncing repository..."
        if [ -d "$INSTALL_DIR/.git" ]; then
            cd "$INSTALL_DIR" && git pull || true
        else
            git clone "$REPO_URL" "$INSTALL_DIR"
        fi
    else
        echo -e "Git not found. Downloading archive..."
        ZIP_URL="${REPO_URL%.git}/archive/refs/heads/main.zip"
        TEMP_ZIP="/tmp/truthgpt_install.zip"
        if command -v curl >/dev/null 2>&1; then
            curl -fsSL "$ZIP_URL" -o "$TEMP_ZIP"
        else
            wget -q "$ZIP_URL" -O "$TEMP_ZIP"
        fi
        unzip -q -o "$TEMP_ZIP" -d "$INSTALL_DIR"
        rm -f "$TEMP_ZIP"
    fi
fi

# Detect project root if nested (require pyproject.toml + truth_cli.py + main.py)
PROJECT_DIR=""
if [ -f "$INSTALL_DIR/pyproject.toml" ] && [ -f "$INSTALL_DIR/truth_cli.py" ] && [ -f "$INSTALL_DIR/main.py" ]; then
    PROJECT_DIR="$INSTALL_DIR"
else
    while IFS= read -r candidate_cli; do
        candidate_dir="$(dirname "$candidate_cli")"
        if [ -f "$candidate_dir/pyproject.toml" ] && [ -f "$candidate_dir/main.py" ]; then
            PROJECT_DIR="$candidate_dir"
            break
        fi
    done < <(find "$INSTALL_DIR" -maxdepth 6 -name "truth_cli.py" 2>/dev/null)
fi

if [ -z "$PROJECT_DIR" ] || [ ! -f "$PROJECT_DIR/pyproject.toml" ]; then
    echo -e "${RED}✗ Error: Could not locate TruthGPT project root (pyproject.toml + truth_cli.py + main.py) in $INSTALL_DIR.${NC}"
    exit 1
fi

cd "$PROJECT_DIR"
echo -e "${GREEN}✓ Project directory resolved: $PROJECT_DIR${NC}"

# 4. Set up Virtual Environment
VENV_DIR="$PROJECT_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
echo -e "\n${CYAN}Setting up isolated Python virtual environment...${NC}"
if [ -d "$VENV_DIR" ] && { [ ! -x "$VENV_PYTHON" ] || ! "$VENV_PYTHON" -c "import sys" >/dev/null 2>&1; }; then
    echo -e "${YELLOW}Existing virtualenv is broken; recreating...${NC}"
    rm -rf "$VENV_DIR"
fi
if [ ! -d "$VENV_DIR" ]; then
    "$PYTHON_BIN" -m venv "$VENV_DIR"
    echo -e "${GREEN}✓ Created virtualenv at: $VENV_DIR${NC}"
fi

# Always use python -m pip to avoid shebang length/space issues on macOS
"$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel >/dev/null 2>&1 || true

# 5. Install Dependencies & TruthGPT Package
echo -e "\n${CYAN}Installing TruthGPT dependencies (this may take 1-2 minutes)...${NC}"
if [ "$OS" = "Darwin" ]; then
    echo -e "Configuring Apple Silicon / macOS optimizations (Metal MPS / CPU)..."
fi

"$VENV_PYTHON" -m pip install -e .

# 6. Global Command Setup (truthgpt & truth)
echo -e "\n${CYAN}Configuring global system command...${NC}"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"

WRAPPER_SCRIPT="$BIN_DIR/truthgpt"
cat << EOF > "$WRAPPER_SCRIPT"
#!/usr/bin/env bash
export TRUTHGPT_HOME="$PROJECT_DIR"
export PYTHONPATH="$PROJECT_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$VENV_PYTHON" "$PROJECT_DIR/truth_cli.py" "\$@"
EOF
chmod +x "$WRAPPER_SCRIPT"

# Also symlink 'truth'
ln -sf "$WRAPPER_SCRIPT" "$BIN_DIR/truth"

# Link into standard writable bin directories (/opt/homebrew/bin on Apple Silicon, /usr/local/bin on Intel/Linux)
for SYS_BIN in /opt/homebrew/bin /usr/local/bin; do
    if [ -d "$SYS_BIN" ] && [ -w "$SYS_BIN" ]; then
        ln -sf "$WRAPPER_SCRIPT" "$SYS_BIN/truthgpt" 2>/dev/null || true
        ln -sf "$WRAPPER_SCRIPT" "$SYS_BIN/truth" 2>/dev/null || true
    fi
done

# 7. Add ~/.local/bin to PATH in Shell Configurations
PATH_ADDED=0
for RC in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.bash_profile"; do
    if [ -f "$RC" ] || [ "$RC" = "$HOME/.zshrc" ]; then
        touch "$RC"
        if ! grep -q '^[^#]*\.local/bin' "$RC"; then
            echo '' >> "$RC"
            echo '# TruthGPT CLI path' >> "$RC"
            echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$RC"
            PATH_ADDED=1
        fi
    fi
done

export PATH="$BIN_DIR:$PATH"

# 8. Verification
echo -e "\n${CYAN}Verifying installation...${NC}"
if "$WRAPPER_SCRIPT" --help >/dev/null; then
    echo -e "${GREEN}✓ CLI command test succeeded!${NC}"
else
    echo -e "${RED}✗ Command test failed: truthgpt --help${NC}"
    exit 1
fi

if TRUTHGPT_HEADLESS=1 "$WRAPPER_SCRIPT" >/dev/null && "$VENV_PYTHON" -c "from interface.interactive_dashboard import InteractiveDashboardApp; InteractiveDashboardApp(extended=True).get_layout()" >/dev/null; then
    echo -e "${GREEN}✓ Terminal TUI & Kernel boot test succeeded!${NC}"
else
    echo -e "${RED}✗ Terminal TUI / Kernel boot test failed.${NC}"
    exit 1
fi

echo -e "\n${GREEN}${BOLD}============================================================${NC}"
echo -e "${GREEN}${BOLD}   🎉 TruthGPT Successfully Installed!${NC}"
echo -e "${GREEN}${BOLD}============================================================${NC}\n"
echo -e "You can now use either of these commands from any terminal:"
echo -e "  ${BOLD}${CYAN}truthgpt${NC}   (or ${BOLD}${CYAN}truth${NC})"
echo -e ""
echo -e "To launch the interactive terminal dashboard:"
echo -e "  ${BOLD}truthgpt${NC}"
echo -e ""
echo -e "To view all available commands:"
echo -e "  ${BOLD}truthgpt --help${NC}"
echo -e ""
if [ "$PATH_ADDED" -eq 1 ]; then
    echo -e "${YELLOW}⚡ If your current terminal does not recognize the command immediately,${NC}"
    echo -e "${YELLOW}   run this command once or open a new terminal window:${NC}"
    echo -e "   ${BOLD}source ~/.zshrc${NC}  (or ${BOLD}source ~/.bashrc${NC})\n"
fi
