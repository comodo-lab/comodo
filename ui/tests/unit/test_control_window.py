import os
import sys

import json
from unittest.mock import MagicMock

import pytest
from dash import no_update
from dash.exceptions import PreventUpdate

# utils.influx_query reads these at import time
for var in ("INFLUX_TOKEN", "INFLUX_ORG", "INFLUX_BUCKET"):
    os.environ.setdefault(var, "test")

import src.control_window as cw
import src.heartbeats as hb
import src.saved_configs as sc
import src.spc_setup as spc

NOW = 1000.0


@pytest.fixture(autouse=True)
def fixed_time(monkeypatch):
    monkeypatch.setattr(cw.time, "time", lambda: NOW)


def heartbeats(state, experiment_id=None, stale=False):
    return {
        "heartbeats": {
            hb.CONTROLLER_TOPIC: {
                "payload": {
                    "state": {"status": state},
                    "config": {"experiment_id": experiment_id},
                },
                "received": NOW,
            }
        },
        "stale": [hb.CONTROLLER_TOPIC] if stale else [],
    }


def label(output):
    """The button text, without its icon or spinner."""
    return output[0][-1].children


def icon(output):
    return output[0][0].className


class TestButtonStates:
    def test_idle_starts(self):
        out = cw.update_experiment_button(heartbeats("idle"), None)
        assert label(out) == "Start experiment"
        assert "bi-play-circle" in icon(out)
        assert out[1:] == ("success", None, False)

    def test_running_stops(self):
        out = cw.update_experiment_button(heartbeats("running", "exp-7"), None)
        assert label(out) == "Stop experiment exp-7"
        assert "bi-stop-circle" in icon(out)
        assert out[1:] == ("danger", "exp-7", False)

    def test_awaiting_instruments_can_stop(self):
        out = cw.update_experiment_button(
            heartbeats("awaiting_instruments", "exp-7"), None
        )
        assert out[2:] == ("exp-7", False)

    @pytest.mark.parametrize("state", ["validating", "stopping"])
    def test_transitions_busy(self, state):
        out = cw.update_experiment_button(heartbeats(state, "exp-7"), None)
        assert label(out) == f"{state.capitalize()} experiment"
        assert out[2:] == (None, True)

    def test_no_heartbeat(self):
        out = cw.update_experiment_button(heartbeats("idle", stale=True), None)
        assert label(out) == "No controller heartbeat"
        assert out[1:] == ("secondary", None, True)


class TestAfterClick:
    def click(self, state, experiment_id=None, ago=1):
        return {"state": [state, experiment_id], "time": NOW - ago}

    def test_waits_while_state_unchanged(self):
        with pytest.raises(PreventUpdate):
            cw.update_experiment_button(heartbeats("idle"), self.click("idle"))

    def test_updates_when_state_changes(self):
        out = cw.update_experiment_button(heartbeats("validating"), self.click("idle"))
        assert label(out) == "Validating experiment"

    def test_gives_up_after_timeout(self):
        click = self.click("idle", ago=cw.CLICK_TIMEOUT)
        out = cw.update_experiment_button(heartbeats("idle"), click)
        assert label(out) == "Start experiment"
        assert out[1:] == ("success", None, False)


class TestReset:
    @pytest.mark.parametrize(
        "data, disabled",
        [
            (heartbeats("idle"), False),
            (heartbeats("running", "exp-7"), True),
            (heartbeats("idle", stale=True), True),
            ({"heartbeats": {}, "stale": []}, True),
        ],
    )
    def test_enabled_only_while_idle(self, data, disabled):
        assert cw.update_reset_button(data) is disabled

    def test_confirm_ignores_render(self):
        with pytest.raises(PreventUpdate):
            cw.confirm_reset(None)

    def test_asks_for_confirmation(self):
        assert cw.confirm_reset(1) is True

    def test_publishes_reset_once_confirmed(self, monkeypatch):
        publisher = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: publisher)

        assert cw.reset(1) is True

        publisher.publish.assert_called_once_with(
            "ui/reset", json.dumps({"source": "ui"})
        )

    def test_reset_ignores_render(self, monkeypatch):
        publisher = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: publisher)

        with pytest.raises(PreventUpdate):
            cw.reset(None)

        publisher.publish.assert_not_called()


