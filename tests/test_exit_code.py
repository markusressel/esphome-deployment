import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from esphome_deployment.cli import cli, signal_handler
from esphome_deployment.deployment.deployment_manager import DeploymentManager
from tests import TestBase


class ExitCodeTest(TestBase):
    """The exit code tells scripts whether something failed. Doesn't run ESPHome."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        for name in ("bedroom", "kitchen"):
            (self.root / f"{name}.yaml").write_text(f"esphome:\n  name: {name}\n")

    def _run(self, *args: str, failing: str | None = None) -> tuple[int, list[str]]:
        """Runs a command and returns its exit code and the names of the processed devices."""
        processed = []

        def process(name: str, **_):
            processed.append(name)
            if name == failing:
                raise subprocess.CalledProcessError(2, "esphome")

        with patch.object(DeploymentManager, args[0], side_effect=process), patch("esphome_deployment.cli.signal"):
            result = CliRunner().invoke(cli, args)
        return result.exit_code, sorted(processed)

    def test_success(self):
        for command in ("compile", "upload", "deploy", "clean"):
            with self.subTest(command=command):
                self.assertEqual((0, ["bedroom", "kitchen"]), self._run(command))

    def test_one_failure_fails_the_run_but_not_the_others(self):
        for command in ("compile", "upload", "deploy", "clean"):
            for failing in ("bedroom", "kitchen"):
                with self.subTest(command=command, failing=failing):
                    self.assertEqual((1, ["bedroom", "kitchen"]), self._run(command, failing=failing))

    def test_disabled_deployment_is_no_failure(self):
        (self.root / "kitchen.yaml").write_text(".esphome_deployment:\n  deploy: false\nesphome:\n  name: kitchen\n")
        with patch("esphome_deployment.cli.signal"):
            result = CliRunner().invoke(cli, ["compile", "-n", "kitchen"])
        self.assertEqual(0, result.exit_code, result.output)

    def test_interrupted(self):
        with patch("esphome_deployment.cli.os._exit") as leave:
            signal_handler()
        leave.assert_called_once_with(130)
