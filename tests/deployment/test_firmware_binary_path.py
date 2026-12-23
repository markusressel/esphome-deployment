import json
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from esphome_deployment.deployment.deployment_manager import DeploymentManager
from tests import TestBase


class FirmwareBinaryPathTest(TestBase):
    """The paths are the ones that ESPHome 2026.12.2 uses."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data_dir = self.root / ".esphome"
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("ESPHOME_DATA_DIR", None)

    def _load(self, content: str):
        file = self.root / "device.yaml"
        file.write_text(content)
        return DeploymentManager.load_deployment_configuration(file)

    def _create(self, path: str) -> Path:
        file = self.data_dir / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"firmware")
        return file

    def _store(self, data):
        file = self.data_dir / "storage" / "device.yaml.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(data if isinstance(data, str) else json.dumps(data))

    def test_platformio(self):
        binary = self._create("build/kitchen/.pioenvs/kitchen/firmware.bin")
        self.assertEqual(binary, self._load("esphome:\n  name: kitchen\n").binary_file_path)

    def test_esp_idf(self):
        binary = self._create("build/kitchen/build/firmware.factory.bin")
        self.assertEqual(binary, self._load("esphome:\n  name: kitchen\n").binary_file_path)

    def test_custom_build_path(self):
        binary = self._create("build/other/.pioenvs/kitchen/firmware.bin")
        config = self._load("esphome:\n  name: kitchen\n  build_path: build/other\n")
        self.assertEqual(binary, config.binary_file_path)

    def test_name_with_substitution(self):
        binary = self._create("build/kitchen/.pioenvs/kitchen/firmware.bin")
        self._store({"firmware_bin_path": str(binary)})
        self.assertEqual(binary, self._load("esphome:\n  name: ${device_name}\n").binary_file_path)

    def test_name_from_package(self):
        binary = self._create("build/kitchen/build/firmware.factory.bin")
        self._store({"firmware_bin_path": str(binary.with_name("kitchen.bin"))})
        self.assertEqual(binary, self._load("packages:\n  base: !include base.yaml\n").binary_file_path)

    def test_included_esphome_section(self):
        binary = self._create("build/kitchen/.pioenvs/kitchen/firmware.bin")
        self._store({"firmware_bin_path": str(binary)})
        self.assertEqual(binary, self._load("esphome: !include esphome.yaml\n").binary_file_path)

    def test_esp_idf_without_factory_image(self):
        """ESPHome doesn't create one with --skip-bootloader."""
        binary = self._create("build/kitchen/build/kitchen.bin")
        self._store({"firmware_bin_path": str(binary)})
        self.assertEqual(binary, self._load("esphome:\n  name: kitchen\n").binary_file_path)

    def test_libretiny(self):
        binary = self._create("build/plug/.pioenvs/plug/firmware.uf2")
        self._store({"firmware_bin_path": str(binary)})
        self.assertEqual(binary, self._load("esphome:\n  name: plug\n").binary_file_path)

    def test_custom_data_dir(self):
        self.data_dir = self.root / "data"
        os.environ["ESPHOME_DATA_DIR"] = str(self.data_dir)
        binary = self._create("build/kitchen/.pioenvs/kitchen/firmware.bin")
        self._store({"address": "kitchen.local"})
        config = self._load("esphome:\n  name: kitchen\n")
        self.assertEqual(binary, config.binary_file_path)
        self.assertEqual("kitchen.local", config.ip_address)

    def test_not_compiled(self):
        for data in (None, {"firmware_bin_path": None}, {"firmware_bin_path": "None"}):
            if data is not None:
                self._store(data)
            for content in ("esphome:\n  name: kitchen\n", "packages:\n  base: !include base.yaml\n"):
                with self.subTest(data=data, content=content), self.assertRaises(FileNotFoundError):
                    self.assertIsNone(self._load(content).binary_file_path)

    def test_broken_storage_file_is_logged(self):
        self._store("{ broken")
        with self.assertLogs("esphome_deployment.deployment", level="WARNING"):
            self.assertIsNone(self._load("esphome:\n  name: kitchen\n").ip_address)

    def test_compile_is_remembered_if_the_name_comes_from_a_package(self):
        (self.root / "base.yaml").write_text("esphome:\n  name: kitchen\n")
        config = self._load("packages:\n  base: !include base.yaml\n")
        persistence = MagicMock()
        manager = DeploymentManager(persistence=persistence, logger=None)

        def compile_firmware(**_):
            binary = self._create("build/kitchen/build/firmware.factory.bin")
            self._store({"firmware_bin_path": str(binary.with_name("kitchen.bin"))})

        with patch.object(manager, "run_esphome", side_effect=compile_firmware), \
            patch.object(DeploymentManager, "_get_current_esphome_version"):
            manager.compile_configuration(config, log_to_console=False)
        persistence.save_compile_info.assert_called_once()