class TestStartExperiment:
    SPC_ID = "s-v--a-o"
    GAINS = {"k_p": 10.0, "k_i": 1.0, "k_d": 0.1, "k_aw": 0.05, "k_df": 0.01}

    @pytest.fixture
    def publisher(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sc, "DATA_DIR", str(tmp_path))
        mock = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: mock)
        return mock

    def start(self, spcs):
        meta = {"file": None, "name": "test", "saved_name": "test", "saved": None}
        return cw.start_experiment(
            [{"id": "x", "time": 0, "s/v": 1, "s/v_profile": "linear"}],
            [{"name": "s/v", "key": "tolerance", "value": 1}],
            [{"name": "resolution", "value": 2}],
            spcs,
            *[dict(meta) for _ in sc.KINDS],
        )

    def test_sends_spc_config(self, publisher, tmp_path):
        out = self.start([{"name": self.SPC_ID, **self.GAINS}])

        topic, payload = publisher.publish.call_args.args
        assert topic == "ui/start"
        experiment = json.loads(payload)
        assert experiment["config"] == {
            "resolution": 2,
            "instruments": {"s": {"v": {"tolerance": 1}}},
            "spcs": {
                self.SPC_ID: {
                    "pid": {**self.GAINS, "max_rate": None},
                    "disable_on_pause": True,
                }
            },
        }
        # A version of each kind is saved and linked from the run, including spcs
        assert len(out) == 1 + len(sc.KINDS)
        assert out[-1]["saved"] == [{"name": self.SPC_ID, **self.GAINS}]
        assert len(list((tmp_path / "runs").iterdir())) == 1
        assert len(list((tmp_path / "spcs").iterdir())) == 1

    def test_invalid_spc_config_does_not_start(self, publisher):
        out = self.start([{"name": self.SPC_ID, **self.GAINS, "k_p": "abc"}])

        publisher.publish.assert_called_once()
        topic, payload = publisher.publish.call_args.args
        assert topic == "error/ui"
        assert json.loads(payload)["code"] == "spc_setup"
        assert out == (None, *[no_update] * len(sc.KINDS))


class TestPauseButton:
    def test_running_pauses(self):
        out = cw.update_pause_button(heartbeats("running", "exp-7"))
        assert label(out) == "Pause experiment"
        assert "bi-pause-circle" in icon(out)
        assert out[1:] == ("warning", False)

    def test_paused_resumes(self):
        out = cw.update_pause_button(heartbeats("paused", "exp-7"))
        assert label(out) == "Resume experiment"
        assert "bi-play-circle" in icon(out)
        assert out[1:] == ("success", False)

    @pytest.mark.parametrize(
        "data",
        [
            heartbeats("idle"),
            heartbeats("awaiting_instruments", "exp-7"),
            heartbeats("stopping", "exp-7"),
            heartbeats("running", "exp-7", stale=True),
            {"heartbeats": {}, "stale": []},
        ],
    )
    def test_disabled_otherwise(self, data):
        out = cw.update_pause_button(data)
        assert label(out) == "Pause experiment"
        assert out[1:] == ("secondary", True)

    @pytest.fixture
    def publisher(self, monkeypatch):
        mock = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: mock)
        return mock

    @pytest.mark.parametrize(
        "state, topic", [("running", "ui/pause"), ("paused", "ui/resume")]
    )
    def test_publishes(self, publisher, state, topic):
        assert cw.pause_or_resume(1, heartbeats(state, "exp-7")) is True
        publisher.publish.assert_called_once_with(
            topic, json.dumps({"experiment_id": "exp-7"})
        )

    @pytest.mark.parametrize(
        "n_clicks, data",
        [
            (None, heartbeats("running", "exp-7")),
            (1, heartbeats("idle")),
            (1, heartbeats("running", "exp-7", stale=True)),
        ],
    )
    def test_ignores(self, publisher, n_clicks, data):
        with pytest.raises(PreventUpdate):
            cw.pause_or_resume(n_clicks, data)
        publisher.publish.assert_not_called()


class TestStopWhilePaused:
    def test_paused_can_stop(self):
        out = cw.update_experiment_button(heartbeats("paused", "exp-7"), None)
        assert label(out) == "Stop experiment exp-7"
        assert out[1:] == ("danger", "exp-7", False)


FURNACE_HB = "instruments/furnace/heartbeat"


def with_furnace(data, setpoint=None, status="paused"):
    """Adds a furnace heartbeat (temperature at 24.5) to the heartbeats."""
    data["heartbeats"][FURNACE_HB] = {
        "payload": {
            "state": {"status": status, "measurements": {"temperature": 24.5}},
            "setpoints": {} if setpoint is None else {"temperature": setpoint},
            "config": {},
        },
        "received": NOW,
    }
    return data


