import csv
import io
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flowforge.models import MAX_BYTES, ValidationError, decode, encode

LOG = logging.getLogger(__name__)
REF = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")


class StepError(Exception):
    pass


class TransientError(StepError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class StepRegistry:
    def __init__(self, endpoints=None):
        self.endpoints = endpoints if endpoints is not None else decode(os.environ.get("FLOWFORGE_ENDPOINTS", "{}"))
        if not isinstance(self.endpoints, dict):
            raise ValidationError("Endpoints must be an object")
        self.handlers = {"set": self.set_value, "template": self.template, "select": self.select,
                         "csv_summary": self.csv_summary, "assert_equal": self.assert_equal,
                         "delay": self.delay, "http_get": self.http_get}

    @staticmethod
    def lookup(context, path):
        value = context
        for segment in path.split("."):
            if isinstance(value, dict) and segment in value:
                value = value[segment]
            elif isinstance(value, list) and segment.isdigit() and len(segment) <= 6 and int(segment) < len(value):
                value = value[int(segment)]
            else:
                raise StepError("Reference not found")
        return value

    def resolve(self, value, context):
        if isinstance(value, str):
            match = REF.fullmatch(value)
            if match:
                return self.lookup(context, match.group(1))
            return REF.sub(lambda m: self.as_text(self.lookup(context,m.group(1))), value)
        if isinstance(value, dict):
            return {k:self.resolve(v,context) for k,v in value.items()}
        if isinstance(value, list):
            return [self.resolve(v,context) for v in value]
        return value

    @staticmethod
    def as_text(value):
        return value if isinstance(value,str) else encode(value)

    @staticmethod
    def set_value(config):
        if "value" not in config:
            raise StepError("set requires value")
        return config["value"]

    @staticmethod
    def template(config):
        value=config.get("text")
        if not isinstance(value,str):
            raise StepError("template requires text")
        return value

    def select(self,config):
        if not isinstance(config.get("path"),str) or "value" not in config:
            raise StepError("select requires value and path")
        return self.lookup(config["value"],config["path"])

    @staticmethod
    def csv_summary(config):
        raw=config.get("text")
        if not isinstance(raw,str):
            raise StepError("csv_summary requires text")
        try:
            reader=csv.reader(io.StringIO(raw),strict=True)
            headers=next(reader,[])
            if not headers or len(headers)!=len(set(headers)) or any(not h for h in headers):
                raise StepError("CSV requires unique nonempty headers")
            count=0
            for row in reader:
                if len(row)!=len(headers):
                    raise StepError("CSV row width mismatch")
                count+=1
            return {"columns":headers,"rows":count}
        except csv.Error as exc:
            raise StepError("Invalid CSV") from exc

    @staticmethod
    def assert_equal(config):
        if not {"left","right"} <= config.keys() or config["left"] != config["right"]:
            raise StepError("Assertion failed")
        return True

    @staticmethod
    def delay(config):
        seconds=config.get("seconds",0)
        if type(seconds) not in (int,float) or not 0 <= seconds <= 5:
            raise StepError("Delay must be 0–5 seconds")
        time.sleep(seconds)
        return {"seconds":seconds}

    def http_get(self,config):
        # Οι διευθύνσεις ορίζονται αποκλειστικά από τον διαχειριστή, όχι από το workflow.
        key=config.get("endpoint")
        if not isinstance(key,str) or key not in self.endpoints:
            raise StepError("HTTP endpoint not configured")
        url=self.endpoints[key]
        if not isinstance(url,str):
            raise StepError("Invalid endpoint configuration")
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise StepError("Endpoint must be an HTTPS URL without credentials or fragment")
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        try:
            with opener.open(urllib.request.Request(url,headers={"User-Agent":"FlowForge/1.0"}),timeout=5) as response:
                data=response.read(MAX_BYTES+1)
                if len(data)>MAX_BYTES:
                    raise StepError("HTTP response too large")
                raw=data.decode("utf-8")
                try:
                    return json.loads(raw)
                except ValueError:
                    return raw
        except urllib.error.HTTPError as exc:
            if exc.code in (408,429,500,502,503,504):
                raise TransientError("Temporary HTTP failure") from exc
            raise StepError("HTTP request rejected") from exc
        except (urllib.error.URLError,TimeoutError) as exc:
            raise TransientError("HTTP connection failed") from exc
        except UnicodeError as exc:
            raise StepError("HTTP response must be UTF-8") from exc

    def execute(self,step,context):
        config=self.resolve(step.get("config",{}),context)
        encode(config)
        result=self.handlers[step["type"]](config)
        encode(result)
        return result


class Engine:
    def __init__(self,store,registry=None):
        self.store=store
        self.registry=registry or StepRegistry()

    def run_once(self):
        job=self.store.claim()
        if job is None:
            return None
        run_id=job["id"]
        context={"input":job["input"],"steps":{}}
        try:
            for step in job["workflow"]["steps"]:
                for attempt in range(1,step.get("retries",0)+2):
                    self.store.event(run_id,step["id"],"running",attempt)
                    try:
                        result=self.registry.execute(step,context)
                        context["steps"][step["id"]]=result
                        encode(context)
                    except TransientError:
                        if attempt>step.get("retries",0):
                            self.store.event(run_id,step["id"],"failed",attempt,"Temporary failure exhausted")
                            raise
                        self.store.event(run_id,step["id"],"retrying",attempt,"Temporary failure")
                        time.sleep(min(2**(attempt-1),4))
                        continue
                    except (StepError,ValidationError):
                        self.store.event(run_id,step["id"],"failed",attempt,"Step rejected")
                        raise
                    self.store.event(run_id,step["id"],"succeeded",attempt)
                    break
            self.store.finish(run_id,"succeeded",context["steps"])
        except (StepError,ValidationError) as exc:
            self.store.finish(run_id,"failed",error=str(exc))
        except Exception:  # noqa: BLE001
            # Το όριο του worker απομονώνει απρόβλεπτες εξαιρέσεις χωρίς διαρροή δεδομένων.
            LOG.error("Unexpected workflow failure id=%s",run_id)
            self.store.finish(run_id,"failed",error="Unexpected execution failure")
        return run_id


class Worker:
    def __init__(self,store,registry=None):
        self.engine=Engine(store,registry)
        self.stop_event=threading.Event()
        self.thread=None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread=threading.Thread(target=self.loop,name="flowforge-worker",daemon=True)
        self.thread.start()
        LOG.info("Worker started")

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.engine.store.tick()
                if self.engine.run_once() is None:
                    self.stop_event.wait(.4)
            except Exception:  # noqa: BLE001
                # Μια προσωρινή αποτυχία αποθήκευσης δεν τερματίζει την υπηρεσία.
                LOG.error("Worker iteration failed")
                self.stop_event.wait(1)

    def stop(self,timeout=2):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout)
        LOG.info("Worker stop requested")
        return not self.thread or not self.thread.is_alive()
