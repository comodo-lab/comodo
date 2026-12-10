import json
import os
import sys
from types import SimpleNamespace

import pytest

import src.heartbeats as hb
import src.top_matter as tm
from src.config_loader import UiConfig


@pytest.fixture(autouse=True)
def reset_heartbeats(monkeypatch):
    monkeypatch.setattr(hb, "_timeout", 5)
    monkeypatch.setattr(hb, "_sources", [])
    monkeypatch.setattr(hb, "_counter", 0)
    monkeypatch.setattr(hb, "_latest", {})


def receive(topic, payload, at, monkeypatch):
    monkeypatch.setattr(hb.time, "time", lambda: at)
    msg = SimpleNamespace(topic=topic, payload=json.dumps(payload).encode())
    hb.on_heartbeat(None, msg, None)


class TestSources:
    def test_instruments_then_spcs(self, sample_config_with_pid):
        config = UiConfig(sample_config_with_pid).config
        assert hb.get_sources(config) == [
            {
                "topic": "instruments/test_sensor/heartbeat",
                "label": "test_sensor",
                "kind": "instrument",
            },
            {
                "topic": "instruments/test_spc/heartbeat",
                "label": "test_spc",
                "kind": "instrument",
            },
            {
                # Matches the spc_id used by setpoint_controller.py
                "topic": "setpoint_controllers/test_sensor-value--test_spc-output/heartbeat",
                "label": "test_sensor/value → test_spc/output",
                "kind": "spc",
            },
        ]


class TestSnapshot:
    def test_stores_latest_and_counts(self, monkeypatch):
        receive("controller/heartbeat", {"state": "idle"}, 100, monkeypatch)
        receive("controller/heartbeat", {"state": "running"}, 101, monkeypatch)
        data = hb.snapshot(now=101)
        assert data["counter"] == 2
        assert data["heartbeats"]["controller/heartbeat"] == {
            "payload": {"state": "running"},
            "received": 101,
        }
        assert data["stale"] == []

    def test_invalid_json_ignored(self):
        msg = SimpleNamespace(topic="controller/heartbeat", payload=b"not json")
        hb.on_heartbeat(None, msg, None)
        assert hb.snapshot()["counter"] == 0

    def test_stale_after_timeout(self, monkeypatch):
        receive("controller/heartbeat", {"state": "idle"}, 100, monkeypatch)
        assert hb.snapshot(now=105)["stale"] == []
        assert hb.snapshot(now=105.1)["stale"] == ["controller/heartbeat"]


class TestGetStatusDisplay:
    def data(self, payload, stale=False):
        topic = "instruments/a/heartbeat"
        return topic, {
            "heartbeats": {topic: {"payload": payload, "received": 0}},
            "stale": [topic] if stale else [],
        }

    def test_known_status(self):
        topic, data = self.data({"state": {"status": "running"}})
        display = tm.get_status_display(data, topic, tm.INSTRUMENT_STATUS_LIST)
        assert display == ("Running", "success")

    def test_safe_stop_status(self):
        topic, data = self.data({"state": {"status": "safe_stop"}})
        display = tm.get_status_display(data, topic, tm.INSTRUMENT_STATUS_LIST)
        assert display == ("Safe stop", "danger")

    @pytest.mark.parametrize(
        "status_list",
        [tm.CONTROLLER_STATUS_LIST, tm.INSTRUMENT_STATUS_LIST, tm.SPC_STATUS_LIST],
    )
    def test_paused_status(self, status_list):
        topic, data = self.data({"state": {"status": "paused"}})
        display = tm.get_status_display(data, topic, status_list)
        assert display == ("Paused", "warning")

    def test_no_heartbeat(self):
        display = tm.get_status_display(
            {"heartbeats": {}, "stale": []}, "x", tm.INSTRUMENT_STATUS_LIST
        )
        assert display == tm.NO_HEARTBEAT

    def test_lost_heartbeat(self):
        topic, data = self.data({"state": {"status": "running"}}, stale=True)
        display = tm.get_status_display(data, topic, tm.INSTRUMENT_STATUS_LIST)
        assert display == tm.LOST_HEARTBEAT

    def test_unknown_status(self):
        topic, data = self.data({"state": {"status": "exploded"}})
        display = tm.get_status_display(data, topic, tm.INSTRUMENT_STATUS_LIST)
        assert display == ("Unknown (exploded)", "secondary")


class TestExperimentPaused:
    def data(self, controller=None, instrument=None, stale=()):
        heartbeats = {}
        if controller is not None:
            heartbeats[hb.CONTROLLER_TOPIC] = {
                "payload": {"state": {"status": controller}, "config": {}},
                "received": 0,
            }
        if instrument is not None:
            heartbeats["instruments/a/heartbeat"] = {
                "payload": {"state": {"status": instrument}},
                "received": 0,
            }
        return {"heartbeats": heartbeats, "stale": list(stale)}

    @pytest.mark.parametrize(
        "controller, instrument, expected",
        [
            ("paused", "paused", True),
            ("paused", None, True),
            ("running", "running", False),
            # The controller's heartbeat is trusted while it has one
            ("running", "paused", False),
        ],
    )
    def test_from_controller(self, controller, instrument, expected):
        assert hb.experiment_paused(self.data(controller, instrument)) is expected

    @pytest.mark.parametrize(
        "instrument, expected", [("paused", True), ("running", False)]
    )
    def test_from_instruments_without_controller(self, instrument, expected):
        data = self.data("running", instrument, stale=[hb.CONTROLLER_TOPIC])
        assert hb.experiment_paused(data) is expected
        assert hb.experiment_paused(self.data(None, instrument)) is expected

    def test_stale_instrument(self):
        data = self.data(None, "paused", stale=["instruments/a/heartbeat"])
        assert hb.experiment_paused(data) is False

    def test_no_data(self):
        assert hb.experiment_paused(None) is False


class TestSpcRegulating:
    SPC = "a-b--c-d"

    def data(self, status=None, stale=False):
        topic = hb.spc_topic(self.SPC)
        heartbeats = {}
        if status is not None:
            heartbeats[topic] = {
                "payload": {"state": {"status": status}},
                "received": 0,
            }
        return {"heartbeats": heartbeats, "stale": [topic] if stale else []}

    @pytest.mark.parametrize(
        "status, expected",
        [("adjusting", True), ("idle", True), ("error", True), ("paused", False)],
    )
    def test_from_status(self, status, expected):
        assert hb.spc_regulating(self.data(status), self.SPC) is expected

    def test_state(self):
        assert hb.spc_state(self.data("paused"), self.SPC) == {"status": "paused"}
        assert hb.spc_state(self.data("paused", stale=True), self.SPC) is None
        assert hb.spc_state(None, self.SPC) is None

    def test_no_or_stale_heartbeat(self):
        assert hb.spc_regulating(self.data(), self.SPC) is False
        assert hb.spc_regulating(self.data("adjusting", stale=True), self.SPC) is False
        assert hb.spc_regulating(None, self.SPC) is False
