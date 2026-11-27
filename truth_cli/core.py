import os
import sys
from pathlib import Path
_console = None

def get_console():
    global _console
    if _console is None:
        from rich.console import Console
        _console = Console()
    return _console

class LazyConsole:
    def __getattr__(self, name):
        return getattr(get_console(), name)
    def __repr__(self):
        return repr(get_console())
    def __enter__(self):
        return get_console().__enter__()
    def __exit__(self, exc_type, exc_val, exc_tb):
        return get_console().__exit__(exc_type, exc_val, exc_tb)

console = LazyConsole()

def _fix_param(val, default_val):
    """Helper to unwrap Typer OptionInfo if called directly."""
    if hasattr(val, "default"):
        return val.default
    return val if val is not None else default_val

def safe_int(val, default=10):
    """Aggressively convert to int to fix slicing errors."""
    try:
        if hasattr(val, "default"):
            return int(val.default)
        return int(val)
    except:
        return default

def _resolve_project_dir() -> Path:
    """Resolve the TruthGPT project root across editable, wrapper, and site-packages installs."""
    package_parent = Path(__file__).resolve().parent.parent
    candidates = [package_parent]

    env_home = os.environ.get("TRUTHGPT_HOME")
    if env_home:
        home_path = Path(env_home)
        candidates.extend([home_path, home_path / "optimization_core"])

    default_home = Path.home() / ".truthgpt"
    candidates.extend([default_home, default_home / "optimization_core"])
    candidates.append(Path.cwd())

    for cand in candidates:
        if (cand / "main.py").exists() and (cand / "interface").is_dir():
            return cand.resolve()

    return package_parent.resolve()


def get_root_dirs():
    CURRENT_DIR = _resolve_project_dir()
    ROOT_DIR = CURRENT_DIR.parent
    return ROOT_DIR, CURRENT_DIR


def setup_paths():
    ROOT_DIR, CURRENT_DIR = get_root_dirs()
    # Prioritize the local package directories over the current working directory
    if str(CURRENT_DIR) not in sys.path:
        sys.path.insert(0, str(CURRENT_DIR))
    if str(ROOT_DIR) not in sys.path:
        sys.path.append(str(ROOT_DIR))

    # Ensure `optimization_core.*` imports resolve even when installed in a
    # directory not named `optimization_core` (e.g. ~/.truthgpt) or when a
    # local runtime `./optimization_core/` folder shadows the package root.
    root_init = CURRENT_DIR / "__init__.py"
    existing = sys.modules.get("optimization_core")
    if root_init.exists() and (existing is None or getattr(existing, "__file__", None) is None):
        import importlib.util

        spec = importlib.util.spec_from_file_location("optimization_core", root_init)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules["optimization_core"] = mod
            spec.loader.exec_module(mod)
            # Keep CURRENT_DIR first on sys.path after __init__.py executes
            if sys.path[0] != str(CURRENT_DIR):
                if str(CURRENT_DIR) in sys.path:
                    sys.path.remove(str(CURRENT_DIR))
                sys.path.insert(0, str(CURRENT_DIR))
