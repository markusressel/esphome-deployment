import datetime
import logging
import subprocess
from pathlib import Path
from typing import List, Optional

from esphome_deployment.config import AppConfig
from esphome_deployment.deployment import EspHomeDeploymentConfiguration, CompileInfo, UploadInfo, CompileOptions, UploadOptions
from esphome_deployment.util import calculate_md5_file, calculate_md5_yaml_recursive, find_configuration_file, load_yaml_file
from esphome_deployment.util.semver import SemVerVersion


class CompileFailedException(Exception):
    pass


class UploadFailedException(Exception):
    pass


class DeploymentDisabledException(Exception):
    pass


class FirmwareBinaryNotFound(FileNotFoundError):
    pass


class DeploymentManager:
    DEFAULT_LOGGER = logging.getLogger(__name__)

    BLACKLISTED_FILES = {
        ".esphome_deployment.yaml",
        "esphome_deployment.yaml",
        "secrets.yaml",
    }

    def __init__(self, persistence, logger: Optional[logging.Logger | logging.LoggerAdapter]):
        self._persistence = persistence

        self.LOGGER = logger or self.DEFAULT_LOGGER

    def clean(self, name: str, path: Path, log_to_console: bool):
        """
        Cleans the deployment for a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        """
        file_path = find_configuration_file(path, name)
        file_paths = [file_path]
        deployment_configuration = self.load_deployment_configurations(file_paths)
        filtered_deployments = self.filter_deployments(deployment_configuration)
        if len(filtered_deployments) > 1:
            raise ValueError(
                f"Expected exactly one deployment configuration for '{file_path}', but found {len(filtered_deployments)} after filtering: {[d.filename for d in filtered_deployments]}")
        for deployment_config in filtered_deployments:
            self.run_esphome(
                deployment_config=deployment_config,
                log_to_console=log_to_console,
                command_and_args=['clean', str(file_path)]
            )

    def logs(self, name: str, path: Path):
        """
        Shows logs for a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        """
        file_path = find_configuration_file(path, name)
        file_paths = [file_path]
        deployment_configuration = self.load_deployment_configurations(file_paths)
        filtered_deployments = self.filter_deployments(deployment_configuration)
        if len(filtered_deployments) > 1:
            raise ValueError(
                f"Expected exactly one deployment configuration for '{file_path}', but found {len(filtered_deployments)} after filtering: {[d.filename for d in filtered_deployments]}")
        for deployment_config in filtered_deployments:
            device = self._resolve_target_device(deployment_config)
            if device:
                self.LOGGER.debug(f"Using target device for logs: {device}")
                self.run_esphome(
                    deployment_config=deployment_config,
                    log_to_console=True,
                    command_and_args=['logs', '--device', device, str(deployment_config.file_path)]
                )
            else:
                self.run_esphome(
                    deployment_config=deployment_config,
                    log_to_console=True,
                    command_and_args=['logs', str(deployment_config.file_path)]
                )

    def compile(
        self,
        name: str,
        path: Path,
        log_to_console: bool,
        compile_options: CompileOptions = CompileOptions()
    ):
        """
        Compiles a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param compile_options: options for compilation
        """
        file_path = find_configuration_file(path, name)
        file_paths = [file_path]
        deployment_configuration = self.load_deployment_configurations(file_paths)
        filtered_deployments = self.filter_deployments(deployment_configuration)
        if len(filtered_deployments) > 1:
            raise ValueError(
                f"Expected exactly one deployment configuration for '{file_path}', but found {len(filtered_deployments)} after filtering: {[d.filename for d in filtered_deployments]}")
        self.compile_deployment_configs_if_needed(
            deployment_configs=filtered_deployments,
            compile_options=compile_options,
            log_to_console=log_to_console,
        )

    def upload(self, name: str, path: Path, log_to_console: bool, upload_options: UploadOptions = UploadOptions()):
        """
        Uploads a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param upload_options: options for upload
        """
        file_path = find_configuration_file(path, name)
        file_paths = [file_path]
        deployment_configuration = self.load_deployment_configurations(file_paths)
        filtered_deployments = self.filter_deployments(deployment_configuration)
        if len(filtered_deployments) > 1:
            raise ValueError(
                f"Expected exactly one deployment configuration for '{file_path}', but found {len(filtered_deployments)} after filtering: {[d.filename for d in filtered_deployments]}")
        for filtered_deployment in filtered_deployments:
            self.upload_deployment_config_if_needed(
                deployment_config=filtered_deployment,
                upload_options=upload_options,
                log_to_console=log_to_console,
            )

    def deploy(
        self,
        name: str,
        path: Path,
        log_to_console: bool,
        compile_options: CompileOptions = CompileOptions(),
        upload_options: UploadOptions = UploadOptions()
    ):
        """
        Deploys a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param compile_options: options for compilation
        :param upload_options: options for upload
        """
        file_path = find_configuration_file(path, name)
        file_paths = [file_path]
        deployment_configuration = self.load_deployment_configurations(file_paths)
        filtered_deployments = self.filter_deployments(deployment_configuration)
        self.deploy_deployment_configs_if_needed(
            deployment_configs=filtered_deployments,
            compile_options=compile_options,
            upload_options=upload_options,
            log_to_console=log_to_console,
        )

    def find_esphome_configuration_files(self, directory: Path) -> List[Path]:
        """
        Finds all esphome configuration files in the given directory
        :param directory: the directory to search
        :return: a case-insensitive sorted list of paths to the found configuration files
        """
        toplevel_files = list(directory.glob('*.yaml'))
        filtered = [
            f for f in toplevel_files
            if not f.name.startswith('_') and f.name not in self.BLACKLISTED_FILES
        ]
        return list(sorted(filtered, key=lambda s: s.name.casefold()))

    def load_deployment_configurations(self, config_files: List[Path]) -> List[EspHomeDeploymentConfiguration]:
        """
        Loads deployment configurations from the given list of configuration files
        :param config_files: the list of configuration file paths
        :return: a list of EspHomeDeploymentConfiguration instances
        """
        deployment_configurations = []
        for config_file in config_files:
            deployment_config = self.load_deployment_configuration(config_file)
            deployment_configurations.append(deployment_config)
        return deployment_configurations

    @staticmethod
    def load_deployment_configuration(config_file: Path) -> EspHomeDeploymentConfiguration:
        """
        Loads a deployment configuration from the given configuration file
        :param config_file: the path to the configuration file
        :return: an EspHomeDeploymentConfiguration instance
        """
        loaded_config = load_yaml_file(config_file)

        deployment_config = EspHomeDeploymentConfiguration(
            file_path=config_file,
            parsed_yaml_content=loaded_config
        )
        return deployment_config

    def filter_deployments(
        self,
        deployment_configurations: List[EspHomeDeploymentConfiguration]
    ) -> List[EspHomeDeploymentConfiguration]:
        """
        Filters deployment configurations based on their deploy flag
        :param deployment_configurations: the list of deployment configurations to filter
        :return: a list of deployment configurations that should be deployed
        """
        result = []
        for config in deployment_configurations:
            if not config.deploy:
                self.LOGGER.warning("Skipping disabled deployment")
                raise DeploymentDisabledException(f"Deployment disabled for '{config.filename}' as per 'deploy' flag")

            result.append(config)

        return result

    def deploy_deployment_configs_if_needed(
        self,
        deployment_configs: List[EspHomeDeploymentConfiguration],
        compile_options: CompileOptions = CompileOptions(),
        upload_options: UploadOptions = UploadOptions(),
        log_to_console: bool = None,
    ):
        """
        Processes the given list of deployment configurations
        :param deployment_configs:  the list of deployment configurations to process
        :param compile_options: options for compilation
        :param upload_options: options for upload
        """
        for config in deployment_configs:
            self.deploy_deployment_config_if_needed(config, compile_options=compile_options, upload_options=upload_options, log_to_console=log_to_console)

    def deploy_deployment_config_if_needed(
        self,
        deployment_config: EspHomeDeploymentConfiguration,
        compile_options: CompileOptions = CompileOptions(),
        upload_options: UploadOptions = UploadOptions(),
        log_to_console: bool = None,
    ):
        """
        Deploys the given deployment configuration
        :param deployment_config: the deployment configuration to deploy
        :param compile_options: options for compilation
        :param upload_options: options for upload
        """
        self.compile_deployment_config_if_needed(deployment_config=deployment_config, compile_options=compile_options, log_to_console=log_to_console)
        self.upload_deployment_config_if_needed(deployment_config=deployment_config, upload_options=upload_options, log_to_console=log_to_console)

    def compile_configuration(self, deployment_config: EspHomeDeploymentConfiguration, log_to_console: bool):
        """
        Compiles the given deployment configuration
        :param deployment_config: the deployment configuration to compile
        """
        try:
            self.LOGGER.debug("Compiling firmware...")
            self.run_esphome(
                deployment_config=deployment_config,
                log_to_console=log_to_console,
                command_and_args=['compile', str(deployment_config.file_path)]
            )

            self.LOGGER.info("Successfully compiled")
            self._remember_successful_compile(deployment_config)
        except Exception as e:
            self.LOGGER.error(f"Compilation failed: {e}")
            raise CompileFailedException(f"Failed to compile configuration for '{deployment_config.name}': {e}") from e

    @staticmethod
    def _find_usb_serial_port() -> Optional[str]:
        import glob
        ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
        if ports:
            return ports[0]
        return None

    def _resolve_target_device(self, deployment_config: EspHomeDeploymentConfiguration) -> Optional[str]:
        target_device = deployment_config.device
        if target_device is not None:
            if target_device.lower() in ("usb", "serial"):
                port = self._find_usb_serial_port()
                if not port:
                    raise UploadFailedException("Configured for USB upload ('device: usb'), but no /dev/ttyACM* or /dev/ttyUSB* device found.")
                return port
            return target_device

        return deployment_config.ip_address

    def upload_configuration(self, deployment_config: EspHomeDeploymentConfiguration, log_to_console: bool):
        """
        Uploads the given deployment configuration to the target device
        :param deployment_config: the deployment configuration to upload
        """
        try:
            self.LOGGER.debug("Uploading firmware...")

            device = self._resolve_target_device(deployment_config)
            if device:
                self.LOGGER.debug(f"Using target device for upload: {device}")
                self.run_esphome(
                    deployment_config=deployment_config,
                    log_to_console=log_to_console,
                    command_and_args=['upload', '--device', device, str(deployment_config.file_path)]
                )
            else:
                self.run_esphome(
                    deployment_config=deployment_config,
                    log_to_console=log_to_console,
                    command_and_args=['upload', str(deployment_config.file_path)]
                )

            self.LOGGER.info("Successfully uploaded")
            self._remember_successful_upload(deployment_config)
        except Exception as e:
            self.LOGGER.error(f"Upload failed: {e}")
            raise UploadFailedException(f"Failed to upload configuration for '{deployment_config.name}': {e}") from e

    def _remember_successful_compile(self, deployment_config: EspHomeDeploymentConfiguration) -> CompileInfo:
        """
        Remembers that the given deployment configuration was successfully compiled.
        This can be used to avoid redeploying unchanged configurations in the future.

        :param deployment_config: the deployment configuration that was successfully compiled
        :return: a RememberedCompileInfo instance representing the remembered compile info
        """
        self.LOGGER.debug("Remembering compilation success")
        config_hash = self._calculate_config_hash(deployment_config)
        if config_hash is None:
            raise ValueError("Config hash cannot be None")
        esphome_version = self._get_current_esphome_version()
        binary_hash = self._calculate_firmware_binary_hash(deployment_config)
        if binary_hash is None:
            raise ValueError("Binary hash cannot be None")

        remembered_compile_info = CompileInfo(
            config_hash=config_hash,
            esphome_version=esphome_version,
            binary_hash=binary_hash,
        )
        self._persistence.save_compile_info(remembered_compile_info, deployment_config)

        return remembered_compile_info

    def _get_remembered_compile_info(self, deployment_config) -> Optional[CompileInfo]:
        return self._persistence.load_compile_info(deployment_config)

    def _remember_successful_upload(self, deployment_config: EspHomeDeploymentConfiguration):
        """
        Remembers that the given deployment configuration was successfully uploaded.
        This can be used to avoid redeploying unchanged configurations in the future.

        :param deployment_config: the deployment configuration that was successfully uploaded
        """
        self.LOGGER.debug("Remembering upload success")

        binary_hash = self._calculate_firmware_binary_hash(deployment_config)
        if binary_hash is None:
            raise ValueError("Binary hash cannot be None")

        upload_info = UploadInfo(
            binary_hash=binary_hash,
            timestamp=datetime.datetime.now(),
        )
        self._persistence.save_upload_info(upload_info, deployment_config)

    def _get_remembered_upload_info(self, deployment_config: EspHomeDeploymentConfiguration) -> Optional[UploadInfo]:
        return self._persistence.load_upload_info(deployment_config)

    @staticmethod
    def _calculate_config_hash(deployment_config: EspHomeDeploymentConfiguration) -> str:
        """
        Calculates a hash for the given deployment configuration
        :param deployment_config: the deployment configuration to hash
        :return: a string representing the hash of the configuration
        """
        result = calculate_md5_yaml_recursive(
            root_path=deployment_config.file_path.parent,
            file_path=deployment_config.file_path,
        )
        return result

    @staticmethod
    def _calculate_firmware_binary_hash(deployment_config: EspHomeDeploymentConfiguration) -> Optional[str]:
        """
        Calculates a hash for the compiled firmware binary of the given deployment configuration
        :param deployment_config: the deployment configuration to hash
        :return: a string representing the hash of the compiled firmware binary
        """
        try:
            return calculate_md5_file(deployment_config.binary_file_path)
        except FileNotFoundError:
            return None

    def run_esphome(self, deployment_config: EspHomeDeploymentConfiguration, command_and_args: List[str], log_to_console: bool):
        """
        Runs the esphome command with the given arguments
        :param deployment_config: the deployment configuration for which to run the command (used for logging and log file naming)
        :param command_and_args: the command and its arguments to run, e.g., ['compile', 'my_config.yaml']
        :param log_to_console: whether to also log the output to the console in real time (defaults to True if AppConfig.MAX_WORKERS is 1, otherwise False to avoid interleaving logs from multiple parallel runs)
        """
        # Create the logs directory if it doesn't exist
        log_file = self._create_esphome_command_log_file(deployment_config, command_and_args)

        self.LOGGER.info(f"Running 'esphome {command_and_args[0]}' >> {log_file}")
        self.LOGGER.debug(f"Executing esphome with arguments: {command_and_args} >> {log_file}")

        logger = None
        if log_to_console:
            logger = self.LOGGER

        self._run_esphome_subprocess(*command_and_args, log_file=log_file, logger=logger)
        # self._run_esphome_module(*args)

    def _create_esphome_command_log_file(self, deployment_config: EspHomeDeploymentConfiguration, args: List[str]):
        log_dir = deployment_config.file_path.parent / ".deployment-logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        command_name = args[0] if args and isinstance(args[0], str) else "unknown"

        # 1. Logic to prune old logs (Limited to AppConfig.LOG_FILES_TO_KEEP total)
        existing_logs = sorted(
            log_dir.glob(f"{deployment_config.name}_{command_name}_*.log"),
            key=lambda x: x.stat().st_mtime
        )

        while existing_logs and len(existing_logs) >= AppConfig.LOG_FILES_TO_KEEP.value:
            oldest_log = existing_logs.pop(0)
            try:
                oldest_log.unlink()
            except OSError as ex:
                self.LOGGER.warning(f"Failed to delete old log file '{oldest_log}': {ex}")

        # 2. Create a clean filename
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        # Result: Uhr_compile_20260307_053844.log
        log_file = log_dir / f"{deployment_config.name}_{command_name}_{timestamp}.log"

        return log_file

    def _run_esphome_subprocess(self, *args, log_file: Path, logger: Optional[logging.Logger]):
        import os
        import tempfile
        import textwrap
        env = os.environ.copy()

        # Inject sitecustomize to mock time.time() for reproducible builds
        # This is a hack to bypass ESPHome's lack of SOURCE_DATE_EPOCH support
        with tempfile.TemporaryDirectory(prefix="esphome_hook_") as hook_dir:
            hook_path = os.path.join(hook_dir, "sitecustomize.py")
            with open(hook_path, "w", encoding="utf-8") as f:
                f.write(textwrap.dedent("""\
                    import time
                    import os
                    original_time = time.time

                    def mocked_time():
                        import traceback
                        for frame in traceback.extract_stack():
                            if "get_build_info" in frame.name:
                                epoch = os.environ.get("SOURCE_DATE_EPOCH")
                                if epoch:
                                    return float(epoch)
                        return original_time()

                    time.time = mocked_time
                """))

            # an empty entry would add the working directory to the import path
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [hook_dir, env.get("PYTHONPATH")]))

            with open(log_file, "w", encoding="utf-8") as f:
                process = subprocess.Popen(
                    ['esphome', *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,  # Merge stderr in stdout
                    env=env,
                    text=True,
                    encoding="utf-8",
                    errors="replace",  # the output of compilers and devices can contain anything
                    bufsize=1  # Line-buffered for realtime streaming
                )

                if process.stdout:
                    for line in process.stdout:
                        f.write(line)
                        f.flush()

                        if logger:
                            logger.info(line.rstrip())

                return_code = process.wait()

                if return_code != 0:
                    raise subprocess.CalledProcessError(return_code, process.args)

    def _run_esphome_module(self, *args):
        """
        TODO: Fails with strange errors, probably due to global state in esphome that is not properly reset between runs.
         Needs investigation.

        :param args:
        :return:
        """
        try:
            from esphome.__main__ import run_esphome as esphome_run_internal
            argv = ["esphome", *args]
            # This bypasses the zero-argument main() and goes to the logic
            exit_code = esphome_run_internal(argv)

            if exit_code != 0:
                raise RuntimeError(f"ESPHome exited with code {exit_code}")

        except Exception as e:
            self.LOGGER.error(f"ESPHome execution failed: {e}")
            raise

    @staticmethod
    def _get_current_esphome_version() -> SemVerVersion:
        """
        Gets the current version of esphome
        :return: a string representing the esphome version, e.g., "2025.12.2"
        """
        esphome_version = subprocess.check_output(['esphome', '--version']).decode().strip()
        esphome_version = esphome_version.replace("Version:", "").strip()
        return SemVerVersion(esphome_version)

    def compile_deployment_configs_if_needed(
        self,
        deployment_configs: List[EspHomeDeploymentConfiguration],
        compile_options: CompileOptions,
        log_to_console: bool,
    ):
        """
        Compiles the given list of deployment configurations

        :param deployment_configs:  the list of deployment configurations to compile
        :param compile_options: options for compilation
        """
        for config in deployment_configs:
            self.compile_deployment_config_if_needed(
                deployment_config=config,
                compile_options=compile_options,
                log_to_console=log_to_console,
            )

    def compile_deployment_config_if_needed(
        self,
        deployment_config: EspHomeDeploymentConfiguration,
        compile_options: CompileOptions,
        log_to_console: bool,
    ):
        """
        Compiles a single deployment configuration
        :param deployment_config: the deployment configuration to compile
        :param compile_options: options for compilation
        """

        compile_info: CompileInfo = self._get_remembered_compile_info(deployment_config)

        if compile_info is not None:
            current_config_hash = self._calculate_config_hash(deployment_config)
            current_esphome_version = self._get_current_esphome_version()
            current_firmware_binary_hash = self._calculate_firmware_binary_hash(deployment_config)

            if current_esphome_version < compile_info.esphome_version:
                self.LOGGER.warning(
                    f"Detected downgrade of esphome version: {current_esphome_version} < {compile_info.esphome_version}.")
                if not compile_options.allow_downgrade:
                    raise AssertionError("Downgrade not allowed. Use the '--allow-downgrade' flag to enable downgrading.")
                self.LOGGER.info("Allowing ESPHome version downgrade as per '--allow-downgrade' flag, proceeding with compile.")
                self.compile_configuration(deployment_config, log_to_console)
                return

            if (compile_info.config_hash == current_config_hash and
                compile_info.esphome_version == current_esphome_version and
                compile_info.binary_hash == current_firmware_binary_hash):
                if not compile_options.force:
                    self.LOGGER.warning(
                        f"Skipping compile: Configuration unchanged and already compiled with esphome version {current_esphome_version}.")
                    return
                else:
                    self.LOGGER.info(f"Configuration unchanged and already compiled with esphome version {current_esphome_version}, forcing compile as per '--force' flag.")

        self.compile_configuration(deployment_config, log_to_console)

    def upload_deployment_config_if_needed(
        self,
        deployment_config: EspHomeDeploymentConfiguration,
        log_to_console: bool,
        upload_options: UploadOptions = UploadOptions(),
    ):
        """
        Uploads a single deployment configuration, if needed.

        :param deployment_config: the deployment configuration to upload
        :param upload_options: options for upload
        """
        try:
            binary_file = deployment_config.binary_file_path
            if hasattr(binary_file, 'exists') and not binary_file.exists():
                raise FileNotFoundError()
        except FileNotFoundError as ex:
            file_ref = getattr(deployment_config, "file_path", None) or getattr(deployment_config, "filename", deployment_config)
            raise FirmwareBinaryNotFound(f"Firmware binary not found for {file_ref}, please compile first.") from ex
        compile_info: Optional[CompileInfo] = self._get_remembered_compile_info(deployment_config)
        upload_info: Optional[UploadInfo] = self._get_remembered_upload_info(deployment_config)
        if upload_info is not None:
            current_binary_hash = self._calculate_firmware_binary_hash(deployment_config)

            # the state can contain an upload without a compile, f.ex. if the file was edited
            if compile_info is not None and compile_info.binary_hash != current_binary_hash:
                self.LOGGER.warning(
                    f"Local firmware binary doesn't match last compiled firmware (expected: {compile_info.binary_hash}, actual: {current_binary_hash}). A recompile is recommended. If you still want to upload, use the '--ignore-compiled-binary-mismatch' flag.")
                if not upload_options.ignore_compiled_binary_mismatch:
                    raise AssertionError("Compiled binary mismatch. Use the '--ignore-compiled-binary-mismatch' flag to ignore this check.")

            if upload_info.binary_hash == current_binary_hash:
                if not upload_options.force:
                    self.LOGGER.warning("Local firmware binary has not changed, skipping upload")
                    return
                else:
                    self.LOGGER.info("Local firmware binary has not changed, forcing upload as per '--force' flag.")

        self.upload_configuration(deployment_config, log_to_console)
