#!/usr/bin/env python3
"""Host end-to-end contract and authority checks with an explicit CI budget."""
from contextlib import redirect_stderr
import io
import queue
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

build = Path(sys.argv[1]).resolve()
source = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(source / "examples"))
import run_application
from run_application import exercise


def check_producer_cleanup(build):
    for failure in ("queue", "control", "watchdog", "cleanup-timeout"):
        with tempfile.TemporaryDirectory(prefix="shadow-cleanup-") as tmp:
            directory = Path(tmp)
            order = []
            service = MagicMock()
            service.__enter__.return_value = service
            service.poll.return_value = None
            service.kill.side_effect = lambda: order.append("service killed")
            producer = Mock()
            producer.poll.return_value = None
            producer.kill.side_effect = lambda: order.append("producer killed")
            timeout = subprocess.TimeoutExpired("producer", 5)
            if failure == "watchdog":
                producer.wait.side_effect = [timeout, 0]
            elif failure == "cleanup-timeout":
                producer.wait.side_effect = [subprocess.TimeoutExpired("producer cleanup", 2)]
            else:
                producer.wait.return_value = 0
            progress = Mock()
            progress.get.side_effect = ["meta", queue.Empty()] if failure == "queue" else ["meta", "sample"]
            control = subprocess.CompletedProcess("shadowctl", 2, stdout="rejected", stderr="")
            diagnostics = io.StringIO()
            with redirect_stderr(diagnostics), \
                    patch.object(run_application.subprocess, "Popen", side_effect=[service, producer]), \
                    patch.object(run_application.subprocess, "run", return_value=control), \
                    patch.object(run_application.queue, "Queue", return_value=progress), \
                    patch.object(run_application, "read_rows"):
                try:
                    run_application.run(build, "temperature", directory,
                                        manifest=directory / "manifest" if failure != "watchdog" else None)
                except RuntimeError as error:
                    assert failure == "queue" and isinstance(error.__cause__, queue.Empty)
                except AssertionError as error:
                    assert failure in ("control", "cleanup-timeout") and error.args == ((2, "rejected", ""),)
                except subprocess.TimeoutExpired as error:
                    assert failure == "watchdog" and error is timeout
                else:
                    raise AssertionError(f"{failure} unexpectedly passed")
            assert ("Producer cleanup failed" in diagnostics.getvalue()) == (failure == "cleanup-timeout")
            assert order == ["producer killed", "service killed"], order
            waits = [call(timeout=5), call(timeout=2)] if failure == "watchdog" else [call(timeout=2)]
            assert producer.wait.call_args_list == waits


check_producer_cleanup(build)

# Check functional contract behavior on shared CI hardware with an explicit
# 168.75 ms IPC cutoff. Qualification runs measure the production profiles.
for profile in ("temperature", "interlock"):
    exercise(build, profile, check=True, timing=(250, 225))
