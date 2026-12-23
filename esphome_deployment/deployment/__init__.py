import datetime
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Any, List, Optional, Set, Tuple

from ruamel.yaml.comments import CommentedMap, CommentedSeq, TaggedScalar

from esphome_deployment.util import load_json_file, load_yaml_file
from esphome_deployment.util.semver import SemVerVersion

LOGGER = logging.getLogger(__name__)


@dataclass
class CompileOptions:
    # whether to force the compilation even if the state tells us that we have already compiled this configuration
    force: bool = False

    # whether to allow downgrading ESPHome version when compiling
    allow_downgrade: bool = False


@dataclass
class UploadOptions:
    # whether to force the upload even if the state tells us that we have already uploaded this firmware binary
    force: bool = False

    # whether to ignore mismatches between the locally present compiled binary and the last known compiled one
    ignore_compiled_binary_mismatch: bool = False


@dataclass
class CompileInfo:
    config_hash: str
    esphome_version: SemVerVersion
    binary_hash: str


@dataclass
class UploadInfo:
    binary_hash: str
    timestamp: datetime.datetime


@dataclass
class EspHomePackageReference:
    name: str
    file: Path
    vars: Dict[str, Any]


@dataclass
class EspHomeOptions:
    path: Optional[Path] = None

@dataclass
class EspHomeDeploymentOptions:
    # Whether to deploy this configuration (includes both build and upload)
    # Can be used to ignore certain configurations during batch deployments
    deploy: bool = True
    esphome: EspHomeOptions = field(default_factory=EspHomeOptions)
    tags: List[str] = field(default_factory=list)
    device: Optional[str] = None


