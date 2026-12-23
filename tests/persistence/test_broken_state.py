import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from esphome_deployment.deployment.deployment_manager import DeploymentManager
from esphome_deployment.persistence import DeploymentPersistence
from tests import TestBase

UPLOAD = {"binary_hash": "old", "timestamp": "2026-01-01 12:00:00"}


class BrokenStateTest(TestBase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.persistence = DeploymentPersistence(base_path=self.root)
        file = self.root / "device.yaml"
        file.write_text("esphome:\n  name: device\n")
        self.config = DeploymentManager.load_deployment_configuration(file)

    def _write_state(self, state):
        content = state if isinstance(state, str) else json.dumps(state)
        (self.persistence.persistence_dir / "device.json").write_text(content)

    def test_unreadable_file_is_logged(self):
        self._write_state("<<<<<<< HEAD\n{}\n")
        with self.assertLogs("esphome_deployment.persistence", level="WARNING"):
            self.assertIsNone(self.persistence.load_compile_info(self.config))

    def test_invalid_version_is_logged(self):
        self._write_state({"last_successful_compile": {"config_hash": "a", "binary_hash": "b", "esphome_version": "dev"}})
        with self.assertLogs("esphome_deployment.persistence", level="WARNING"):
            self.assertIsNone(self.persistence.load_compile_info(self.config))

    def test_invalid_timestamp_is_logged(self):
        self._write_state({"last_successful_upload": UPLOAD | {"timestamp": "yesterday"}})
        with self.assertLogs("esphome_deployment.persistence", level="WARNING"):
            self.assertIsNone(self.persistence.load_upload_info(self.config))

    def test_upload_info_without_compile_info(self):
        self._write_state({"last_successful_upload": UPLOAD})
        binary = self.root / ".esphome/build/device/.pioenvs/device/firmware.bin"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"new")

        manager = DeploymentManager(persistence=self.persistence, logger=None)
        with patch.object(manager, "upload_configuration") as upload:
            manager.upload_deployment_config_if_needed(self.config, log_to_console=False)
        upload.assert_called_once()
