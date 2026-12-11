"""Απομονωμένοι έλεγχοι προγραμματισμού και ταυτόχρονης εκτέλεσης FlowForge."""
import logging
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flowforge.engine import Engine, StepRegistry, TransientError, Worker
from flowforge.models import ValidationError
from flowforge.store import Store

LOG = logging.getLogger(__name__)


class SchedulerLab:
    def __init__(self, path):
        self.path = path
        self.store = Store(path)
        self.passed = 0
        self.workers = []

    @staticmethod
    def check(condition, message):
        if not condition:
            raise AssertionError(message)

    def done(self, message):
        self.passed += 1
        LOG.info("SCHED-%02d PASS: %s", self.passed, message)

    def save(self, key, kind="set", config=None, retries=0):
        self.store.save({"id": key, "name": key, "steps": [
            {"id": "result", "type": kind,
             "config": {"value": "{{input.value}}"} if config is None else config,
             "retries": retries}]})

    def start_worker(self):
        worker = Worker(Store(self.path), StepRegistry(endpoints={}))
        self.workers.append(worker)
        worker.start()
        return worker

    def stop_workers(self):
        # Όλοι οι worker τερματίζονται πριν διαγραφεί η προσωρινή βάση.
        for worker in self.workers:
            self.check(worker.stop(timeout=15), "Worker did not stop")
        self.workers.clear()

    def wait(self, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.15)
        raise AssertionError("Timed out waiting for background execution")

    def run(self):
        self.save("jobs")
        ids = [self.store.enqueue("jobs", {"value": i}) for i in range(24)]
        self.start_worker()
        self.start_worker()
        self.wait(lambda: all(self.store.run(i)["status"] == "succeeded" for i in ids))
        self.stop_workers()
        self.done("Two background workers completed 24 queued jobs")
        for n, run_id in enumerate(ids):
            run = self.store.run(run_id)
            self.check(run["output"] == {"result": n}, "Incorrect job output")
            self.check([e["status"] for e in run["events"]] == ["running", "succeeded"],
                       "Duplicate execution or missing event")
        self.done("Every job produced one successful step and correct output")

        cancelled = self.store.enqueue("jobs", {"value": 99})
        self.store.cancel(cancelled)
        self.check(Engine(self.store).run_once() is None, "Cancelled job was claimed")
        self.check(self.store.run(cancelled)["status"] == "cancelled", "Cancellation not persisted")
        self.done("Queued cancellation prevents execution")

        self.save("interval")
        self.store.schedule("interval", 5, {"value": 42})
        self.store = Store(self.path)
        schedule = self.store.schedules()[0]
        self.check(schedule["enabled"] == 1 and schedule["input"] == {"value": 42},
                   "Schedule did not persist")
        self.done("Schedule survives reopening SQLite store")
        self.start_worker()
        self.wait(lambda: any(r["workflow_id"] == "interval" and r["status"] == "succeeded"
                              for r in self.store.runs(100)), timeout=20)
        self.store.disable_schedule("interval")
        self.stop_workers()
        scheduled = [r for r in self.store.runs(100) if r["workflow_id"] == "interval"]
        self.check(bool(scheduled), "No scheduled execution")
        self.check(self.store.run(scheduled[0]["id"])["output"] == {"result": 42},
                   "Scheduled output mismatch")
        self.done("Real interval scheduler executed workflow automatically")
        self.check(self.store.tick(now=time.time() + 100) == [], "Disabled schedule queued a job")
        self.done("Disabled schedule prevents future runs")

        self.save("race")
        self.store.schedule("race", 5, {"value": 7})
        due = next(s["next_run"] for s in self.store.schedules() if s["workflow_id"] == "race")
        # Προσομοιώνεται κοινός χρόνος ενεργοποίησης για πολλούς scheduler.
        stores = [Store(self.path) for _ in range(6)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda db: db.tick(now=due), stores))
        queued = [i for batch in results for i in batch]
        self.check(len(queued) == 1, "Concurrent schedulers duplicated job")
        self.done("Six concurrent scheduler calls enqueue exactly one run")
        self.check(self.store.tick(now=due + 20) == [], "Overlapping run queued")
        self.store.disable_schedule("race")
        self.check(Engine(self.store).run_once() == queued[0], "Unexpected queued job")
        self.done("Schedule skips overlapping pending execution")

        self.save("retry", "set", {"value": 1}, retries=1)
        registry = StepRegistry(endpoints={})
        attempts = 0

        def temporary_failure(config):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise TransientError("Synthetic transient failure")
            return config["value"]

        # Ελεγχόμενη προσωρινή αστοχία χωρίς εξωτερικό δίκτυο.
        registry.handlers["set"] = temporary_failure
        run_id = self.store.enqueue("retry", {})
        Engine(self.store, registry).run_once()
        run = self.store.run(run_id)
        self.check(run["status"] == "succeeded" and attempts == 2, "Retry failed")
        self.check([e["status"] for e in run["events"]] ==
                   ["running", "retrying", "running", "succeeded"], "Retry event mismatch")
        self.done("Transient failure retries once and succeeds")

        def always_fail(config):
            raise TransientError("Synthetic persistent failure")

        registry.handlers["set"] = always_fail
        run_id = self.store.enqueue("retry", {})
        Engine(self.store, registry).run_once()
        run = self.store.run(run_id)
        self.check(run["status"] == "failed" and [e["status"] for e in run["events"]] ==
                   ["running", "retrying", "running", "failed"], "Retry limit not enforced")
        self.done("Retry exhaustion recorded as failed")
        try:
            self.store.schedule("jobs", 0, {})
        except ValidationError:
            pass
        else:
            raise AssertionError("Invalid schedule accepted")
        self.done("Invalid interval rejected")

        run_id = self.store.enqueue("jobs", {"value": 8})
        self.check(self.store.claim()["id"] == run_id, "Claim failed")
        # Δεν υπάρχει ενεργός worker για την εργασία που επισημαίνεται ως διακοπείσα.
        self.store.abandon(run_id)
        reopened = Store(self.path)
        self.check(reopened.run(run_id)["status"] == "interrupted", "Interrupted state missing")
        self.check(Engine(reopened).run_once() is None, "Interrupted job unexpectedly replayed")
        self.done("Operator interruption persists without automatic replay")


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    with tempfile.TemporaryDirectory(prefix="FlowForge_SchedulerLab_") as folder:
        lab = SchedulerLab(Path(folder) / "lab.db")
        try:
            lab.run()
        finally:
            lab.stop_workers()
        LOG.info("Scheduling and concurrency acceptance: %d/12 PASS", lab.passed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
