"""Exercise the real file picker and narrow-screen layout with the runner's ChromeDriver."""
import functools
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager, suppress
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from comparison_reasons import capture, cli_report

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def chrome_driver(tmp):
    with closing(socket.socket()) as port:
        port.bind(("127.0.0.1", 0))
        driver_port = port.getsockname()[1]
    endpoint = f"http://127.0.0.1:{driver_port}"

    def request(method, path, data=None, *, timeout=15):
        body = None if data is None else json.dumps(data).encode()
        req = Request(endpoint + path, data=body, method=method, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=timeout) as response:
            return json.load(response)["value"]

    driver_log = Path(tmp) / "chromedriver.log"
    with driver_log.open("w") as log:
        driver = subprocess.Popen([sys.argv[1], f"--port={driver_port}", "--verbose"],
                                  stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        ready_deadline = time.monotonic() + 5
        while time.monotonic() < ready_deadline:
            try:
                if request("GET", "/status", timeout=0.5)["ready"]:
                    break
            except OSError:
                if driver.poll() is not None:
                    raise RuntimeError(f"ChromeDriver exited with status {driver.returncode}")
            time.sleep(0.05)
        else:
            raise RuntimeError("ChromeDriver did not become ready")
        yield request, driver_log
    except Exception:
        print("\n".join(driver_log.read_text(errors="replace").splitlines()[-25:]), file=sys.stderr)
        raise
    finally:
        with suppress(ProcessLookupError):
            os.killpg(driver.pid, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            driver.wait(timeout=3)
        # Chrome may outlive the driver if no WebDriver session was created.
        with suppress(ProcessLookupError):
            os.killpg(driver.pid, signal.SIGKILL)
        driver.wait(timeout=3)


def exercise_upload(server, tmp, request, session):
    def command(path, data):
        return request("POST", session + path, data)

    def script(code):
        return command("/execute/sync", {"script": code, "args": []})

    command("/window/rect", {"width": 480, "height": 850})
    command("/url", {"url": f"http://127.0.0.1:{server.server_port}/"})
    picker = command("/element", {"using": "css selector", "value": "#recording"})
    element = picker["element-6066-11e4-a52e-4f735466cecf"]
    assert script("return innerWidth <= 650 && recording.getClientRects().length > 0")

    def upload(path, status):
        script("document.querySelector('#connection').textContent = ''")
        command(f"/element/{element}/value", {"text": str(path.resolve())})
        for _ in range(60):
            if script("return document.querySelector('#connection').textContent") == status:
                break
            time.sleep(0.05)
        assert script("return document.querySelector('#connection').textContent") == status
        assert script("return document.querySelector('#chart').getClientRects().length === 0")

    archive = ROOT / "docs/evidence/field-comparison/axis.json"
    upload(archive, "Comparison report loaded")
    assert "Sequence 20" in script("return document.querySelector('#decision-summary').textContent")
    assert "0.680804" in script("return document.querySelector('#field-table').innerText")
    assert script("return document.documentElement.scrollWidth <= innerWidth")
    evidence = archive.parent
    upload(evidence / "robot-timeout.json", "Comparison report loaded")
    assert "Sequence 27" in script("return document.querySelector('#decision-summary').textContent")
    assert "26 / 60" in script("return document.querySelector('#evidence-metrics').innerText")
    upload(evidence / "recorded-robot.json", "Comparison report loaded")
    assert script("return document.querySelector('#comparison-verdict').textContent") == "Eligible under configured checks"
    assert "Accuracy against independent ground truth" in script("return document.querySelector('#evidence-metrics').innerText")
    report = json.loads(archive.read_bytes())
    meta = {"type": "meta", "schema": 3, "application": "native-v1", "contract_id": report["contract"],
            "backend": "host-posix-pipes", "input_size": 21, "output_size": 21, "deadline_ms": 65,
            "field_rules": json.loads((ROOT / "examples/ego_motion/motion-fields.json").read_bytes())}
    sample = dict(report["first_failure"], type="sample", phase="rejected")
    for case, verdict, reason in (("clean", "eligible", None),
                                  ("residual", "rejected", "measurement residual exceeded"),
                                  ("model-replay", "rejected", "replay application output rejected"),
                                  ("missing", "incomplete", "receiver receipt missing"),
                                  ("unavailable", "incomplete", "receipt evidence unavailable")):
        directory = Path(tmp) / case
        capture(directory, case)
        result = cli_report(directory, "--json")
        report = json.loads(result.stdout)
        generated = directory / "comparison.json"
        generated.write_text(result.stdout)
        upload(generated, "Comparison report loaded")
        assert script("return document.querySelector('#comparison-verdict').textContent") == ("Eligible under configured checks" if verdict == "eligible" else verdict)
        first = report["first_failure"]
        if first:
            body = script("return document.querySelector('#decision-summary').textContent")
            location = "unavailable" if first["sequence"] is None else first["sequence"]
            assert f"Sequence {location}" in body and reason in body
            if first.get("artifact"):
                assert first["artifact"]["label"] in body
            detail = script("return document.querySelector('#sample-detail').textContent")
            assert all(line in detail for line in first["details"])
        assert script("return document.documentElement.scrollWidth <= innerWidth")
    raw = Path(tmp) / "telemetry.jsonl"
    raw.write_text("\n".join(map(json.dumps, [meta, sample])))
    upload(raw, "Native recording loaded")
    assert "Not verified" in script("return document.querySelector('#evidence-metrics').innerText")
    assert script("return document.querySelector('#comparison-verdict').textContent") == "incomplete"
    assert script("return document.querySelector('#sample-index').value") == "1"


def main():
    handler = functools.partial(SimpleHTTPRequestHandler, directory=ROOT / "web")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for attempt in (1, 2):
                with tempfile.TemporaryDirectory() as tmp, chrome_driver(tmp) as (request, driver_log):
                    caps = {"browserName": "chrome", "goog:chromeOptions": {
                        "binary": sys.argv[2],
                        "args": ["--headless", "--no-sandbox", "--disable-dev-shm-usage",
                                 "--remote-debugging-pipe", f"--user-data-dir={Path(tmp) / 'chrome-profile'}"]}}
                    try:
                        response = request("POST", "/session", {"capabilities": {"alwaysMatch": caps}})
                    except TimeoutError:
                        if attempt == 2:
                            raise
                        print("ChromeDriver session startup timed out on attempt 1. Retrying with a fresh driver.",
                              file=sys.stderr)
                        print("\n".join(driver_log.read_text(errors="replace").splitlines()[-25:]), file=sys.stderr)
                        continue
                    session = "/session/" + response["sessionId"]
                    try:
                        exercise_upload(server, tmp, request, session)
                    finally:
                        request("DELETE", session)
                    return
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
