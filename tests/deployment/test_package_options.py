import tempfile
from pathlib import Path

from esphome_deployment.deployment.deployment_manager import DeploymentManager
from tests import TestBase


class PackageOptionsTest(TestBase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "base.yaml").write_text(".esphome_deployment:\n  deploy: false\n  tags:\n    - base\n")

    def _load(self, content: str):
        file = self.root / "device.yaml"
        file.write_text(content)
        return DeploymentManager.load_deployment_configuration(file)

    def test_list_of_packages(self):
        for package in ("- !include base.yaml", "- !include\n    file: base.yaml\n    vars:\n      x: 1"):
            with self.subTest(package=package):
                config = self._load(f"packages:\n  {package}\n")
                self.assertFalse(config.deploy)
                self.assertEqual(["base"], config.tags)

    def test_remote_packages_are_skipped(self):
        config = self._load(
            "packages:\n"
            "  short: github://example/project/remote.yaml@main\n"
            "  long:\n"
            "    url: https://github.com/example/project\n"
            "    file: remote.yaml\n"
            "    ref: main\n"
            "  base: !include base.yaml\n")
        self.assertEqual(["base"], config.tags)

    def test_package_with_substitution_in_path_is_logged(self):
        config = self._load("packages:\n  chip: !include ${chip}.yaml\n  base: !include base.yaml\n")
        with self.assertLogs("esphome_deployment.deployment", level="WARNING"):
            self.assertEqual(["base"], config.tags)

    def test_missing_package_is_an_error(self):
        config = self._load("packages:\n  base: !include missing.yaml\n")
        with self.assertRaises(FileNotFoundError):
            self.assertIsNone(config.tags)

    def test_empty_options(self):
        self.assertTrue(self._load(".esphome_deployment:\n").deploy)
        self.assertEqual([], self._load(".esphome_deployment:\n  tags:\n").tags)
