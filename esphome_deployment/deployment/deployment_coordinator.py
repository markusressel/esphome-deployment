import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Optional, Callable

from rich.console import Console
from rich.progress import TaskID

from esphome_deployment.config import AppConfig
from esphome_deployment.deployment import CompileOptions, UploadOptions
from esphome_deployment.deployment.deployment_manager import DeploymentManager, UploadFailedException, CompileFailedException, DeploymentDisabledException, FirmwareBinaryNotFound
from esphome_deployment.persistence import DeploymentPersistence
from esphome_deployment.ui.parallel_progress import ParallelProgress, WorkerResults, WorkerResultCustom, WorkerResult

WorkerFunc = Callable[[DeploymentManager, str, Path, ...], Optional[WorkerResult]]


class DeploymentCoordinator:
    """
    Used to coordinate the deployment of multiple configurations in parallel.
    """
    LOGGER = logging.getLogger(__name__)

    def __init__(self, console: Console, persistence: DeploymentPersistence):
        self._console = console
        self._persistence = persistence

    def _run_in_parallel(
        self,
        names: List[str],
        worker_fn: WorkerFunc,
        path: Path,
        *args,
        max_workers: int = None,
        **kwargs
    ) -> bool:
        """
        Runs the given worker_fn (callable accepting (name, path, *args, **kwargs)) in a thread pool
        and displays a parallel progress spinner per deployment using ParallelProgress.

        Note: Also does this if there is only one name, to ensure consistent output and progress display.

        :return: whether no deployment failed. Disabled ones don't count as failed.
        """
        if len(names) == 0:
            self.LOGGER.warning("No deployments to run.")
            return True
        if max_workers is None:
            max_workers = AppConfig.MAX_WORKERS.value

        log_to_console = len(names) == 1 or max_workers == 1
        is_success = True

        with ParallelProgress(console=self._console) as progress:
            with ThreadPoolExecutor(max_workers=min(max_workers, len(names))) as executor:
                future_to_name = {}
                for name in names:
                    raw_task_id = progress.add_task(name)
                    task_id: TaskID = raw_task_id
                    future = executor.submit(self._wrapped_worker, progress, task_id, worker_fn, name, path, log_to_console, *args, **kwargs)
                    future_to_name[future] = name

                # IMPORTANT: Do not call future.result() in a loop that blocks
                # the whole method if you want to see updates.
                # Rich's Live display runs in its own background thread,
                # but we need to ensure we don't exit the 'with' block prematurely.

                for future in as_completed(future_to_name):
                    name = future_to_name[future]
                    try:
                        # This will now only block until THE NEXT future is done,
                        # allowing the progress bars for others to continue spinning.
                        future.result()
                    except Exception as e:
                        self.LOGGER.error(f"Deployment for '{name}' failed: {e}")
                        is_success = False

        return is_success

    def _wrapped_worker(
        self,
        progress: ParallelProgress,
        task_id: TaskID,
        worker_fn: WorkerFunc,
        name: str,
        path: Path,
        log_to_console: bool,
        *args,
        **kwargs
    ):
        # create a manager per thread
        logger_adapter = logging.LoggerAdapter(self.LOGGER, {"device": name})
        deployment_manager = DeploymentManager(persistence=self._persistence, logger=logger_adapter)
        try:
            progress.set_running(task_id)
            worker_result = worker_fn(deployment_manager, name, path, log_to_console, *args, **kwargs)
            progress.mark_done(task_id, result=worker_result or WorkerResults.SUCCESS)
        except Exception as ex:
            should_raise = True
            if isinstance(ex, DeploymentDisabledException):
                # Treat disabled deployments as a special case to avoid showing them as "Failed" in the UI.
                worker_result = WorkerResults.Disabled
                should_raise = False
            elif isinstance(ex, UploadFailedException):
                worker_result = WorkerResultCustom(state="Upload Failed", is_success=False)
            elif isinstance(ex, FirmwareBinaryNotFound):
                worker_result = WorkerResultCustom(state="Needs Compile", is_success=False)
            elif isinstance(ex, CompileFailedException):
                worker_result = WorkerResultCustom(state="Compile Failed", is_success=False)
            else:
                worker_result = WorkerResults.FAILURE

            progress.mark_done(task_id, result=worker_result)
            if should_raise:
                raise ex

    def clean(
        self,
        name: str | List[str],
        path: Path,
        log_to_console: bool,
    ) -> bool:
        """
        Cleans the deployment for a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :return: whether no deployment failed
        """
        if isinstance(name, str):
            name = [name]

        def _worker(manager: DeploymentManager, single_name: str, path: Path, log_to_console: bool) -> WorkerResult:
            manager.clean(
                name=single_name,
                path=path,
                log_to_console=log_to_console,
            )
            return WorkerResultCustom(state="Cleaned", is_success=True)

        return self._run_in_parallel(names=name, worker_fn=_worker, path=path)

    def logs(
        self,
        name: str,
        path: Path,
    ):
        """
        Shows logs for a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        """
        logger_adapter = logging.LoggerAdapter(self.LOGGER, {"device": name})
        manager = DeploymentManager(persistence=self._persistence, logger=logger_adapter)
        manager.logs(name=name, path=path)

    def compile(
        self,
        name: str | List[str],
        path: Path,
        compile_options: CompileOptions = CompileOptions()
    ) -> bool:
        """
        Compiles a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param compile_options: options for compilation
        :return: whether no deployment failed
        """
        if isinstance(name, str):
            name = [name]

        def _worker(manager: DeploymentManager, single_name: str, path: Path, log_to_console: bool, compile_options: CompileOptions) -> WorkerResult:
            manager.compile(
                name=single_name,
                path=path,
                compile_options=compile_options,
                log_to_console=log_to_console,
            )
            return WorkerResultCustom(state="Compiled", is_success=True)

        return self._run_in_parallel(name, _worker, path, compile_options)

    def upload(
        self,
        name: str | List[str],
        path: Path,
        upload_options: UploadOptions = UploadOptions()
    ) -> bool:
        """
        Uploads a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param upload_options: options for upload
        :return: whether no deployment failed
        """
        if isinstance(name, str):
            name = [name]

        def _worker(manager: DeploymentManager, single_name: str, path: Path, log_to_console: bool, upload_options: UploadOptions) -> WorkerResult:
            manager.upload(
                name=single_name,
                path=path,
                log_to_console=log_to_console,
                upload_options=upload_options,
            )
            return WorkerResultCustom(state="Uploaded", is_success=True)

        return self._run_in_parallel(name, _worker, path, upload_options)

    def deploy(
        self,
        name: str | List[str],
        path: Path,
        compile_options: CompileOptions = CompileOptions(),
        upload_options: UploadOptions = UploadOptions()
    ) -> bool:
        """
        Deploys a specific configuration
        :param name: the name of the deployment (filename without extension)
        :param path: the path where the configuration file is located
        :param compile_options: options for compilation
        :param upload_options: options for upload
        :return: whether no deployment failed
        """
        if isinstance(name, str):
            name = [name]

        def _worker(manager: DeploymentManager, single_name: str, path: Path, log_to_console: bool, compile_options: CompileOptions, upload_options: UploadOptions) -> WorkerResult:
            manager.deploy(
                name=single_name,
                path=path,
                log_to_console=log_to_console,
                compile_options=compile_options,
                upload_options=upload_options
            )
            return WorkerResultCustom(state="Deployed", is_success=True)

        return self._run_in_parallel(name, _worker, path, compile_options, upload_options)
