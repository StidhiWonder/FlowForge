import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from flowforge.api import create_app
from flowforge.cli import main
from flowforge.engine import Engine, StepRegistry, TransientError, Worker
from flowforge.models import ValidationError, encode, validate_workflow
from flowforge.store import Store


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWFORGE_HOME", str(tmp_path))
    return Store(tmp_path / "test.db")


def workflow(steps=None):
    return {"id":"test", "name":"Test", "steps":steps or [{"id":"first","type":"set","config":{"value":"{{input}}"}}]}


def step(kind,config,retries=0):
    return {"id":"first","type":kind,"config":config,"retries":retries}


@pytest.mark.parametrize("body",[{}, {"id":"../bad","name":"Bad","steps":[]}, {"id":"x","name":"X","steps":[]},workflow([step("exec",{})]),workflow([step("set",{},4)]),workflow([step("set",{}),step("set",{})])])
def test_invalid_workflows(body):
    with pytest.raises(ValidationError):
        validate_workflow(body)


def test_json_limit():
    with pytest.raises(ValidationError):
        encode("x"*262144)


def test_nonfinite_json():
    with pytest.raises(ValidationError):
        encode(float("nan"))


def test_persistent_store(db):
    db.save(workflow())
    assert Store(db.path).get("test")==workflow()
    assert len(db.workflows())==1


def test_execution_history(db):
    db.save(workflow())
    run=db.enqueue("test",{"x":42})
    assert Engine(db).run_once()==run
    result=db.run(run)
    assert result["status"]=="succeeded" and result["output"]=={"first":{"x":42}}
    assert [e["status"] for e in result["events"]]==["running","succeeded"]


def test_snapshot_is_immutable(db):
    db.save(workflow())
    run=db.enqueue("test",123)
    db.save(workflow([step("set",{"value":999})]))
    Engine(db).run_once()
    assert db.run(run)["output"]["first"]==123


def test_concurrent_claim(db):
    db.save(workflow())
    ids={db.enqueue("test",i) for i in range(20)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        claimed=list(pool.map(lambda _:db.claim(),range(24)))
    found=[x["id"] for x in claimed if x]
    assert len(found)==20 and set(found)==ids


def test_cancellation(db):
    db.save(workflow())
    run=db.enqueue("test",{})
    db.cancel(run)
    assert db.run(run)["status"]=="cancelled"
    assert Engine(db).run_once() is None
    with pytest.raises(ValidationError):
        db.cancel(run)


def test_manual_interruption(db):
    db.save(workflow())
    run=db.enqueue("test",{})
    db.claim()
    db.abandon(run)
    assert db.run(run)["status"]=="interrupted"


def test_schedule_persistence_and_no_overlap(db):
    db.save(workflow())
    db.schedule("test",5,{"x":1})
    due=db.schedules()[0]["next_run"]
    assert db.tick(due-1)==[]
    ids=Store(db.path).tick(due)
    assert len(ids)==1 and db.tick(due+5)==[]
    Engine(db).run_once()
    assert len(db.tick(due+10))==1
    db.disable_schedule("test")
    assert db.tick(due+100)==[]


def test_concurrent_scheduler(db):
    db.save(workflow())
    db.schedule("test",5,{})
    due=db.schedules()[0]["next_run"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        batches=list(pool.map(lambda _:db.tick(due),range(8)))
    assert sum(map(len,batches))==1


def test_template():
    registry=StepRegistry({})
    assert registry.execute(step("template",{"text":"Hello {{input.name}}"}),{"input":{"name":"Ada"}})=="Hello Ada"


def test_select():
    assert StepRegistry({}).execute(step("select",{"value":{"a":[1,2]},"path":"a.1"}),{})==2


def test_csv():
    assert StepRegistry({}).execute(step("csv_summary",{"text":"id,name\n1,A\n2,B"}),{})=={"columns":["id","name"],"rows":2}


@pytest.mark.parametrize("kind,config",[("csv_summary",{"text":"a,b\n1"}),("assert_equal",{"left":1,"right":2}),("http_get",{"endpoint":"unknown"}),("set",{"value":"{{input.missing}}"}),("delay",{"seconds":6})])
def test_failure_handling(db,kind,config):
    db.save(workflow([step(kind,config,2)]))
    run=db.enqueue("test",{})
    Engine(db,StepRegistry({})).run_once()
    result=db.run(run)
    assert result["status"]=="failed" and len(result["events"])==2


def test_retry(db,monkeypatch):
    registry=StepRegistry({})
    attempts=[]
    def flaky(config):
        attempts.append(config)
        if len(attempts)==1:
            raise TransientError("Temporary failure")
        return 42
    registry.handlers["set"]=flaky
    monkeypatch.setattr("flowforge.engine.time.sleep",lambda _:None)
    db.save(workflow([step("set",{},1)]))
    run=db.enqueue("test",{})
    Engine(db,registry).run_once()
    result=db.run(run)
    assert result["output"]["first"]==42
    assert [e["status"] for e in result["events"]]==["running","retrying","running","succeeded"]


def test_http_url_restricted(db):
    registry=StepRegistry({"bad":"http://localhost"})
    db.save(workflow([step("http_get",{"endpoint":"bad"})]))
    run=db.enqueue("test",{})
    Engine(db,registry).run_once()
    assert db.run(run)["status"]=="failed"


def test_worker(db):
    import time
    db.save(workflow())
    run=db.enqueue("test",1)
    worker=Worker(db)
    worker.start()
    try:
        deadline=time.monotonic()+3
        while db.run(run)["status"] in {"queued","running"} and time.monotonic()<deadline:
            time.sleep(.02)
        assert db.run(run)["status"]=="succeeded"
    finally:
        assert worker.stop()


def test_cli_demo(db,capsys):
    assert main(["--db",str(db.path),"demo"])==0
    result=json.loads(capsys.readouterr().out)
    assert result["output"]["csv"]["rows"]==2


@pytest.fixture
def client(db):
    with TestClient(create_app(db,api_key="test-key-1234567890",start_worker=False)) as c:
        yield c


HEADERS={"X-API-Key":"test-key-1234567890"}


def test_api_auth(client):
    assert client.get("/health").status_code==200
    assert client.get("/workflows").status_code==401
    assert client.get("/workflows",headers=HEADERS).json()==[]


def test_api_workflow_and_webhook(client,db):
    assert client.put("/workflows/test",json=workflow(),headers=HEADERS).status_code==200
    response=client.post("/webhooks/test",json={"x":1},headers=HEADERS)
    assert response.status_code==202
    run=response.json()["run_id"]
    Engine(db).run_once()
    assert client.get(f"/runs/{run}",headers=HEADERS).json()["output"]=={"first":{"x":1}}


def test_api_limits(client):
    assert client.post("/webhooks/test",content=b"a"*262145,headers=HEADERS).status_code==413
    assert client.put("/workflows/wrong",json=workflow(),headers=HEADERS).status_code==400
    assert client.get("/workflows/missing",headers=HEADERS).status_code==404


def test_api_schedule_cancel(client,db):
    db.save(workflow())
    assert client.put("/schedules/test",json={"seconds":5,"input":{}},headers=HEADERS).status_code==200
    assert client.get("/schedules",headers=HEADERS).json()[0]["enabled"]==1
    assert client.delete("/schedules/test",headers=HEADERS).status_code==200
    run=db.enqueue("test",{})
    assert client.post(f"/runs/{run}/cancel",headers=HEADERS).status_code==200


def test_api_requires_key(db):
    with pytest.raises(ValueError):
        create_app(db,api_key="short")
