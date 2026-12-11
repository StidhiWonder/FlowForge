import argparse
import json
import logging
import time
from pathlib import Path

from flowforge import __version__
from flowforge.engine import Engine, Worker
from flowforge.models import ValidationError, decode
from flowforge.paths import resource_path, setup_logging
from flowforge.store import Store
from flowforge.presentation import load_template, templates

LOG=logging.getLogger(__name__)


class CLI:
    def parser(self):
        p=argparse.ArgumentParser(prog="flowforge",description="Persistent workflow automation")
        p.add_argument("--version",action="version",version=__version__)
        p.add_argument("--db",type=Path,help="Override database path")
        sub=p.add_subparsers(dest="command",required=True)
        for name in ("gui","list","worker","demo","schedules","dashboard","templates"):
            sub.add_parser(name)
        q=sub.add_parser("template")
        q.add_argument("name")
        q=sub.add_parser("save")
        q.add_argument("file",type=Path)
        q=sub.add_parser("show")
        q.add_argument("id")
        for name in ("enqueue","run","schedule"):
            q=sub.add_parser(name)
            q.add_argument("id")
            q.add_argument("--input",default="{}")
            q.add_argument("--input-file",type=Path)
            if name=="schedule":
                q.add_argument("--seconds",type=int,required=True)
        q=sub.add_parser("history")
        q.add_argument("--limit",type=int,default=50)
        for name in ("status","cancel","disable-schedule","abandon"):
            q=sub.add_parser(name)
            q.add_argument("id")
            if name=="abandon":
                q.add_argument("--confirm-worker-stopped",action="store_true",required=True)
        q=sub.add_parser("serve")
        q.add_argument("--host",default="127.0.0.1")
        q.add_argument("--port",type=int,default=8000)
        return p

    @staticmethod
    def output(obj):
        print(json.dumps(obj,ensure_ascii=True,indent=2))

    def run(self,argv=None):
        args=self.parser().parse_args(argv)
        setup_logging()
        LOG.info("Command started name=%s",args.command)
        try:
            db=Store(args.db)
            cmd=args.command
            if cmd=="gui":
                from flowforge.gui import launch
                launch(db)
            elif cmd=="serve":
                import uvicorn
                from flowforge.api import create_app
                uvicorn.run(create_app(db),host=args.host,port=args.port,access_log=False)
            elif cmd=="worker":
                worker=Worker(db)
                worker.start()
                try:
                    while True:
                        time.sleep(1)
                except KeyboardInterrupt:
                    worker.stop()
            elif cmd=="save":
                self.output(db.save(decode(args.file.read_text(encoding="utf-8-sig"))))
            elif cmd=="show":
                self.output(db.get(args.id))
            elif cmd=="list":
                self.output(db.workflows())
            elif cmd=="dashboard":
                self.output(db.dashboard())
            elif cmd=="templates":
                self.output(list(templates()))
            elif cmd=="template":
                body,payload=load_template(args.name)
                self.output({"workflow":body,"input":payload})
            elif cmd=="history":
                self.output(db.runs(args.limit))
            elif cmd=="status":
                self.output(db.run(args.id))
            elif cmd=="cancel":
                db.cancel(args.id)
                self.output({"status":"cancelled"})
            elif cmd=="abandon":
                db.abandon(args.id)
                self.output({"status":"interrupted"})
            elif cmd=="schedules":
                self.output(db.schedules())
            elif cmd=="disable-schedule":
                db.disable_schedule(args.id)
                self.output({"status":"disabled"})
            elif cmd in {"demo","run","enqueue","schedule"}:
                if cmd=="demo":
                    body=decode(resource_path("flowforge/assets/order_demo.json").read_text(encoding="utf-8"))
                    key=body["id"]
                    try:
                        db.get(key)
                    except KeyError:
                        db.save(body)
                    payload={"customer":"Demo Customer","amount":125,"csv":"id,total\n1,125\n2,50"}
                else:
                    key=args.id
                    payload=decode(args.input_file.read_text(encoding="utf-8-sig") if args.input_file else args.input)
                if cmd=="schedule":
                    db.schedule(key,args.seconds,payload)
                    self.output({"status":"enabled"})
                else:
                    run_id=db.enqueue(key,payload)
                    if cmd=="enqueue":
                        self.output({"run_id":run_id,"status":"queued"})
                    else:
                        engine=Engine(db)
                        while db.run(run_id)["status"] in {"queued","running"}:
                            if engine.run_once() is None:
                                time.sleep(.2)
                        result=db.run(run_id)
                        self.output(result)
                        return 0 if result["status"]=="succeeded" else 1
            return 0
        except (ValidationError,KeyError,ValueError,OSError,ImportError) as exc:
            LOG.error("Command failed type=%s",type(exc).__name__)
            print(str(exc) if isinstance(exc,(ValidationError,KeyError,ValueError)) else "Operation failed; check dependencies and paths.")
            return 1


def main(argv=None):
    return CLI().run(argv)
