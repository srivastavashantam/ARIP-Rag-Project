"""Record the runs of ARIP with MLflow, and show them in the browser.

Everything stays on this computer. Show the runs:

    python -m arip.monitoring.tracking
"""

import logging
import os
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

# Only the type checker needs this import. It would slow down every start of ARIP.
if TYPE_CHECKING:
    from mlflow import MlflowClient

# Messages of this file appear in the log under "arip.monitoring.tracking".
logger = logging.getLogger("arip.monitoring.tracking")

DATABASE = Path("data/mlflow.db")  # "data" is ignored by Git
ADDRESS = "127.0.0.1"  # Only this computer can open the page
PORT = 5000  # The usual port of MLflow

# MLflow sends usage data to its makers unless this is switched off. It must be set
# before MLflow is imported. The second value hides a message for coding assistants.
PRIVATE = {"MLFLOW_DISABLE_TELEMETRY": "true", "MLFLOW_DISABLE_AGENT_HINT": "1"}


def record_run(
    experiment: str,
    name: str,
    *,
    started: datetime,
    settings: Mapping[str, str],
    results: Mapping[str, float],
    success: bool,
    database: Path | None = None,
) -> bool:
    """Save one finished run.

    A problem with MLflow is only a warning. The real work is already done at this point,
    and it must not fail because of its record.

    Args:
        experiment: The group of runs that are compared, for example "document-loading".
        name: The name of the run, for example "dgca_cars".
        started: When the work started, with its time zone.
        settings: What was chosen before the run.
        results: The numbers that were measured. The duration in seconds is added here.
        success: False if the work failed. MLflow then shows the run in red.
        database: The SQLite file of MLflow. None means the usual file.

    Returns:
        True if the run was saved.

    Example:
        >>> record_run("document-loading", "dgca_cars", started=datetime.now(UTC),
        ...            settings={"source": "dgca_cars"}, results={"new": 211}, success=True)
        True
    """
    os.environ.update(PRIVATE)
    # The import takes about three seconds, so it is done only when a run is saved.
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException
    from sqlalchemy.exc import SQLAlchemyError

    ended = datetime.now(UTC)  # The work ended just before this call
    path = (database or DATABASE).resolve()  # MLflow needs the full path
    # The file can be locked, damaged or in a folder without permission.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # It speaks directly to the file, so no server is needed.
        client = MlflowClient(tracking_uri=_uri(path))
        # The run appears in MLflow from this moment.
        run = client.create_run(
            _experiment_id(client, experiment, path.parent / "mlartifacts"),
            start_time=_milliseconds(started),
            run_name=name,
        )
        # Settings are texts, and results are numbers that can be drawn as a graph.
        for key, value in settings.items():
            client.log_param(run.info.run_id, key, value)
        seconds = (ended - started).total_seconds()  # The duration of the work
        for key, number in {**results, "seconds": seconds}.items():  # One value for each name
            client.log_metric(run.info.run_id, key, number)
        # Without this call, MLflow would show the run as "running" for ever.
        status = "FINISHED" if success else "FAILED"
        client.set_terminated(run.info.run_id, status, _milliseconds(ended))
    except (MlflowException, SQLAlchemyError, OSError) as error:
        logger.warning("The run '%s' was not recorded in MLflow: %s", name, error)
        return False  # The caller goes on
    logger.info("Recorded in MLflow: %s / %s", experiment, name)
    return True  # The record is complete


def _experiment_id(client: "MlflowClient", name: str, artifacts: Path) -> str:
    """Find the experiment, or create it at its first run."""
    # The usual folder for files would be "mlruns" in the main folder of the project.
    found = client.get_experiment_by_name(name)
    # The number of the experiment, not its name.
    return found.experiment_id if found else client.create_experiment(name, artifacts.as_uri())


def _uri(path: Path) -> str:
    """Write the address of a SQLite file as MLflow expects it."""
    return f"sqlite:///{path.as_posix()}"  # Windows paths also need "/"


def _milliseconds(moment: datetime) -> int:
    """MLflow counts the time in milliseconds since 1970."""
    return int(moment.timestamp() * 1000)  # MLflow accepts only whole numbers


def main() -> int:
    """Show the runs in the browser until Ctrl + C is pressed.

    Returns:
        The exit code of MLflow, or 1 if nothing was recorded yet.
    """
    # MLflow would create an empty file and show an empty page.
    if not DATABASE.exists():
        print("No runs yet. Load the documents first: python -m arip.ingestion.load all")
        return 1  # The terminal shows a failure
    print(f"Open http://{ADDRESS}:{PORT} in the browser. Stop with Ctrl + C.")
    command = [sys.executable, "-m", "mlflow", "server"]  # The same Python that runs ARIP
    command += ["--backend-store-uri", _uri(DATABASE.resolve())]
    command += ["--host", ADDRESS, "--port", str(PORT)]
    # Ctrl + C is the usual way to stop, so it is not an error.
    try:
        return subprocess.run(command, env=os.environ | PRIVATE, check=False).returncode
    except KeyboardInterrupt:
        return 0  # The user has seen enough


# True only when this file is started directly, not when another file imports it.
if __name__ == "__main__":
    sys.exit(main())