class TestToggleManualControl:
    IDS = [{"type": "control-slider", "index": "furnace/temperature"}]

    def test_ignores_render(self):
        with pytest.raises(PreventUpdate):
            cw.toggle_manual_control(0, False, heartbeats("paused", "exp-7"), self.IDS)

    def test_opens_at_current_setpoints(self):
        data = with_furnace(heartbeats("paused", "exp-7"), setpoint=30)
        is_open, children, color, values = cw.toggle_manual_control(
            1, False, data, self.IDS
        )
        assert is_open
        assert children[-1].children == "Hide Manual Control"
        assert "bi-sliders" in children[0].className
        assert color == "warning"
        assert values == [30]

    def test_opens_without_setpoint(self):
        data = heartbeats("paused", "exp-7")
        *_, values = cw.toggle_manual_control(1, False, data, self.IDS)
        assert values == [no_update]

    def test_closes(self):
        data = with_furnace(heartbeats("paused", "exp-7"), setpoint=30)
        is_open, children, color, values = cw.toggle_manual_control(
            2, True, data, self.IDS
        )
        assert not is_open
        assert children[-1].children == "Take Manual Control"
        # Still paused, so it can be opened again
        assert color == cw.TOGGLE_ENABLED_COLOR
        # The sliders are left as they are
        assert values == [no_update]


class TestUpdateManualToggle:
    def test_enabled_while_paused(self):
        out = cw.update_manual_toggle(heartbeats("paused", "exp-7"), True)
        assert out == (False, no_update, no_update, no_update)

    def test_blue_while_paused_and_closed(self):
        out = cw.update_manual_toggle(heartbeats("paused", "exp-7"), False)
        assert out == (False, no_update, no_update, cw.TOGGLE_ENABLED_COLOR)

    def test_enabled_from_instruments_without_controller(self):
        data = with_furnace(heartbeats("running", "exp-7", stale=True))
        out = cw.update_manual_toggle(data, False)
        assert out[0] is False

    @pytest.mark.parametrize(
        "data",
        [
            heartbeats("running", "exp-7"),
            heartbeats("idle"),
            heartbeats("idle", stale=True),
        ],
    )
    def test_disabled_otherwise(self, data):
        assert cw.update_manual_toggle(data, False) == (
            True,
            no_update,
            no_update,
            "light",
        )

    def test_closes_when_resumed(self):
        disabled, is_open, children, color = cw.update_manual_toggle(
            heartbeats("running", "exp-7"), True
        )
        assert disabled is True
        assert is_open is False
        assert children[-1].children == "Take Manual Control"
        assert color == "light"


class TestSendManualSetpoint:
    SLIDER = {"type": "control-slider", "index": "furnace/temperature"}

    @pytest.fixture
    def publisher(self, monkeypatch):
        mock = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: mock)
        return mock

    def test_sends_to_instrument(self, publisher):
        out = cw.send_manual_setpoint(1, 30, self.SLIDER, heartbeats("paused", "exp-7"))
        # Shown on the button, disabled, and its timer started to restore it
        assert out == ("Sent 30", "success", True, False, 0)
        publisher.publish.assert_called_once_with(
            "ui/manual_control/instruments/furnace/temperature/setpoint",
            json.dumps({"value": 30}),
        )

    @pytest.mark.parametrize(
        "n_clicks, value, data",
        [
            (None, 30, heartbeats("paused", "exp-7")),
            (1, None, heartbeats("paused", "exp-7")),
            (1, 30, heartbeats("running", "exp-7")),
        ],
    )
    def test_ignores(self, publisher, n_clicks, value, data):
        with pytest.raises(PreventUpdate):
            cw.send_manual_setpoint(n_clicks, value, self.SLIDER, data)
        publisher.publish.assert_not_called()

    def test_restores_button(self):
        assert cw.restore_send_button(1) == (
            cw.SEND_LABEL,
            cw.SEND_COLOR,
            False,
            True,
        )

    def test_restore_ignores_reset_timer(self):
        # n_intervals is set back to 0 when sending
        with pytest.raises(PreventUpdate):
            cw.restore_send_button(0)


