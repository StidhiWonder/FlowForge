"""Έλεγχοι ασφαλείας για το τοπικό FlowForge, χωρίς εξωτερικές κλήσεις δικτύου."""

import io
import secrets
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from flowforge.api import create_app
from flowforge.engine import Engine, NoRedirect, StepError, StepRegistry
from flowforge.models import MAX_BYTES, ValidationError, validate_workflow
from flowforge.store import Store


class TestSecurity:
    @pytest.fixture
    def lab(self, tmp_path, monkeypatch):
        # Κάθε έλεγχος χρησιμοποιεί ανεξάρτητη βάση και τυχαίο κλειδί.
        monkeypatch.setenv("FLOWFORGE_HOME", str(tmp_path))
        db = Store(tmp_path / "security.db")
        key = secrets.token_hex(24)
        with TestClient(create_app(db, api_key=key, start_worker=False)) as client:
            yield db, client, {"X-API-Key": key}

    @staticmethod
    def workflow(kind="set", config=None):
        return {
            "id": "security_lab", "name": "Security lab",
            "steps": [{"id": "first", "type": kind,
                       "config": {"value": "{{input}}"} if config is None else config}],
        }

    def test_sec01_all_protected_routes(self, lab):
        db, client, headers = lab
        db.save(self.workflow())
        run = db.enqueue("security_lab", {})
        db.schedule("security_lab", 5, {})
        routes = [
            ("GET", "/workflows", None),
            ("GET", "/workflows/security_lab", None),
            ("PUT", "/workflows/security_lab", self.workflow()),
            ("POST", "/workflows/security_lab/runs", {}),
            ("POST", "/webhooks/security_lab", {}),
            ("GET", "/runs", None),
            ("GET", f"/runs/{run}", None),
            ("POST", f"/runs/{run}/cancel", {}),
            ("GET", "/schedules", None),
            ("PUT", "/schedules/security_lab", {"seconds": 10}),
            ("DELETE", "/schedules/security_lab", None),
        ]
        for method, path, body in routes:
            for auth in ({}, {"X-API-Key": "invalid-key"}):
                assert client.request(method, path, headers=auth, json=body).status_code == 401
        assert client.get("/health").status_code == 200
        assert client.get("/workflows", headers=headers).status_code == 200
        assert len(db.runs()) == 1 and db.run(run)["status"] == "queued"
        assert db.schedules()[0]["seconds"] == 5
        assert db.schedules()[0]["enabled"] == 1

    def test_sec02_short_key(self, lab):
        db, _, _ = lab
        with pytest.raises(ValueError):
            create_app(db, api_key="short", start_worker=False)

    def test_sec03_sql_values_are_data(self, lab):
        db, client, headers = lab
        payload = "O'Reilly; SELECT 1; --"
        body = self.workflow()
        body["name"] = payload
        assert client.put("/workflows/security_lab", json=body, headers=headers).status_code == 200
        assert db.get("security_lab")["name"] == payload
        with pytest.raises(ValidationError):
            db.get("x' OR '1'='1")
        run = db.enqueue("security_lab", {"text": payload})
        Engine(db, StepRegistry({})).run_once()
        assert db.run(run)["output"]["first"] == {"text": payload}
        assert len(db.workflows()) == 1

    def test_sec04_unsupported_step_types(self, lab):
        db, client, headers = lab
        for kind in ("exec", "shell", "python", "eval"):
            assert client.put("/workflows/security_lab", json=self.workflow(kind), headers=headers).status_code == 400
        assert db.workflows() == []

    def test_sec05_workflow_validation(self):
        for update in ({"id": "../lab"}, {"steps": []}, {"steps": [{"id": "x", "type": "set", "retries": 4}]}):
            with pytest.raises(ValidationError):
                validate_workflow(self.workflow() | update)
        with pytest.raises(ValidationError):
            validate_workflow(self.workflow("set", {"value": "x" * MAX_BYTES}))

    def test_sec06_endpoint_allowlist(self):
        registry = StepRegistry({"approved": "https://example.invalid/data"})
        # Δεν επιτρέπεται η παράκαμψη της λίστας με URL από το workflow.
        with patch("flowforge.engine.urllib.request.build_opener") as opener:
            for endpoint in ("https://example.invalid/data", "unconfigured"):
                with pytest.raises(StepError, match="not configured"):
                    registry.http_get({"endpoint": endpoint})
            opener.assert_not_called()

    def test_sec07_https_configuration(self):
        for url in ("http://example.invalid", "file:///example", "https://user:pass@example.invalid", "https://example.invalid/#fragment"):
            with patch("flowforge.engine.urllib.request.build_opener") as opener:
                with pytest.raises(StepError, match="HTTPS"):
                    StepRegistry({"test": url}).http_get({"endpoint": "test"})
                opener.assert_not_called()

    def test_sec08_redirect_and_proxy_policy(self):
        # Προσομοιώνεται απάντηση HTTP χωρίς να ανοίξει πραγματική σύνδεση.
        url = "https://example.invalid/data"
        handler = NoRedirect()
        assert handler.redirect_request(urllib.request.Request(url), None, 302, "Found", {}, "https://other.invalid") is None
        with patch("flowforge.engine.urllib.request.build_opener") as builder:
            builder.return_value.open.side_effect = urllib.error.HTTPError(url, 302, "Found", {}, None)
            with pytest.raises(StepError, match="rejected"):
                StepRegistry({"approved": url}).http_get({"endpoint": "approved"})
            handlers = builder.call_args.args
            assert any(isinstance(h, NoRedirect) for h in handlers)
            assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in handlers)
            assert builder.return_value.open.call_count == 1

    def test_sec09_http_response_bound(self):
        with patch("flowforge.engine.urllib.request.build_opener") as builder:
            builder.return_value.open.return_value = io.BytesIO(b"x" * (MAX_BYTES + 1))
            with pytest.raises(StepError, match="too large"):
                StepRegistry({"approved": "https://example.invalid"}).http_get({"endpoint": "approved"})

    def test_sec10_request_limits(self, lab):
        db, client, headers = lab
        db.save(self.workflow())
        assert client.post("/webhooks/security_lab", content=b"x" * (MAX_BYTES + 1), headers=headers).status_code == 413
        assert client.get("/runs?limit=201", headers=headers).status_code == 400
        assert db.runs() == []

    def test_sec11_error_sanitization_and_recovery(self, lab, caplog):
        db, client, headers = lab
        secret = "SYNTHETIC_SECRET_MARKER_123"
        db.save(self.workflow("http_get", {"endpoint": "approved"}))
        run = db.enqueue("security_lab", {})
        registry = StepRegistry({"approved": "https://example.invalid"})
        with patch("flowforge.engine.urllib.request.build_opener") as builder:
            builder.return_value.open.side_effect = urllib.error.URLError(secret)
            Engine(db, registry).run_once()
        response = client.get(f"/runs/{run}", headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "failed"
        assert secret not in response.text and secret not in caplog.text
        assert headers["X-API-Key"] not in caplog.text
        db.save(self.workflow())
        run = db.enqueue("security_lab", {"ok": True})
        Engine(db, StepRegistry({})).run_once()
        assert db.run(run)["status"] == "succeeded"

    def test_sec12_missing_resources(self, lab):
        db, client, headers = lab
        assert client.get("/workflows/missing", headers=headers).status_code == 404
        assert client.get("/runs/missing", headers=headers).status_code == 404
        assert client.post("/webhooks/missing", json={}, headers=headers).status_code == 404
        assert db.runs() == []
