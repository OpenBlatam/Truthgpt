import sys
import os
import io
from pathlib import Path

# Fix Windows cp1252 encoding crash with emojis
if sys.platform == "win32":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import typer
import asyncio
from .core import setup_paths

# Ensure paths are set up before any other imports
setup_paths()

app = typer.Typer(
    name="truthgpt",
    help="🚀 TruthGPT CLI - Enterprise ML & Optimization Platform",
    add_completion=True,
    no_args_is_help=False
)

# Sub-app registration
swarm_app = typer.Typer(name="swarm", help="🐝 Multi-agent swarm orchestration commands")
app.add_typer(swarm_app)

papers_app = typer.Typer(name="papers", help="📄 SOTA research paper discovery commands")
app.add_typer(papers_app)

plugins_app = typer.Typer(name="plugins", help="🔌 Plugin management and discovery")
app.add_typer(plugins_app)

cloud_app = typer.Typer(name="cloud", help="💎 TruthGPT Cloud subscriptions, formal verification & SaaS")
app.add_typer(cloud_app)

_commands_registered = False

def register_all_commands():
    global _commands_registered
    if _commands_registered:
        return
    from .model_cmds import register_model_commands
    from .system_cmds import register_system_commands
    from .swarm_cmds import register_swarm_commands
    from .paper_cmds import register_paper_commands
    from .plugin_cmds import register_plugin_commands
    from .continuity_cmds import register_continuity_commands
    from .cloud_cmds import register_cloud_commands

    register_model_commands(app)
    register_system_commands(app)
    register_swarm_commands(swarm_app)
    register_paper_commands(papers_app)
    register_plugin_commands(plugins_app)
    register_continuity_commands(app)
    register_cloud_commands(cloud_app)
    _commands_registered = True

# Optimization: Only load command modules if calling a subcommand, requesting help, or in a test harness.
# This keeps the minimalist dashboard entry point fast while ensuring full CLI & test functionality.
_is_test_env = (
    "pytest" in sys.modules
    or "unittest" in sys.modules
    or "PYTEST_CURRENT_TEST" in os.environ
    or any("test" in arg.lower() for arg in sys.argv)
)
if len(sys.argv) > 1 or _is_test_env:
    register_all_commands()


def _find_main_entry() -> Path:
    """Locate TruthGPT's main.py entry point across editable, home, and cwd layouts."""
    raw_candidates = [
        Path(__file__).resolve().parent.parent / "main.py",
    ]
    if "TRUTHGPT_HOME" in os.environ:
        home_env = Path(os.environ["TRUTHGPT_HOME"])
        raw_candidates.extend([
            home_env / "main.py",
            home_env / "optimization_core" / "main.py",
        ])
    raw_candidates.extend([
        Path.home() / ".truthgpt" / "main.py",
        Path.home() / ".truthgpt" / "optimization_core" / "main.py",
        Path.cwd() / "main.py",
    ])

    candidates = list(dict.fromkeys(raw_candidates))
    for cand in candidates:
        if cand.exists():
            return cand

    raise SystemExit(
        "Entry point 'main.py' not found. Checked:\n  - "
        + "\n  - ".join(str(p) for p in candidates)
    )


@app.callback(invoke_without_command=True)
def main_callback(ctx: typer.Context):
    """Default callback that launches the dashboard if no command is provided."""
    if ctx.invoked_subcommand is None:
        # Load the main.py that sits next to this package by explicit path, so we
        # can never accidentally import a stray "main" module from another clone
        # on sys.path (the cause of "cannot import name 'main_loop' from 'main'").
        import importlib.util

        main_path = _find_main_entry()
        main_dir = str(main_path.resolve().parent)
        if main_dir not in sys.path:
            sys.path.insert(0, main_dir)

        spec = importlib.util.spec_from_file_location("main", main_path)
        main_mod = importlib.util.module_from_spec(spec)
        # Register before exec so intra-repo `from main import kernel` resolves here.
        sys.modules["main"] = main_mod
        spec.loader.exec_module(main_mod)

        if not hasattr(main_mod, "main_loop"):
            raise SystemExit(
                f"'main_loop' is missing from {main_path}. The loaded file may be "
                "from a different/older TruthGPT version."
            )

        try:
            asyncio.run(main_mod.main_loop())
        except KeyboardInterrupt:
            raise SystemExit(0)
        except Exception as exc:
            err_name = type(exc).__name__
            if (
                err_name == "NoConsoleScreenBufferError"
                or "ConsoleScreenBuffer" in str(exc)
                or isinstance(exc, EOFError)
            ):
                hint = (
                    main_mod._console_hint()
                    if hasattr(main_mod, "_console_hint")
                    else "TruthGPT requires an interactive terminal. Set TRUTHGPT_HEADLESS=1 for non-interactive mode."
                )
                print(hint, file=sys.stderr)
                raise SystemExit(0 if os.environ.get("TRUTHGPT_HEADLESS") == "1" else 1)
            raise

if __name__ == "__main__":
    app()