class TestManualValues:
    def store(self, stale=(), **heartbeats):
        return {
            "heartbeats": {
                t: {"payload": p, "received": 0} for t, p in heartbeats.items()
            },
            "stale": list(stale),
        }

    FURNACE = "instruments/furnace/heartbeat"
    PRESSURE = "instruments/pressure/heartbeat"
    SPC = "setpoint_controllers/pressure-pressure--mass_flow-mass_flow/heartbeat"

    def instrument(self, variable, measurement, setpoints):
        return {
            "state": {"status": "running", "measurements": {variable: measurement}},
            "setpoints": setpoints,
            "config": {},
        }

    def test_actuator(self):
        data = self.store(
            **{self.FURNACE: self.instrument("temperature", 24.5, {"temperature": 25})}
        )
        assert cw.manual_values(data, "furnace/temperature") == (24.5, 25)

    def test_spc_sensor_setpoint(self):
        data = self.store(
            **{
                self.PRESSURE: self.instrument("pressure", 1.1, {}),
                self.SPC: {
                    "config": {
                        "sensor": "pressure/pressure",
                        "actuator": "mass_flow/mass_flow",
                    },
                    "setpoints": {"sensor_setpoint": 1.5},
                },
            }
        )
        assert cw.manual_values(data, "pressure/pressure") == (1.1, 1.5)

    def test_missing_or_stale(self):
        data = self.store(
            stale=[self.FURNACE],
            **{self.FURNACE: self.instrument("temperature", 24.5, {"temperature": 25})},
        )
        assert cw.manual_values(data, "furnace/temperature") == (None, None)
        assert cw.manual_values(None, "furnace/temperature") == (None, None)

    def test_update_skips_unknown_values(self):
        data = self.store(**{self.FURNACE: self.instrument("temperature", 24.5, {})})
        out = cw.update_control_component(
            data, {"index": "furnace/temperature"}, 0, 100
        )
        assert out == (24.5, cw.TRACK_COLOR, "Measurement: 24.5", "Setpoint: N/A")

    def test_update_shows_setpoint(self):
        data = self.store(
            **{self.FURNACE: self.instrument("temperature", 24.5, {"temperature": 25})}
        )
        value, color, measurement, setpoint = cw.update_control_component(
            data, {"index": "furnace/temperature"}, 0, 100
        )
        assert value == 24.5
        assert color == cw.gauge_color(0, 100, 25)
        assert measurement == "Measurement: 24.5"
        assert setpoint == "Setpoint: 25"

    def test_update_without_measurement(self):
        data = self.store(
            **{self.FURNACE: self.instrument("temperature", None, {"temperature": 25})}
        )
        value, *_ = cw.update_control_component(
            data, {"index": "furnace/temperature"}, 0, 100
        )
        assert value is no_update


class TestGaugeColor:
    def test_no_setpoint(self):
        assert cw.gauge_color(0, 100, None) == cw.TRACK_COLOR

    @pytest.mark.parametrize(
        "setpoint, ranges",
        [
            (
                50,
                {
                    cw.TRACK_COLOR: [0, 49],
                    cw.SETPOINT_COLOR: [49, 51],
                    cw.TRACK_COLOR_AFTER: [51, 100],
                },
            ),
            # Kept within the range at its ends, covering the whole track
            (0, {cw.SETPOINT_COLOR: [0, 2], cw.TRACK_COLOR_AFTER: [2, 100]}),
            (-10, {cw.SETPOINT_COLOR: [0, 2], cw.TRACK_COLOR_AFTER: [2, 100]}),
            (100, {cw.TRACK_COLOR: [0, 98], cw.SETPOINT_COLOR: [98, 100]}),
        ],
    )
    def test_marks_setpoint(self, setpoint, ranges):
        color = cw.gauge_color(0, 100, setpoint)
        assert color["gradient"] is False
        assert color["ranges"] == {k: pytest.approx(v) for k, v in ranges.items()}


