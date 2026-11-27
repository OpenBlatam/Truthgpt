"""
Unit tests for TruthGPT CLI/TUI launchers, macOS installation packaging,
and cross-platform entry-point resolution.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class TestTruthCLILauncher:
    """Verify truthgpt / truth entry point and main_callback resolution."""

    def test_help_does_not_create_persistence_log_in_cwd(self, tmp_path, monkeypatch):
        """Running `truthgpt --help` from any dir must succeed cleanly without side effects."""
        monkeypatch.chdir(tmp_path)
        from truth_cli import app

        runner = CliRunner()
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "TruthGPT CLI" in result.output
        assert not (tmp_path / "persistence.log").exists()

    def test_no_args_invokes_main_loop(self, monkeypatch):
        """Running `truthgpt` with no subcommand must locate main.py and run main_loop."""
        import truth_cli

        called = {"count": 0}

        async def fake_main_loop():
            called["count"] += 1

        fake_main_mod = MagicMock()
        fake_main_mod.main_loop = fake_main_loop

        fake_spec = MagicMock()
        fake_spec.loader = MagicMock()

        def fake_exec(mod):
            mod.main_loop = fake_main_loop

        fake_spec.loader.exec_module.side_effect = fake_exec

        orig_main = sys.modules.get("main")
        runner = CliRunner()
        try:
            with (
                patch("importlib.util.spec_from_file_location", return_value=fake_spec),
                patch("importlib.util.module_from_spec", return_value=fake_main_mod),
            ):
                result = runner.invoke(truth_cli.app, [])
        finally:
            if orig_main is None:
                sys.modules.pop("main", None)
            else:
                sys.modules["main"] = orig_main

        assert result.exit_code == 0, result.output
        assert called["count"] == 1

    def test_no_args_headless_subprocess_from_temp_dir(self, tmp_path):
        """End-to-end headless launch of truth_cli.py from an outside directory."""
        env = os.environ.copy()
        env["TRUTHGPT_HEADLESS"] = "1"
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "truth_cli.py")],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "Headless Non-Interactive Mode" in proc.stdout

    def test_find_main_entry_prefers_truthgpt_home_over_unrelated_cwd(self, tmp_path, monkeypatch):
        """A stray main.py in CWD must not shadow TRUTHGPT_HOME when package parent lacks main.py."""
        import truth_cli

        stray_cwd = tmp_path / "other_project"
        stray_cwd.mkdir()
        (stray_cwd / "main.py").write_text("# unrelated app\n", encoding="utf-8")

        home_repo = tmp_path / "installed_truthgpt"
        home_repo.mkdir()
        (home_repo / "main.py").write_text("async def main_loop(): pass\n", encoding="utf-8")

        fake_pkg_init = tmp_path / "site-packages" / "truth_cli" / "__init__.py"
        fake_pkg_init.parent.mkdir(parents=True)
        fake_pkg_init.write_text("", encoding="utf-8")

        monkeypatch.chdir(stray_cwd)
        monkeypatch.setenv("TRUTHGPT_HOME", str(home_repo))
        monkeypatch.setattr(truth_cli, "__file__", str(fake_pkg_init))

        resolved = truth_cli._find_main_entry()
        assert resolved == home_repo / "main.py"

    def test_console_hint_is_platform_aware(self, monkeypatch):
        """macOS users should get macOS Terminal/iTerm2 guidance, not Windows cmd.exe."""
        import main

        monkeypatch.setattr(main.sys, "platform", "darwin")
        hint = main._console_hint()
        assert "macOS Terminal" in hint
        assert "PowerShell" not in hint


class TestDashboardUI:
    """Verify TUI dashboard builds cleanly across themes and macOS terminal dimensions."""

    @pytest.mark.parametrize("theme", ["claude", "industrial"])
    @pytest.mark.parametrize("dims", [(80, 24), (120, 40), (50, 15)])
    def test_dashboard_layout_and_render(self, theme, dims, monkeypatch):
        from interface.config import USER_PREFS
        from interface.interactive_dashboard import InteractiveDashboardApp

        monkeypatch.setitem(USER_PREFS, "theme", theme)
        app = InteractiveDashboardApp(extended=True)
        monkeypatch.setattr(app, "get_terminal_dims", staticmethod(lambda: dims))

        layout = app.get_layout()
        rendered = app.render_rich_content()
        footer = app._get_footer_text()

        assert layout is not None
        assert rendered is not None
        assert len(footer) > 0


class TestPyprojectAndMacInstallers:
    """Verify packaging metadata and shell scripts work cleanly on macOS."""

    def test_pyproject_macos_markers_and_required_runtime_deps(self):
        from packaging.requirements import Requirement

        data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        deps = data["project"]["dependencies"]

        mac_arm_env = {"sys_platform": "darwin", "platform_machine": "arm64"}
        mac_x86_env = {"sys_platform": "darwin", "platform_machine": "x86_64"}

        # CUDA-only / Linux-only deps must evaluate to False on both Apple Silicon and Intel Mac
        for pkg_prefix in ("bitsandbytes", "xformers", "flash-attn"):
            matching = [Requirement(d) for d in deps if d.startswith(pkg_prefix)]
            assert matching, f"Expected dependency {pkg_prefix} in pyproject.toml"
            for req in matching:
                assert req.marker is not None, f"{req} must have a platform marker"
                assert not req.marker.evaluate(mac_arm_env), f"{req} must not install on macOS arm64"
                assert not req.marker.evaluate(mac_x86_env), f"{req} must not install on macOS x86_64"

        # Runtime deps required by truthgpt TUI and CLI startup
        dep_names = {Requirement(d).name.lower() for d in deps}
        for required in ("torch", "typer", "rich", "loguru", "prompt-toolkit", "tenacity", "certifi", "httpx", "psutil"):
            assert required in dep_names, f"Missing required runtime dependency: {required}"

        scripts = data["project"]["scripts"]
        assert scripts["truthgpt"] == "truth_cli:app"
        assert scripts["truth"] == "truth_cli:app"

        pkg_dir = data["tool"]["setuptools"]["package-dir"]
        assert pkg_dir["optimization_core"] == "."

    def test_editable_metadata_builds_without_untracked_optimization_core_subdir(self, tmp_path):
        """Fresh git clones have no ./optimization_core/ subdir; editable metadata must still build."""
        from setuptools import build_meta

        clone_dir = tmp_path / "fresh_clone"
        clone_dir.mkdir()
        for fname in ("pyproject.toml", "__init__.py", "README.md"):
            src = PROJECT_ROOT / fname
            if src.exists():
                shutil.copy2(src, clone_dir / fname)
        for pkg_name in ("truth_cli", "truthgpt_cloud"):
            (clone_dir / pkg_name).mkdir()
            (clone_dir / pkg_name / "__init__.py").write_text("", encoding="utf-8")

        out_dir = tmp_path / "meta"
        out_dir.mkdir()
        orig_cwd = os.getcwd()
        try:
            os.chdir(clone_dir)
            dist_info = build_meta.prepare_metadata_for_build_editable(str(out_dir))
        finally:
            os.chdir(orig_cwd)

        assert dist_info.endswith(".dist-info")
        assert (out_dir / dist_info).is_dir()

    @pytest.mark.parametrize(
        "script_name",
        ["install.sh", "install_truth.sh", "setup_dev.sh", "quick_install.sh", "truth", "truthgpt"],
    )
    def test_unix_scripts_have_lf_line_endings_and_valid_syntax(self, script_name):
        path = PROJECT_ROOT / script_name
        raw = path.read_bytes()
        assert b"\r" not in raw, f"{script_name} contains CR (\\r) bytes which break bash on macOS"
        assert raw.startswith(b"#!/"), f"{script_name} is missing a shebang"

        bash_candidates = [
            Path(r"C:\Program Files\Git\bin\bash.exe"),
            Path("/bin/bash"),
            Path("/usr/bin/bash"),
        ]
        bash_bin = next((p for p in bash_candidates if p.exists()), None)
        if bash_bin is None:
            found = shutil.which("bash")
            if found and "system32" not in found.lower():
                bash_bin = Path(found)
        if bash_bin is not None:
            proc = subprocess.run([str(bash_bin), "-n", str(path)], capture_output=True, text=True)
            assert proc.returncode == 0, f"bash -n failed for {script_name}: {proc.stderr}"

    def test_installers_export_truthgpt_home_and_use_python_m_pip(self):
        install_truth = (PROJECT_ROOT / "install_truth.sh").read_text(encoding="utf-8")
        setup_dev = (PROJECT_ROOT / "setup_dev.sh").read_text(encoding="utf-8")
        launcher = (PROJECT_ROOT / "truthgpt").read_text(encoding="utf-8")

        assert '"$VENV_PYTHON" -m pip install -e .' in install_truth
        assert '"$VENV_PYTHON" -m pip install -e .' in setup_dev
        assert 'export TRUTHGPT_HOME=' in install_truth
        assert 'export TRUTHGPT_HOME=' in setup_dev
        assert 'export TRUTHGPT_HOME=' in launcher
        assert 'TRUTHGPT_HEADLESS=1' in install_truth
        assert 'TRUTHGPT_HEADLESS=1' in setup_dev
