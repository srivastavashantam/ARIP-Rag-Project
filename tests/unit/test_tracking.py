"""Tests for the records in MLflow. They use a temporary file and never the internet."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from arip.monitoring import tracking
from arip.monitoring.tracking import record_run


def record(database: Path, *, success: bool = True) -> bool:
    """Save a run that started ten seconds ago."""
    # The same form as in the load program.
    return record_run(
        "document-loading",
        "dgca_cars",
        started=datetime.now(UTC) - timedelta(seconds=10),
        settings={"source": "dgca_cars"},
        results={"new": 211, "failed files": 0},
        success=success,
        database=database,
    )


def test_runs_are_saved_together(tmp_path: Path) -> None:
    """Two runs of one experiment can be compared, also if one of them failed."""
    database = tmp_path / "data" / "mlflow.db"  # The folder does not exist yet
    assert record(database)
    assert record(database, success=False)

    from mlflow import MlflowClient  # Slow, so it is imported only here

    # Read the file with MLflow itself.
    client = MlflowClient(tracking_uri=f"sqlite:///{database.as_posix()}")
    experiment = client.get_experiment_by_name("document-loading")  # The group of both runs
    assert experiment is not None  # Both runs belong to this one
    # The newest run is the first one.
    failed, good = client.search_runs([experiment.experiment_id])
    assert (good.info.status, failed.info.status) == ("FINISHED", "FAILED")
    assert good.info.run_name == "dgca_cars"
    assert good.data.params == {"source": "dgca_cars"}
    assert (good.data.metrics["new"], good.data.metrics["failed files"]) == (211, 0)
    assert 10 <= good.data.metrics["seconds"] < 60  # Measured from the given start
    # MLflow would otherwise create "mlruns" in the main folder of the project.
    assert experiment.artifact_location.endswith("/data/mlartifacts")


def test_a_problem_with_mlflow_is_only_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The documents are already saved, so the load must not fail."""
    database = tmp_path / "mlflow.db"  # The name is right, but the content is not
    database.write_text("This is not a database. " * 100, encoding="utf-8")
    assert record(database) is False
    assert "The run 'dgca_cars' was not recorded" in caplog.text


def test_nothing_is_sent_to_the_makers_of_mlflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MLflow sends usage data unless this value is set."""
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "false")  # Restored after the test
    record(tmp_path / "mlflow.db")
    assert os.environ["MLFLOW_DISABLE_TELEMETRY"] == "true"

    from mlflow.telemetry.utils import is_telemetry_disabled  # The real check of MLflow

    assert is_telemetry_disabled()


def test_the_page_is_only_for_this_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page has no password, so no other computer may open it."""
    calls: list[tuple[list[str], dict[str, str]]] = []  # The commands that were started

    def run(command: list[str], *, env: dict[str, str], check: bool) -> None:
        """Remember the command and act like Ctrl + C."""
        calls.append((command, env))
        raise KeyboardInterrupt  # The user stops the page

    monkeypatch.setattr("arip.monitoring.tracking.subprocess.run", run)
    monkeypatch.setattr(tracking, "DATABASE", tmp_path / "mlflow.db")
    # Without a record there is nothing to show.
    assert tracking.main() == 1
    assert calls == []
    (tmp_path / "mlflow.db").touch()  # Now a record exists
    assert tracking.main() == 0  # Ctrl + C is the usual end
    command, env = calls[0]
    assert command[command.index("--host") + 1] == "127.0.0.1"
    assert env["MLFLOW_DISABLE_TELEMETRY"] == "true"
