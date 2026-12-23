import tempfile
from pathlib import Path

from esphome_deployment.util import calculate_md5_file, calculate_md5_string, calculate_md5_yaml_recursive
from tests import TestBase


class ConfigHashTest(TestBase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.device = self.root / "device.yaml"

    def _write(self, name: str, content: str):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)

    def _hash(self) -> str:
        return calculate_md5_yaml_recursive(self.root, self.device)

    def _assert_change_detected(self, config: str, included: str, old: str = "platform: uptime\n", new: str = "platform: wifi_signal\n"):
        self.device.write_text(config)
        self._write(included, old)
        before = self._hash()
        self.assertEqual(before, self._hash())
        self._write(included, new)
        self.assertNotEqual(before, self._hash())

    def test_include_as_value(self):
        self._assert_change_detected("sensor: !include a.yaml\n", "a.yaml")

    def test_include_in_list(self):
        self._assert_change_detected("sensor:\n  - !include a.yaml\n", "a.yaml")

    def test_include_with_vars_in_list(self):
        self._assert_change_detected("packages:\n  - !include\n    file: a.yaml\n    vars:\n      x: 1\n", "a.yaml")

    def test_include_as_merge_key(self):
        self._assert_change_detected("sensor:\n  <<: !include a.yaml\n  name: Uptime\n", "a.yaml")

    def test_include_with_vars_as_merge_key(self):
        self._assert_change_detected("sensor:\n  <<: !include\n    file: a.yaml\n    vars:\n      x: 1\n", "a.yaml")

    def test_include_in_list_of_merge_key(self):
        self._assert_change_detected("sensor:\n  <<: [!include a.yaml]\n", "a.yaml")

    def test_regular_merge_key_still_works(self):
        self._assert_change_detected("a: &a\n  x: !include a.yaml\nb:\n  <<: *a\n", "a.yaml")

    def test_include_of_the_esphome_section(self):
        self._assert_change_detected("esphome: !include a.yaml\n", "a.yaml")

    def test_include_dir(self):
        self._assert_change_detected("sensor: !include_dir_list sensors\n", "sensors/nested/a.yaml")

    def test_new_file_in_included_dir(self):
        self.device.write_text("sensor: !include_dir_list sensors\n")
        self._write("sensors/a.yaml", "platform: uptime\n")
        before = self._hash()
        self._write("sensors/b.yaml", "platform: uptime\n")
        self.assertNotEqual(before, self._hash())

    def test_header_in_list(self):
        self._assert_change_detected("esphome:\n  includes:\n    - a.h\n", "a.h")

    def test_single_header(self):
        self._assert_change_detected("esphome:\n  includes: a.h\n", "a.h")

    def test_c_header(self):
        self._assert_change_detected("esphome:\n  includes_c:\n    - a.h\n", "a.h")

    def test_header_directory(self):
        self._assert_change_detected("esphome:\n  includes:\n    - cpp\n", "cpp/a.h")

    def test_system_header_is_ignored(self):
        self.device.write_text("esphome:\n  includes:\n    - <math.h>\n")
        self._hash()

    def test_missing_header_is_an_error(self):
        self.device.write_text("esphome:\n  includes:\n    - missing.h\n")
        with self.assertRaises(FileNotFoundError):
            self._hash()

    def test_missing_include_is_an_error(self):
        self.device.write_text("sensor: !include missing.yaml\n")
        with self.assertRaises(FileNotFoundError):
            self._hash()

    def test_substitution_in_path_is_logged(self):
        self.device.write_text("sensor: !include ${board}.yaml\n")
        with self.assertLogs("esphome_deployment.util", level="WARNING") as logs:
            self._hash()
        self.assertIn("${board}.yaml", logs.output[0])

    def test_hash_of_known_includes_is_unchanged(self):
        """Otherwise every device would be compiled again after an update of esphome-deployment."""
        self._write("a.yaml", "platform: uptime\n")
        self._write("a.h", "#pragma once\n")
        self.device.write_text("esphome:\n  includes:\n    - a.h\nsensor: !include a.yaml\n")

        md5 = calculate_md5_file
        expected = calculate_md5_string(
            md5(self.device) + calculate_md5_string(md5(self.root / "a.yaml")) + md5(self.root / "a.h"))
        self.assertEqual(expected, self._hash())
