import logging
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flowforge.models import ValidationError, decode, encode, validate_id, validate_workflow
from flowforge.paths import data_dir

LOG = logging.getLogger(__name__)


class Store:
    def __init__(self, path=None):
        self.path = Path(path or data_dir() / "flowforge.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, body TEXT NOT NULL, updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, snapshot TEXT NOT NULL,
                input TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL, started REAL, finished REAL,
                output TEXT, error TEXT);
            CREATE INDEX IF NOT EXISTS runs_status_created ON runs(status, created);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                at REAL NOT NULL, step_id TEXT, status TEXT NOT NULL, attempt INTEGER NOT NULL, message TEXT);
            CREATE INDEX IF NOT EXISTS events_run ON events(run_id, seq);
            CREATE TABLE IF NOT EXISTS schedules(workflow_id TEXT PRIMARY KEY, seconds INTEGER NOT NULL,
                input TEXT NOT NULL, next_run REAL NOT NULL, enabled INTEGER NOT NULL,
                FOREIGN KEY(workflow_id) REFERENCES workflows(id));
            """)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, body):
        body = validate_workflow(body)
        with self.connection() as conn:
            conn.execute("INSERT INTO workflows VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body,updated=excluded.updated", (body["id"], encode(body), time.time()))
        LOG.info("Workflow saved id=%s", body["id"])
        return body

    def get(self, key):
        validate_id(key)
        with self.connection() as conn:
            row = conn.execute("SELECT body FROM workflows WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError("Workflow not found")
        return decode(row[0])

    def workflows(self):
        with self.connection() as conn:
            return [decode(r[0]) for r in conn.execute("SELECT body FROM workflows ORDER BY id")]

    def _enqueue(self, conn, key, payload, now):
        row = conn.execute("SELECT body FROM workflows WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError("Workflow not found")
        if conn.execute("SELECT COUNT(*) FROM runs WHERE status IN ('queued','running')").fetchone()[0] >= 1000:
            raise ValidationError("Queue capacity reached")
        run_id = uuid.uuid4().hex
        conn.execute("INSERT INTO runs(id,workflow_id,snapshot,input,status,created) VALUES(?,?,?,?,'queued',?)", (run_id,key,row[0],encode(payload),now))
        return run_id

    def enqueue(self, key, payload):
        validate_id(key)
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            run_id = self._enqueue(conn,key,payload,time.time())
        LOG.info("Run queued id=%s workflow=%s",run_id,key)
        return run_id

    def claim(self):
        # Η εγγραφή κλειδώνεται πριν από την επιλογή εργασίας για ασφαλή ταυτόχρονη χρήση.
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM runs WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
            if row is None:
                return None
            conn.execute("UPDATE runs SET status='running',started=? WHERE id=?", (time.time(),row["id"]))
            return {"id":row["id"],"workflow":decode(row["snapshot"]),"input":decode(row["input"])}

    def event(self, run_id, step, status, attempt, message=None):
        with self.connection() as conn:
            conn.execute("INSERT INTO events(run_id,at,step_id,status,attempt,message) VALUES(?,?,?,?,?,?)",(run_id,time.time(),step,status,attempt,message))

    def finish(self, run_id, status, output=None, error=None):
        if status not in {"succeeded","failed"}:
            raise ValidationError("Invalid final state")
        with self.connection() as conn:
            conn.execute("UPDATE runs SET status=?,finished=?,output=?,error=? WHERE id=? AND status='running'",(status,time.time(),encode(output) if status=="succeeded" else None,error,run_id))
        LOG.info("Run completed id=%s status=%s",run_id,status)

    @staticmethod
    def _public(row):
        result = dict(row)
        result.pop("snapshot",None)
        for field in ("input","output"):
            if result.get(field) is not None:
                result[field] = decode(result[field])
        return result

    def run(self, run_id):
        validate_id(run_id)
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?",(run_id,)).fetchone()
            if not row:
                raise KeyError("Run not found")
            result = self._public(row)
            result["events"] = [dict(r) for r in conn.execute("SELECT at,step_id,status,attempt,message FROM events WHERE run_id=? ORDER BY seq",(run_id,))]
        return result

    def runs(self, limit=50):
        if not 1 <= limit <= 200:
            raise ValidationError("Limit must be 1–200")
        with self.connection() as conn:
            return [dict(r) for r in conn.execute("SELECT id,workflow_id,status,created,started,finished,error FROM runs ORDER BY created DESC LIMIT ?",(limit,))]

    def cancel(self, run_id):
        validate_id(run_id)
        with self.connection() as conn:
            changed = conn.execute("UPDATE runs SET status='cancelled',finished=? WHERE id=? AND status='queued'",(time.time(),run_id)).rowcount
        if not changed:
            raise ValidationError("Only queued runs can be cancelled")
        LOG.info("Run cancelled id=%s",run_id)

    def abandon(self, run_id):
        # Η ενέργεια προορίζεται μόνο για εργασίες των οποίων ο worker έχει τερματιστεί.
        validate_id(run_id)
        with self.connection() as conn:
            changed = conn.execute("UPDATE runs SET status='interrupted',finished=?,error='Operator marked interrupted' WHERE id=? AND status='running'",(time.time(),run_id)).rowcount
        if not changed:
            raise ValidationError("Only running jobs can be marked interrupted")
        LOG.warning("Run marked interrupted id=%s",run_id)

    def schedule(self,key,seconds,payload):
        validate_id(key)
        if type(seconds) is not int or not 5 <= seconds <= 86400:
            raise ValidationError("Interval must be 5–86400 seconds")
        with self.connection() as conn:
            if not conn.execute("SELECT 1 FROM workflows WHERE id=?",(key,)).fetchone():
                raise KeyError("Workflow not found")
            conn.execute("INSERT INTO schedules VALUES(?,?,?,?,1) ON CONFLICT(workflow_id) DO UPDATE SET seconds=excluded.seconds,input=excluded.input,next_run=excluded.next_run,enabled=1",(key,seconds,encode(payload),time.time()+seconds))
        LOG.info("Schedule enabled workflow=%s interval=%s",key,seconds)

    def disable_schedule(self,key):
        validate_id(key)
        with self.connection() as conn:
            if not conn.execute("UPDATE schedules SET enabled=0 WHERE workflow_id=?",(key,)).rowcount:
                raise KeyError("Schedule not found")
        LOG.info("Schedule disabled workflow=%s",key)

    def schedules(self):
        with self.connection() as conn:
            return [dict(r) | {"input":decode(r["input"])} for r in conn.execute("SELECT * FROM schedules ORDER BY workflow_id")]

    def tick(self, now=None):
        now = time.time() if now is None else now
        queued = []
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM schedules WHERE enabled=1 AND next_run<=? ORDER BY next_run",(now,)).fetchall()
            for row in rows:
                key=row["workflow_id"]
                # Δεν συσσωρεύονται πολλαπλές εκτελέσεις του ίδιου προγραμματισμού.
                if not conn.execute("SELECT 1 FROM runs WHERE workflow_id=? AND status IN ('queued','running')",(key,)).fetchone():
                    if conn.execute("SELECT COUNT(*) FROM runs WHERE status IN ('queued','running')").fetchone()[0] >= 1000:
                        break
                    queued.append(self._enqueue(conn,key,decode(row["input"]),now))
                conn.execute("UPDATE schedules SET next_run=? WHERE workflow_id=?",(now+row["seconds"],key))
        if queued:
            LOG.info("Scheduled runs queued count=%s",len(queued))
        return queued

    def dashboard(self, now=None):
        # Οι συνολικοί δείκτες υπολογίζονται στη βάση χωρίς φόρτωση όλων των εκτελέσεων.
        today=datetime.fromtimestamp(time.time() if now is None else now,timezone.utc).date()
        dates=[(today-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]
        with self.connection() as conn:
            row=conn.execute("""SELECT COUNT(*) total,
                COUNT(CASE WHEN status='succeeded' THEN 1 END) succeeded,
                COUNT(CASE WHEN status='failed' THEN 1 END) failed,
                COUNT(CASE WHEN status IN ('queued','running') THEN 1 END) active,
                AVG(CASE WHEN status IN ('succeeded','failed') AND finished>=started THEN finished-started END) average
                FROM runs""").fetchone()
            counts=dict(conn.execute("SELECT date(created,'unixepoch'), COUNT(*) FROM runs WHERE date(created,'unixepoch') BETWEEN ? AND ? GROUP BY 1",(dates[0],dates[-1])))
        result=dict(row)
        completed=result['succeeded']+result['failed']
        result['rate']=100*result['succeeded']/completed if completed else None
        result['days']=[{'date':day,'total':counts.get(day,0)} for day in dates]
        return result

    def step_states(self, body):
        # Δεν εμφανίζονται καταστάσεις από παλαιότερη ή διαφορετική έκδοση workflow.
        with self.connection() as conn:
            row=conn.execute("SELECT id,snapshot FROM runs WHERE workflow_id=? ORDER BY created DESC,id DESC LIMIT 1",(body['id'],)).fetchone()
            if row is None or decode(row['snapshot']) != body:
                return {}
            return {r['step_id']:r['status'] for r in conn.execute("SELECT step_id,status FROM events WHERE run_id=? AND step_id IS NOT NULL ORDER BY seq",(row['id'],))}