@dataclass
class EspHomeDeploymentConfiguration:
    file_path: Path
    parsed_yaml_content: Dict

    @property
    def name(self) -> str:
        return self.file_path.stem

    @property
    def filename(self) -> str:
        return self.file_path.name

    @property
    def path(self) -> Path:
        return self.file_path.parent

    @property
    def esphome(self) -> Dict[str, Any]:
        # the section can also be missing or an "!include", f.ex. if it is defined by a package
        esphome_section = self.parsed_yaml_content.get("esphome")
        return esphome_section if isinstance(esphome_section, dict) else {}

    @property
    def _esphome_base_path(self) -> Path:
        # same as ESPHome, which uses the path as it is, i.e. relative to the working directory
        data_dir = os.environ.get("ESPHOME_DATA_DIR")
        if data_dir:
            return Path(data_dir)
        return self.path / ".esphome"

    @property
    def build_path(self) -> Path:
        build_path = self._esphome_base_path
        esphome_name = self.esphome.get("name", None)

        build_path_config: Optional[str] = self.esphome.get("build_path", None)
        if build_path_config:
            build_path = build_path / build_path_config
        else:
            build_path = build_path / f"build/{esphome_name}"

        return build_path

    @property
    def binary_file_path(self) -> Path:
        # the path for the compiler can be different from the yaml configuration file name.
        # f.ex. the yaml configuration file "quinled-dig2go-pc-monitor-left.yaml" can have a compile path of
        # ".esphome/build/quinled_dig2go_bedroom_ceiling/.pioenvs/quinled_dig2go_bedroom_ceiling/firmware.bin"

        candidates = []

        esphome_name = self.esphome.get("name", None)
        if esphome_name:
            candidates += [
                # PlatformIO and the native ESP8266 toolchain use this path:
                self.build_path / f".pioenvs/{esphome_name}/firmware.bin",
                # the native ESP-IDF toolchain uses this one:
                self.build_path / "build/firmware.factory.bin",
            ]

        # The name can also come from a package or contain substitutions, which only ESPHome can resolve.
        # It stores the resulting path when compiling.
        stored_binary_path = self.esphom_storage_data.get("firmware_bin_path", None)
        # older versions of ESPHome store a missing path as "None"
        if stored_binary_path and stored_binary_path != "None":
            stored_binary_path = Path(stored_binary_path)
            if stored_binary_path.parent.name == "build":
                candidates.append(stored_binary_path.parent / "firmware.factory.bin")
            candidates.append(stored_binary_path)

        for candidate in candidates:
            if candidate.exists():
                return candidate

        raise FileNotFoundError(f"Could not find firmware binary for {self.file_path} in expected locations.")

    @property
    def esphom_storage_data(self) -> Dict[str, Any]:
        data_file_path = self._esphome_base_path / "storage" / f"{self.filename}.json"
        if not data_file_path.exists():
            # not compiled on this machine yet
            return {}
        try:
            return load_json_file(data_file_path) or {}
        except (OSError, ValueError) as ex:
            LOGGER.warning(f"Failed to read the data stored by ESPHome in '{data_file_path}': {ex}")
            return {}

    @property
    def deploy(self) -> bool:
        return self.esphome_deployment_options.deploy

    @property
    def tags(self) -> List[str]:
        return self.esphome_deployment_options.tags

    @property
    def device(self) -> Optional[str]:
        return self.esphome_deployment_options.device

    @property
    def ip_address(self) -> Optional[str]:
        return self.esphom_storage_data.get("address", None)

    @property
    def esphome_deployment_options(self) -> EspHomeDeploymentOptions:
        visited_files: Set[Path] = set()
        package_options = self._collect_package_deployment_options(visited_files=visited_files)

        top_level_options = self._parse_deployment_options(self.parsed_yaml_content)

        # Top-level options override package-derived defaults when explicitly set.
        return self._merge_deployment_options(package_options, top_level_options)

    @staticmethod
    def _parse_deployment_options(parsed_yaml: Dict[str, Any]) -> Tuple[Optional[bool], List[str], Optional[str]]:
        # the section is None if all of its options are commented out
        raw_options = parsed_yaml.get(".esphome_deployment") or {}
        deploy: Optional[bool] = None
        if "deploy" in raw_options:
            deploy = bool(raw_options.get("deploy"))

        raw_tags = raw_options.get("tags") or []
        if not isinstance(raw_tags, list):
            raw_tags = [raw_tags]
        tags = [str(tag) for tag in raw_tags]

        device: Optional[str] = raw_options.get("device", None)
        if device is None and raw_options.get("usb") is True:
            device = "usb"
        elif device is not None:
            device = str(device)

        return deploy, tags, device

    @staticmethod
    def _merge_deployment_options(
        base: Tuple[Optional[bool], List[str], Optional[str]],
        override: Tuple[Optional[bool], List[str], Optional[str]],
    ) -> EspHomeDeploymentOptions:
        deploy, merged_tags, device = EspHomeDeploymentConfiguration._merge_deployment_option_values(base, override)
        return EspHomeDeploymentOptions(
            deploy=deploy,
            tags=merged_tags,
            device=device,
        )

    @staticmethod
    def _merge_deployment_option_values(
        base: Tuple[Optional[bool], List[str], Optional[str]],
        override: Tuple[Optional[bool], List[str], Optional[str]],
    ) -> Tuple[bool, List[str], Optional[str]]:
        base_deploy, base_tags, base_device = base
        override_deploy, override_tags, override_device = override

        deploy = base_deploy if override_deploy is None else override_deploy
        if deploy is None:
            deploy = True

        # Keep tag order stable while preventing duplicates.
        merged_tags = list(dict.fromkeys([*base_tags, *override_tags]))
        device = override_device if override_device is not None else base_device
        return deploy, merged_tags, device

    def _collect_package_deployment_options(
        self,
        visited_files: Set[Path],
    ) -> Tuple[Optional[bool], List[str], Optional[str]]:
        resolved_path = self.file_path.resolve()
        if resolved_path in visited_files:
            return None, [], None
        visited_files.add(resolved_path)

        merged: Tuple[Optional[bool], List[str], Optional[str]] = (None, [], None)
        for package in self.packages:
            if not package.file:
                continue
            if "$" in str(package.file) and not package.file.exists():
                LOGGER.warning(
                    f"Deployment options of package '{package.name}' of '{self.filename}' are ignored because its path contains a substitution.")
                continue

            package_yaml = load_yaml_file(package.file)
            if not isinstance(package_yaml, dict):
                continue

            package_config = EspHomeDeploymentConfiguration(
                file_path=package.file,
                parsed_yaml_content=package_yaml,
            )

            nested_options = package_config._collect_package_deployment_options(
                visited_files=visited_files,
            )

            merged = self._merge_deployment_option_values(merged, nested_options)
            package_options = package_config._parse_deployment_options(package_yaml)
            merged = self._merge_deployment_option_values(merged, package_options)

        return merged


    @property
    def packages(self) -> List[EspHomePackageReference]:
        # can be either a TaggedScalar or a CommentedMap
        #
        # TaggedScaler Example:
        # packages:
        #   my_package: !include packages/my_package.yaml
        #
        # CommentedMap Example:
        # packages:
        #   my_package:
        #     file: packages/my_package.yaml
        #     vars:
        #       var1: value1
        #
        # Both can also be the items of a list instead of having a name:
        # packages:
        #   - !include packages/my_package.yaml
        #
        # Remote packages ("github://..." or a map with a "url") are only known to ESPHome.

        raw_packages = self.parsed_yaml_content.get("packages", {})
        if isinstance(raw_packages, CommentedSeq):
            named_packages = [(str(index), package) for index, package in enumerate(raw_packages)]
        elif isinstance(raw_packages, dict):
            named_packages = list(raw_packages.items())
        else:
            return []

        result = []
        for package_name, package_value in named_packages:
            if isinstance(package_value, TaggedScalar):
                if package_value.value is None:
                    continue
                result.append(
                    EspHomePackageReference(
                        name=package_name,
                        file=self.path / package_value.value,
                        vars={}
                    )
                )
            elif isinstance(package_value, CommentedMap):
                if "url" in package_value:
                    continue
                package_file = package_value.get("file")
                if package_file is None:
                    continue

                package_vars = package_value.get("vars", {})
                if not isinstance(package_vars, dict):
                    package_vars = {}

                result.append(
                    EspHomePackageReference(
                        name=package_name,
                        file=self.path / package_file,
                        vars=package_vars
                    )
                )
        return result
