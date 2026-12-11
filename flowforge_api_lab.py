"""FlowForge v1.1 — απομονωμένοι έλεγχοι REST API μέσω πραγματικού HTTP."""
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


LOG = logging.getLogger("api_lab")


class ApiLab:
    def __init__(self, root):
        self.root = root
        self.key = secrets.token_urlsafe(32)
        self.process = None
        self.stage = "startup"
        self.passed = 0
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.workflow = json.loads((root / "examples" / "order_demo.json").read_text(encoding="utf-8"))
        self.payload = json.loads((root / "examples" / "input.json").read_text(encoding="utf-8"))

    def start(self, lab):
        # Η υπηρεσία εκκινεί αποκλειστικά τοπικά με νέα βάση και προσωρινό κλειδί.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.update(FLOWFORGE_HOME=str(lab), FLOWFORGE_API_KEY=self.key, FLOWFORGE_ENDPOINTS="{}")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "flowforge", "--db", str(lab / "lab.db"),
             "serve", "--host", "127.0.0.1", "--port", str(port)],
            cwd=self.root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"API process exited with code {self.process.returncode}")
            try:
                if self.request("GET", "/health", auth=False) == (200, {"status": "ok"}):
                    # Επιβεβαιώνεται και το κλειδί ώστε να μην ελεγχθεί ξένη υπηρεσία.
                    if self.request("GET", "/workflows") == (200, []):
                        return
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(.25)
        raise RuntimeError("Local API did not become ready")

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)

    def request(self, method, path, body=None, auth=True, key=None, raw=None):
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["X-API-Key"] = self.key if key is None else key
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read())

    def expect(self, method, path, code, **kwargs):
        status, body = self.request(method, path, **kwargs)
        if status != code:
            raise AssertionError(f"{method} {path}: expected HTTP {code}, got {status}")
        return body

    @staticmethod
    def check(condition, message):
        if not condition:
            raise AssertionError(message)

    def done(self, message):
        self.passed += 1
        LOG.info("%s PASS: %s", self.stage, message)

    def poll(self, run_id):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            run = self.expect("GET", f"/runs/{run_id}", 200)
            if run["status"] not in {"queued", "running"}:
                return run
            time.sleep(.2)
        raise AssertionError("Execution did not finish in time")

    def verify_output(self, run):
        self.check(run["status"] == "succeeded", "Execution did not succeed")
        self.check(run["output"]["message"] == "Order for Demo Customer: 125; imported 2 rows.", "Wrong output")
        self.check(len([e for e in run["events"] if e["status"] == "succeeded"]) == 5, "Missing step events")

    def run(self):
        path = "/workflows/order-demo"
        self.stage = "API-01"
        self.check(self.expect("GET", "/health", 200, auth=False) == {"status": "ok"}, "Unexpected health")
        self.done("Health check")
        self.stage = "API-02"
        self.expect("GET", "/workflows", 401, auth=False)
        self.done("Missing API key rejected")
        self.stage = "API-03"
        self.expect("GET", "/workflows", 401, key="invalid-test-key")
        self.done("Invalid API key rejected")
        self.stage = "API-04"
        self.check(self.expect("GET", "/workflows", 200) == [], "Database not empty")
        self.done("Valid API key accepted")
        self.stage = "API-05"
        self.check(self.expect("PUT", path, 200, body=self.workflow) == self.workflow, "Save mismatch")
        self.check(self.expect("GET", path, 200) == self.workflow, "Read mismatch")
        self.check(self.workflow in self.expect("GET", "/workflows", 200), "Workflow missing from list")
        self.done("Workflow save, retrieval and listing")
        self.stage = "API-06"
        self.expect("PUT", "/workflows/other-id", 400, body=self.workflow)
        self.expect("PUT", path, 400, body=dict(self.workflow, steps=[]))
        self.done("Invalid workflow rejected")
        self.stage = "API-07"
        self.expect("GET", "/workflows/does-not-exist", 404)
        self.expect("GET", "/runs/does-not-exist", 404)
        self.done("Unknown resources return 404")
        self.stage = "API-08"
        queued = self.expect("POST", path + "/runs", 202, body=self.payload)
        self.check(queued["status"] == "queued", "Wrong enqueue status")
        first = self.poll(queued["run_id"])
        self.verify_output(first)
        self.done("Queued execution, output and five step events")
        self.stage = "API-09"
        self.expect("POST", "/webhooks/order-demo", 401, body=self.payload, auth=False)
        hook = self.expect("POST", "/webhooks/order-demo", 202, body=self.payload)
        self.check(hook["run_id"] != first["id"], "Run ID reused")
        self.verify_output(self.poll(hook["run_id"]))
        self.done("Authenticated webhook execution")
        self.stage = "API-10"
        failed = self.expect("POST", path + "/runs", 202, body={})
        result = self.poll(failed["run_id"])
        self.check(result["status"] == "failed" and bool(result["error"]), "Invalid input did not fail")
        self.done("Workflow failure recorded safely")
        self.stage = "API-11"
        self.expect("POST", path + "/runs", 413, raw=b'"' + b'x' * 262144 + b'"')
        self.done("Oversized request rejected")
        self.stage = "API-12"
        runs = self.expect("GET", "/runs?limit=50", 200)
        self.check(len(runs) == 3, "Unexpected number of executions")
        self.check({r["status"] for r in runs} == {"succeeded", "failed"}, "Unexpected history states")
        self.expect("GET", "/runs?limit=201", 400)
        self.expect("POST", f"/runs/{first['id']}/cancel", 400)
        self.done("Execution history, limit and completed-run cancellation guard")


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    root = Path.cwd()
    if not (root / "flowforge" / "api.py").is_file() or not (root / "examples" / "input.json").is_file():
        LOG.error("Run this script from the FlowForge v1.1.0 project root")
        return 1
    lab = ApiLab(root)
    with tempfile.TemporaryDirectory(prefix="FlowForge_API_") as folder:
        try:
            lab.start(Path(folder))
            lab.run()
        except (AssertionError, KeyError, ValueError, OSError, RuntimeError) as exc:
            LOG.error("%s FAIL: %s", lab.stage, exc)
            return 1
        finally:
            lab.stop()
    LOG.info("API acceptance: %d/12 PASS", lab.passed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
