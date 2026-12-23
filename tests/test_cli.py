import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from esphome_deployment.cli import cli
from esphome_deployment.deployment.deployment_manager import DeploymentManager
from tests import TestBase


class CliTest(TestBase):
    """Runs the commands on example configurations, without running ESPHome."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)

        content = ".esphome_deployment:\n  tags:\n    - light\nesphome:\n  name: example\n"
        (self.root / "kitchen.yaml").write_text(content)
        (self.root / "bedroom.yml").write_text(content)
        (self.root / "secrets.yaml").write_text("")

    def _run(self, *args: str) -> list[list[str]]:
        """Runs a command and returns the arguments of each call of the esphome command."""
        with patch.object(DeploymentManager, "run_esphome") as run_esphome, patch("esphome_deployment.cli.signal"):
            result = CliRunner().invoke(cli, args)
        self.assertEqual(0, result.exit_code, result.output)
        self.assertNotIn("failed", result.output)
        return sorted(call.kwargs["command_and_args"] for call in run_esphome.call_args_list)

    def test_clean(self):
        self.assertEqual([["clean", str(self.root / "kitchen.yaml")]], self._run("clean", "-n", "kitchen"))

    def test_yml_configuration(self):
        for name in ("bedroom", "bedroom.yml"):
            with self.subTest(name=name):
                self.assertEqual([["logs", str(self.root / "bedroom.yml")]], self._run("logs", "-n", name))

    def test_all_configurations(self):
        expected = [["clean", str(self.root / "bedroom.yml")], ["clean", str(self.root / "kitchen.yaml")]]
        self.assertEqual(expected, self._run("clean"))
        self.assertEqual(expected, self._run("clean", "-t", "light"))

    def test_configuration_matching_name_and_tag_is_processed_once(self):
        expected = [["clean", str(self.root / "bedroom.yml")], ["clean", str(self.root / "kitchen.yaml")]]
        self.assertEqual(expected, self._run("clean", "-n", "kitchen", "-t", "light"))
