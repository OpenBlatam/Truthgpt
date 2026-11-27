"""
🚀 TruthGPT Command Center — Modular Orchestrator
System 6.0 Object-Oriented Architecture
"""
import sys
import asyncio

# Fix Windows emoji encoding issues
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

# Ensure paths are ready before loading the kernel
from pathlib import Path
current_dir = Path(__file__).resolve().parent
_cur_str = str(current_dir)
if not sys.path or sys.path[0] != _cur_str:
    if _cur_str in sys.path:
        sys.path.remove(_cur_str)
    sys.path.insert(0, _cur_str)

from core.kernel.truthgpt_kernel import TruthGPTKernel

import os

kernel = TruthGPTKernel()

async def main_loop():
    # Initialize OpenAI Codex integration if flag is present
    if "--codex" in sys.argv or os.environ.get("TRUTHGPT_USE_CODEX") == "1":
        os.environ["TRUTHGPT_USE_CODEX"] = "1"
        try:
            from agents.framework.engines.engine_registry import EngineRegistry
            from agents.framework.engines.engine_providers import CodexProvider
            EngineRegistry().register("codex", CodexProvider)
            EngineRegistry().register("openai_codex", CodexProvider)
            print("[INFO] OpenAI Codex Orchestration Engine Activated.")
        except Exception:
            pass

    # 1. Boot Kernel 2.0
    await kernel.start()
    
    try:
        if os.environ.get("TRUTHGPT_HEADLESS") == "1" or "--headless" in sys.argv:
            print("\n[INFO] Running TruthGPT Kernel in Headless Non-Interactive Mode.")
            await asyncio.sleep(0.5)
        else:
            # 2. Launch the TUI Dashboard
            import main_legacy
            await main_legacy.main_loop()
    except asyncio.CancelledError:
        pass
    finally:
        # 3. Shutdown Kernel 2.0 gracefully
        await kernel.stop()

def _console_hint() -> str:
    if sys.platform == "win32":
        shell_hint = "Run it directly in a Windows console — PowerShell or cmd.exe:\n\n    truthgpt\n"
    elif sys.platform == "darwin":
        shell_hint = "Run it directly in macOS Terminal or iTerm2:\n\n    truthgpt\n"
    else:
        shell_hint = "Run it directly in an interactive terminal:\n\n    truthgpt\n"
    return (
        "\nTruthGPT needs a real interactive terminal (the TUI uses prompt_toolkit).\n"
        + shell_hint
        + "\nDo NOT run it through a pipe, redirected stdin, or a non-TTY\n"
        "environment (e.g. `truthgpt | tee`, or from a CI/agent shell).\n"
        "Or set TRUTHGPT_HEADLESS=1 to run in non-interactive background mode.\n"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as e:
        # prompt_toolkit raises NoConsoleScreenBufferError when there is no real
        # Windows console. Surface a clear, actionable hint instead of a traceback.
        if type(e).__name__ == "NoConsoleScreenBufferError" or "ConsoleScreenBuffer" in str(e):
            if os.environ.get("TRUTHGPT_HEADLESS") == "1" or "--headless" in sys.argv or not sys.stdin.isatty():
                print(_console_hint(), file=sys.stderr)
            else:
                print(_console_hint(), file=sys.stderr)
            sys.exit(0 if os.environ.get("TRUTHGPT_HEADLESS") == "1" or "--headless" in sys.argv else 1)
        from loguru import logger
        logger.error(f"Critical Kernel Error: {e}")
        sys.exit(1)