class TestControlModes:
    SPC = "pressure-pressure--mass_flow-mass_flow"
    PARAMS = [
        {"name": "furnace/temperature", "min": 0, "max": 1000, "step": 1},
        {
            "name": "pressure/pressure",
            "min": 1,
            "max": 200,
            "step": 1,
            "spc": SPC,
            "actuator": {
                "name": "mass_flow/mass_flow",
                "min": 0,
                "max": 100,
                "step": 1,
            },
        },
    ]

    def ids(self, component, kind):
        """The ids of the components of a type in the layout, in order."""
        found = []

        def walk(c):
            cid = getattr(c, "id", None)
            if isinstance(cid, dict) and cid["type"] == kind:
                found.append(cid)
            children = getattr(c, "children", None)
            for child in children if isinstance(children, list) else [children]:
                if child is not None and not isinstance(child, str):
                    walk(child)

        walk(component)
        return found

    def test_one_row_per_param(self):
        panel = cw.get_manual_panel(self.PARAMS)
        # The sensor's gauge is always there, and the actuator's only for the setpoint controller
        assert [i["index"] for i in self.ids(panel, "control-gauge")] == [
            "furnace/temperature",
            "pressure/pressure",
            "mass_flow/mass_flow",
        ]
        assert self.ids(panel, "control-mode") == [
            {"type": "control-mode", "index": self.SPC, "role": "sensor"},
            {"type": "control-mode", "index": self.SPC, "role": "actuator"},
        ]

    def spc_heartbeat(self, status):
        data = heartbeats("paused", "exp-7")
        data["heartbeats"][f"setpoint_controllers/{self.SPC}/heartbeat"] = {
            "payload": {"state": {"status": status}},
            "received": NOW,
        }
        return data

    def modes(self):
        return self.ids(cw.get_manual_panel(self.PARAMS), "control-mode")

    def test_sensor_while_regulating(self):
        styles = cw.update_control_modes(self.spc_heartbeat("adjusting"), self.modes())
        assert styles == [cw.SHOWN, cw.HIDDEN]

    def test_actuator_while_paused(self):
        styles = cw.update_control_modes(self.spc_heartbeat("paused"), self.modes())
        assert styles == [cw.HIDDEN, cw.SHOWN]

    def test_actuator_without_heartbeat(self):
        styles = cw.update_control_modes(heartbeats("paused", "exp-7"), self.modes())
        assert styles == [cw.HIDDEN, cw.SHOWN]


@pytest.mark.parametrize(
    "value, text",
    [
        (None, "N/A"),
        (305.3, "305.3"),
        (1.0, "1"),
        (2.0757816, "2.076"),
        (4.516e-22, "0"),
    ],
)
def test_reading(value, text):
    assert cw.reading(value) == text


class TestSpcButton:
    SPC = "pressure-pressure--mass_flow-mass_flow"
    BUTTON = {"type": "control-spc", "index": SPC}

    def data(self, status=None, controller="paused", experiment_id="exp-7"):
        data = heartbeats(controller, "exp-7")
        if status is not None:
            data["heartbeats"][f"setpoint_controllers/{self.SPC}/heartbeat"] = {
                "payload": {
                    "state": {"status": status, "experiment_id": experiment_id}
                },
                "received": NOW,
            }
        return data

    @pytest.mark.parametrize(
        "status, label, color, disabled",
        [
            ("adjusting", *cw.SPC_PAUSE, False),
            ("paused", *cw.SPC_ACTIVATE, False),
            (None, *cw.SPC_NO_HEARTBEAT, True),
        ],
    )
    def test_follows_heartbeat(self, status, label, color, disabled):
        out = cw.update_spc_buttons(self.data(status), [self.BUTTON])
        assert out == ([label], [color], [disabled])

    @pytest.fixture
    def publisher(self, monkeypatch):
        mock = MagicMock()
        monkeypatch.setattr(cw.MQTTPublisher, "get_instance", lambda: mock)
        return mock

    @pytest.mark.parametrize(
        "status, command", [("adjusting", "pause"), ("paused", "resume")]
    )
    def test_toggles(self, publisher, status, command):
        assert cw.toggle_spc(1, self.BUTTON, self.data(status)) is True
        publisher.publish.assert_called_once_with(
            f"ui/manual_control/setpoint_controllers/{self.SPC}/{command}",
            json.dumps({"experiment_id": "exp-7"}),
        )

    @pytest.mark.parametrize(
        "n_clicks, status, controller, experiment_id",
        [
            (None, "adjusting", "paused", "exp-7"),
            (1, None, "paused", "exp-7"),
            (1, "adjusting", "running", "exp-7"),
            # Not in an experiment
            (1, "adjusting", "paused", None),
        ],
    )
    def test_ignores(self, publisher, n_clicks, status, controller, experiment_id):
        data = self.data(status, controller, experiment_id)
        with pytest.raises(PreventUpdate):
            cw.toggle_spc(n_clicks, self.BUTTON, data)
        publisher.publish.assert_not_called()

    def test_in_the_spc_row(self):
        panel = cw.get_manual_panel(TestControlModes.PARAMS)
        assert TestControlModes().ids(panel, "control-spc") == [self.BUTTON]
