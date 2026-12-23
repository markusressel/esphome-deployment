import os
import sys
import tempfile
from pathlib import Path
from subprocess import CalledProcessError
from unittest.mock import MagicMock, PropertyMock, patch

from esphome_deployment.config import AppConfig
from esphome_deployment.deployment.deployment_manager import DeploymentManager
from tests import TestBase


class RunEsphomeTest(TestBase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log_file = self.root / "run.log"
        self.logger = MagicMock()
        self.manager = DeploymentManager(persistence=MagicMock(), logger=self.logger)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PYTHONPATH", None)

    def _run(self, script: str) -> str:
        """Runs a script instead of the esphome command, and returns its log."""
        (self.root / "bin").mkdir(exist_ok=True)
        esphome = self.root / "bin" / "esphome"
        esphome.write_text(f"#!{sys.executable}\n{script}\n")
        esphome.chmod(0o755)
        os.environ["PATH"] = f"{esphome.parent}{os.pathsep}{os.environ['PATH']}"
        self.manager._run_esphome_subprocess("compile", "device.yaml", log_file=self.log_file, logger=self.logger)
        return self.log_file.read_text(encoding="utf-8")

    def test_output_is_logged(self):
        self.assertEqual("['compile', 'device.yaml']\n", self._run("import sys; print(sys.argv[1:])"))
        self.logger.info.assert_called_once_with("['compile', 'device.yaml']")

    def test_failure_raises(self):
        with self.assertRaises(CalledProcessError):
            self._run("raise SystemExit(2)")

    def test_output_that_is_not_utf8(self):
        output = self._run(r"import sys; sys.stdout.buffer.write(b'temperature 21\xb0C\n')")
        self.assertEqual("temperature 21\ufffdC\n", output)

    def test_source_date_epoch(self):
        """ESPHome takes the build time from time.time() in a function with this name."""
        os.environ["SOURCE_DATE_EPOCH"] = "1704067200"
        output = self._run("import time\ndef get_build_info():\n    return int(time.time())\nprint(get_build_info(), time.time() > 1704067200)")
        self.assertEqual("1704067200 True\n", output)

    def test_temporary_files_are_removed(self):
        hook_dir = Path(self._run("import os; print(os.environ['PYTHONPATH'].split(os.pathsep)[0])").strip())
        self.assertTrue(hook_dir.name.startswith("esphome_hook_"))
        self.assertFalse(hook_dir.exists())

    def test_working_directory_is_not_on_the_import_path(self):
        self.assertNotIn("''", self._run("import os; print(os.environ['PYTHONPATH'].split(os.pathsep))"))

    def test_existing_python_path_is_kept(self):
        os.environ["PYTHONPATH"] = "/example"
        self.assertEqual("/example\n", self._run("import os; print(os.environ['PYTHONPATH'].split(os.pathsep, 1)[1])"))


class LogFilesTest(TestBase):

    def test_number_of_log_files_to_keep(self):
        for keep, expected in ((0, 0), (1, 0), (3, 2)):
            with self.subTest(keep=keep), tempfile.TemporaryDirectory() as tmp:
                log_dir = Path(tmp) / ".deployment-logs"
                log_dir.mkdir()
                for i in range(3):
                    (log_dir / f"device_compile_{i}.log").touch()
                config = MagicMock(file_path=Path(tmp) / "device.yaml")
                config.name = "device"

                with patch.object(type(AppConfig.LOG_FILES_TO_KEEP), "value", new_callable=PropertyMock, return_value=keep):
                    DeploymentManager(persistence=MagicMock(), logger=None)._create_esphome_command_log_file(config, ["compile"])
                # the log file of this run is added by the caller
                self.assertEqual(expected, len(list(log_dir.iterdir())))


class LogLevelTest(TestBase):

    def test_all_log_levels_are_valid(self):
        for level in ("CRITICAL", "error", "WARNING", "INFO", "debug"):
            with self.subTest(level=level):
                self.assertEqual(level, AppConfig.LOG_LEVEL._parse_value(level))
