from unittest.mock import patch
import json

import pytest

from tests.conftest import MockMessage, mock_state, mock_instrument, firmware_env

from utils.mqtt_validator import MQTTValidationException
from utils.mqtt_clients import MQTTMessageError
import src.watchdog as watchdog


class TestFirmwareWatchdog:
    @pytest.fixture
    def wd_mocks(self, mock_state, mqtt_mocks):
        with patch("src.watchdog.mqtt_val") as mock_mqtt_val:
            mock_mqtt_val.validate_message.side_effect = (
                lambda topic, payload: json.loads(payload)
            )
            mock_mqtt_val.MQTTValidationException = MQTTValidationException
            mock_state.status = "awaiting_experiment"
            yield {
                "state": mock_state,
                "client_class": mqtt_mocks["client_class"],
                "publisher": mqtt_mocks["publisher_instance"],
                "mqtt_val": mock_mqtt_val,
            }

    def create_watchdog(self, mocks, last_contact=10.0):
        """
        Creates the watchdog, armed by a heartbeat at time `last_contact` (None if never heard from).
        """
        wd = watchdog.FirmwareWatchdog(mocks["state"])
        wd.last_contact = last_contact
        return wd

    def heartbeat_msg(self, experiment_id=None):
        return MockMessage(
            topic="controller/heartbeat",
            payload=json.dumps(
                {
                    "config": {"experiment_id": experiment_id},
                    "setpoints": {},
                    "state": {"status": "idle"},
                }
            ),
        )

    def reset_msg(self):
        return MockMessage(topic="controller/command/reset", payload=json.dumps({}))

    # ========================================

    def test_init(self, wd_mocks):
        wd = watchdog.FirmwareWatchdog(wd_mocks["state"])

        config = wd_mocks["state"].instrument.config
        wd_mocks["client_class"].assert_called_once_with(
            id="test_instrument_watchdog",
            callback=wd.on_message,
            topics=["controller/heartbeat", "controller/command/reset"],
            broker_address=config["MQTT_HOST"],
            user=config["MQTT_USER"],
            password=config["MQTT_PASS"],
            keepalive=60,
        )
        assert wd.interval == 1.0
        # MAX_MISSED_HEARTBEATS x HEARTBEAT_INTERVAL
        assert wd.timeout == 3.0
        assert wd.pauses is True
        assert wd.pause_timeout == 600.0
        # Not armed until the controller is first heard from
        assert wd.last_contact is None
        assert wd.paused_by_watchdog is False

    def test_checks_every_interval_until_stopped(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        with (
            patch.object(wd._stopped, "wait", side_effect=[False, False, True]) as wait,
            patch.object(wd, "check") as check,
        ):
            wd.run()

        assert check.call_count == 2
        wait.assert_called_with(1.0)

    def test_start_and_stop(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        wd.interval = 0.01
        with patch.object(wd, "check") as check:
            wd.start()
            wd.stop()
            wd._thread.join(timeout=1)

            assert not wd._thread.is_alive()
            assert check.call_count <= 1

    def test_check_within_timeout(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        with patch("src.watchdog.time.monotonic", return_value=13.0):
            wd.check()

        wd_mocks["state"].safe_stop.assert_not_called()

    def test_check_safe_stops_after_timeout(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        with patch("src.watchdog.time.monotonic", return_value=13.5):
            wd.check()

        wd_mocks["state"].safe_stop.assert_called_once_with(
            "No valid heartbeats from the controller for more than 3.0s."
        )

    def test_check_does_not_safe_stop_before_armed(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks, last_contact=None)
        with patch("src.watchdog.time.monotonic", return_value=1000.0):
            wd.check()

        wd_mocks["state"].safe_stop.assert_not_called()

    def test_check_does_not_safe_stop_again(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].status = "safe_stop"
        with patch("src.watchdog.time.monotonic", return_value=20.0):
            wd.check()

        wd_mocks["state"].safe_stop.assert_not_called()

    # ---------- With ON_EXPERIMENT_FAILURE set to pause, during an experiment

    def with_experiment(self, wd_mocks, status="running"):
        wd_mocks["state"].status = status
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"
        return self.create_watchdog(wd_mocks)

    PAUSE_MESSAGE = (
        "[test_instrument] No valid heartbeats from the controller for more than 3.0s. "
        "Experiment e-123 paused, safe stop in 610.0s unless the controller is back."
    )

    @pytest.mark.parametrize("status", ["running", "paused", "error"])
    def test_check_pauses_after_timeout(self, wd_mocks, capsys, status):
        wd = self.with_experiment(wd_mocks, status)
        with patch("src.watchdog.time.monotonic", return_value=13.5):
            wd.check()

        wd_mocks["state"].pause.assert_called_once_with()
        wd_mocks["state"].safe_stop.assert_not_called()
        assert wd.paused_by_watchdog is True
        wd_mocks["publisher"].publish.assert_called_once_with(
            "error/instrument",
            json.dumps({"code": "controller_lost", "message": self.PAUSE_MESSAGE}),
        )
        assert f"ERROR: {self.PAUSE_MESSAGE}" in capsys.readouterr().out

    def test_check_pauses_once(self, wd_mocks):
        wd = self.with_experiment(wd_mocks)
        for now in [13.5, 14.5, 300.0]:
            with patch("src.watchdog.time.monotonic", return_value=now):
                wd.check()

        wd_mocks["state"].pause.assert_called_once_with()
        wd_mocks["publisher"].publish.assert_called_once()
        wd_mocks["state"].safe_stop.assert_not_called()

    def test_check_pauses_even_if_publishing_fails(self, wd_mocks, capsys):
        wd = self.with_experiment(wd_mocks)
        wd_mocks["publisher"].publish.side_effect = MQTTMessageError("not connected")
        with patch("src.watchdog.time.monotonic", return_value=13.5):
            wd.check()

        wd_mocks["state"].pause.assert_called_once_with()
        assert (
            "WARNING: Could not publish the pause: not connected"
            in capsys.readouterr().out
        )

    def test_check_safe_stops_after_the_pause_timeout(self, wd_mocks):
        wd = self.with_experiment(wd_mocks)
        wd.paused_by_watchdog = True
        # Last contact + timeout + PAUSE_TIMEOUT + PAUSE_MARGIN = 10 + 3 + 600 + 10
        with patch("src.watchdog.time.monotonic", return_value=623.0):
            wd.check()
        wd_mocks["state"].safe_stop.assert_not_called()

        with patch("src.watchdog.time.monotonic", return_value=623.5):
            wd.check()
        wd_mocks["state"].safe_stop.assert_called_once_with(
            "No valid heartbeats from the controller for more than 3.0s. "
            "Paused for more than 610.0s."
        )

    def test_check_safe_stops_with_stop_on_failure(self, wd_mocks):
        wd = self.with_experiment(wd_mocks)
        wd.pauses = False
        with patch("src.watchdog.time.monotonic", return_value=13.5):
            wd.check()

        wd_mocks["state"].pause.assert_not_called()
        wd_mocks["state"].safe_stop.assert_called_once_with(
            "No valid heartbeats from the controller for more than 3.0s."
        )

    def test_controller_back_stays_paused(self, wd_mocks, capsys):
        wd = self.with_experiment(wd_mocks, "paused")
        wd.paused_by_watchdog = True
        with patch("src.watchdog.time.monotonic", return_value=20.0):
            wd.on_heartbeat({"config": {"experiment_id": "e-123"}})

        assert wd.last_contact == 20.0
        assert wd.paused_by_watchdog is False
        # Until the experiment is resumed
        assert wd_mocks["state"].status == "paused"
        assert (
            "test_instrument heard from the controller again. "
            "Staying paused until the experiment is resumed."
        ) in capsys.readouterr().out

    def test_controller_back_without_the_experiment_does_not_count(self, wd_mocks):
        wd = self.with_experiment(wd_mocks, "paused")
        wd.paused_by_watchdog = True
        with patch("src.watchdog.time.monotonic", return_value=20.0):
            wd.on_heartbeat({"config": {"experiment_id": None}})

        assert wd.last_contact == 10.0
        assert wd.paused_by_watchdog is True

    def test_reset_clears_the_watchdog_pause(self, wd_mocks):
        wd = self.with_experiment(wd_mocks, "paused")
        wd.paused_by_watchdog = True

        wd.on_reset({"source": "ui"})

        assert wd.paused_by_watchdog is False

    # ----------

    def test_on_message_routes_heartbeat_and_reset(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        with (
            patch.object(wd, "on_heartbeat") as on_heartbeat,
            patch.object(wd, "on_reset") as on_reset,
        ):
            wd.on_message(None, self.heartbeat_msg("e-123"))
            wd.on_message(None, self.reset_msg())

        on_heartbeat.assert_called_once_with(
            {
                "config": {"experiment_id": "e-123"},
                "setpoints": {},
                "state": {"status": "idle"},
            }
        )
        on_reset.assert_called_once_with({})

    def test_on_message_ignores_invalid_message(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["mqtt_val"].validate_message.side_effect = MQTTValidationException(
            "invalid"
        )
        with (
            patch.object(wd, "on_heartbeat") as on_heartbeat,
            patch.object(wd, "on_reset") as on_reset,
        ):
            wd.on_message(None, self.heartbeat_msg())

        on_heartbeat.assert_not_called()
        on_reset.assert_not_called()
        captured = capsys.readouterr()
        assert (
            "WARNING: Ignoring invalid message on controller/heartbeat: invalid"
            in captured.out
        )

    def test_first_heartbeat_arms_the_watchdog(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks, last_contact=None)
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": None}})

        assert wd.last_contact == 12.0
        captured = capsys.readouterr()
        assert "test_instrument watchdog armed." in captured.out

    def test_later_heartbeats_do_not_print(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks)
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": None}})

        captured = capsys.readouterr()
        assert captured.out == ""

    def test_first_heartbeat_arms_the_watchdog_even_for_another_experiment(
        self, wd_mocks, capsys
    ):
        wd = self.create_watchdog(wd_mocks, last_contact=None)
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": None}})

        assert wd.last_contact == 12.0
        captured = capsys.readouterr()
        assert "test_instrument watchdog armed." in captured.out

    def test_heartbeat_refreshes_contact_without_experiment(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": "any-experiment"}})

        assert wd.last_contact == 12.0

    def test_heartbeat_for_the_experiment_refreshes_contact(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": "e-123"}})

        assert wd.last_contact == 12.0

    def test_heartbeat_for_another_experiment_does_not_refresh_contact(self, wd_mocks):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"
        with patch("src.watchdog.time.monotonic", return_value=12.0):
            wd.on_heartbeat({"config": {"experiment_id": None}})

        assert wd.last_contact == 10.0

    @pytest.mark.parametrize(
        "reset, source", [({"source": "ui"}, "ui"), ({}, "unknown source")]
    )
    def test_reset_clears_safe_stop_and_disarms(self, wd_mocks, capsys, reset, source):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].status = "safe_stop"

        wd.on_reset(reset)

        wd_mocks["state"].reset.assert_called_once_with()
        assert wd.last_contact is None
        wd_mocks["publisher"].publish.assert_not_called()
        captured = capsys.readouterr()
        assert (
            f"[test_instrument] Safe stop cleared by a reset from {source}."
            in captured.out
        )

    def test_ui_reset_ends_running_experiment_without_error(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].status = "running"
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"

        wd.on_reset({"source": "ui"})

        wd_mocks["state"].reset.assert_called_once_with()
        assert wd.last_contact is None
        wd_mocks["publisher"].publish.assert_not_called()
        captured = capsys.readouterr()
        assert (
            "WARNING: [test_instrument] Experiment e-123 ended by reset from ui."
            in captured.out
        )

    def test_other_reset_ending_experiment_publishes_error(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].status = "running"
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"

        wd.on_reset({"source": "controller"})

        wd_mocks["state"].reset.assert_called_once_with()
        assert wd.last_contact is None
        message = "[test_instrument] Experiment e-123 ended by reset from controller."
        wd_mocks["publisher"].publish.assert_called_once_with(
            "error/instrument",
            json.dumps({"code": "experiment_reset", "message": message}),
        )
        captured = capsys.readouterr()
        assert f"ERROR: {message}" in captured.out

    def test_reset_ending_experiment_resets_even_if_publishing_fails(
        self, wd_mocks, capsys
    ):
        wd = self.create_watchdog(wd_mocks)
        wd_mocks["state"].instrument.config["experiment"]["experiment_id"] = "e-123"
        wd_mocks["publisher"].publish.side_effect = MQTTMessageError("not connected")

        wd.on_reset({"source": "controller"})

        wd_mocks["state"].reset.assert_called_once_with()
        captured = capsys.readouterr()
        assert (
            "WARNING: Could not publish the experiment reset: not connected"
            in captured.out
        )

    def test_reset_from_controller_without_experiment(self, wd_mocks, capsys):
        wd = self.create_watchdog(wd_mocks)

        wd.on_reset({"source": "controller"})

        wd_mocks["state"].reset.assert_called_once_with()
        wd_mocks["publisher"].publish.assert_not_called()
        captured = capsys.readouterr()
        assert captured.out == ""
