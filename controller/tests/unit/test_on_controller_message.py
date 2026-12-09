import pytest
import json
from unittest.mock import patch, MagicMock, ANY

from tests.conftest import (
    MockMessage,
    message_bus,
    mqtt_mocks,
    mock_state,
    mock_setpoints,
    mock_c_stopping,
)

from src.on_controller_message import (
    recover_on_exception,
    c_idle,
    c_starting,
    c_ready,
    c_running,
    c_paused,
    c_stopping,
    assign_serial_id,
)
from utils.mqtt_validator import MQTTValidationException
from src.validation import ExperimentValidationError


class TestRecoverOnException:
    @pytest.fixture
    def recover_mocks(self, message_bus, mock_state, mqtt_mocks):
        with patch(
            "src.on_controller_message.clear_running_experiment"
        ) as mock_clear_running:
            state = mock_state("idle")
            client = MagicMock()
            client.callback = "current_callback"

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "state": state,
                "client": client,
                "msg": MockMessage(topic="controller/command/run", payload="{}"),
                "messages": get_decoded_bus_messages,
                "clear_running": mock_clear_running,
            }

    def set_state(self, state, status, experiment_id):
        state.status = status
        state.experiment_id = experiment_id
        state._status_history = []

    @staticmethod
    @recover_on_exception
    def crashing_callback(client, msg, obj):
        raise RuntimeError("boom")

    def test_no_exception_passes_through(self, recover_mocks):
        @recover_on_exception
        def ok_callback(client, msg, obj):
            return "result"

        m = recover_mocks
        assert ok_callback(m["client"], m["msg"], m["state"]) == "result"
        assert m["state"]._status_history == []
        m["state"].reset.assert_not_called()
        assert m["client"].callback == "current_callback"

    def test_keeps_callback_name(self):
        assert c_idle.__name__ == "c_idle"
        assert c_running.__name__ == "c_running"

    @pytest.mark.parametrize("status", ["idle", "validating", "stopping"])
    def test_resets_without_stop_before_start_or_while_stopping(
        self, recover_mocks, status
    ):
        m = recover_mocks
        self.set_state(m["state"], status, "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            self.crashing_callback(m["client"], m["msg"], m["state"])

        assert m["state"]._status_history == ["error", "idle"]
        m["state"].reset.assert_called_once()
        m["clear_running"].assert_called_once_with()
        assert m["client"].callback == c_idle
        assert m["messages"]("controller/command/stop") == []

    @pytest.mark.parametrize(
        "status", ["starting", "awaiting_instruments", "ready", "running"]
    )
    def test_publishes_stop_after_start(self, recover_mocks, status):
        m = recover_mocks
        self.set_state(m["state"], status, "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            self.crashing_callback(m["client"], m["msg"], m["state"])

        m["state"].pause_after_failure.assert_called_once_with()
        # Stop is left to the normal stop path, so no reset here
        assert m["state"]._status_history == ["error"]
        m["state"].reset.assert_not_called()
        m["clear_running"].assert_not_called()
        assert m["client"].callback == "current_callback"
        messages = m["messages"]("controller/command/stop")
        assert len(messages) == 1
        assert json.loads(messages[0].payload) == {"experiment_id": "D123-456"}

    def test_pauses_a_running_experiment_if_failures_pause(self, recover_mocks):
        m = recover_mocks
        m["state"].config.globals["on_experiment_failure"] = "pause"
        self.set_state(m["state"], "running", "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            self.crashing_callback(m["client"], m["msg"], m["state"])

        m["state"].pause_after_failure.assert_called_once_with()
        assert m["state"]._status_history == []
        m["state"].reset.assert_not_called()
        assert m["client"].callback == "current_callback"
        assert m["messages"]("controller/command/stop") == []
        messages = m["messages"]("controller/command/pause")
        assert len(messages) == 1
        assert json.loads(messages[0].payload) == {
            "experiment_id": "D123-456",
            "source": "controller",
        }

    def test_stays_paused_if_failures_pause(self, recover_mocks):
        m = recover_mocks
        m["state"].config.globals["on_experiment_failure"] = "pause"
        self.set_state(m["state"], "paused", "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            self.crashing_callback(m["client"], m["msg"], m["state"])

        m["state"].pause_after_failure.assert_called_once_with()
        assert m["state"]._status_history == []
        assert m["messages"]("controller/command/stop") == []
        assert m["messages"]("controller/command/pause") == []

    @pytest.mark.parametrize("status", ["starting", "awaiting_instruments", "ready"])
    def test_stops_if_experiment_not_yet_running(self, recover_mocks, status):
        m = recover_mocks
        m["state"].config.globals["on_experiment_failure"] = "pause"
        self.set_state(m["state"], status, "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            self.crashing_callback(m["client"], m["msg"], m["state"])

        m["state"].pause_after_failure.assert_called_once_with()
        assert m["state"]._status_history == ["error"]
        assert len(m["messages"]("controller/command/stop")) == 1
        assert m["messages"]("controller/command/pause") == []

    def test_recovers_once_when_nested(self, recover_mocks):
        @recover_on_exception
        def inner(client, msg, obj):
            obj.status = "stopping"
            raise RuntimeError("boom")

        @recover_on_exception
        def outer(client, msg, obj):
            inner(client, msg, obj)

        m = recover_mocks
        self.set_state(m["state"], "running", "D123-456")

        with pytest.raises(RuntimeError, match="boom"):
            outer(m["client"], m["msg"], m["state"])

        assert m["state"]._status_history == ["stopping", "error", "idle"]
        m["state"].reset.assert_called_once()
        assert m["messages"]("controller/command/stop") == []


class TestIdle:
    @pytest.fixture
    def idle_mocks(
        self,
        message_bus,
        mock_state,
        mqtt_mocks,
        mqtt_validator_mocks,
        mock_setpoints,
        mock_serial_id,
    ):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.val.validate_experiment") as mock_validate,
            patch("src.on_controller_message.split_setpoints") as mock_split_setpoints,
            patch("src.on_controller_message.c_starting") as mock_c_starting,
            patch("src.on_controller_message.save_running_experiment") as mock_sr,
        ):
            state = mock_state("idle")
            state.set_hb_experiment_config = MagicMock()
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_idle,
                obj=state,
            )
            mock_validate_message = MockMessage(
                topic="controller/command/validate",
                payload=json.dumps({"file": "valid_file.json", "temp_id": "123"}),
            )
            mock_split_setpoints.return_value = mock_setpoints
            mock_c_starting.return_value = None
            mock_c_starting.__name__ = "mock_c_starting"
            mock_validate.return_value = {
                "temp_id": "123",
                "experiment_definition": ["some data"],
                "config": {"resolution": 42},
            }

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "validate_message": mqtt_validator_mocks["validate_message"],
                "msg": mock_validate_message,
                "validate_experiment": mock_validate,
                "split_setpoints": mock_split_setpoints,
                "serial_id": mock_serial_id,
                "c_starting": mock_c_starting,
                "save_running": mock_sr,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
            }

    # ========================================

    def test_incompatible_controller_status(self, idle_mocks):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        msg = MockMessage(topic="controller/command/run", payload="not important")

        c_idle(idle_mocks["controller_client"], msg, idle_mocks["state"])

        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            idle_mocks["state"], msg
        )
        idle_mocks["validate_experiment"].assert_not_called()
        idle_mocks["serial_id"].assert_not_called()

    def test_ignores_stop_command(self, idle_mocks):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        msg = MockMessage(topic="controller/command/stop", payload="not important")

        c_idle(idle_mocks["controller_client"], msg, idle_mocks["state"])

        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].incompatible_controller_status.assert_not_called()
        idle_mocks["validate_experiment"].assert_not_called()
        idle_mocks["serial_id"].assert_not_called()

    def test_ignores_reset_command(self, idle_mocks):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        msg = MockMessage(topic="controller/command/reset", payload="not important")

        c_idle(idle_mocks["controller_client"], msg, idle_mocks["state"])

        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].incompatible_controller_status.assert_not_called()
        idle_mocks["validate_experiment"].assert_not_called()
        idle_mocks["serial_id"].assert_not_called()

    def test_invalid_message(self, idle_mocks):
        err = MQTTValidationException("Invalid JSON")
        idle_mocks["validate_message"].side_effect = err
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        idle_mocks["msg"].payload = "this is not json"

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        idle_mocks["validate_message"].assert_called_once_with(
            idle_mocks["msg"].topic, idle_mocks["msg"].payload
        )
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].message_validation.assert_called_once_with(err)
        idle_mocks["validate_experiment"].assert_not_called()
        idle_mocks["serial_id"].assert_not_called()

    def test_missing_file(self, idle_mocks, capsys):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        mock_validate = idle_mocks["validate_experiment"]
        mock_validate.side_effect = ExperimentValidationError(
            "Experiment file not found - valid_file.json"
        )

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        captured = capsys.readouterr()
        assert "Validating experiment 123..." in captured.out
        mock_validate.assert_called_once_with(
            "valid_file.json", idle_mocks["state"].config
        )
        assert idle_mocks["state"]._status_history == ["validating", "idle"]
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].experiment_validation_error.assert_called_once_with(
            mock_validate.side_effect, "123"
        )
        idle_mocks["serial_id"].assert_not_called()
        messages = idle_mocks["messages"]()
        assert len(messages) == 0

    def test_invalid_file(self, idle_mocks, capsys):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].experiment_start_time == None
        assert idle_mocks["state"].status == "idle"
        mock_validate = idle_mocks["validate_experiment"]
        mock_validate.side_effect = ExperimentValidationError("Test validation error")

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        captured = capsys.readouterr()
        assert "Validating experiment 123..." in captured.out
        idle_mocks["split_setpoints"].assert_not_called()
        assert idle_mocks["state"]._status_history == ["validating", "idle"]
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["pub_err"].experiment_validation_error.assert_called_once_with(
            mock_validate.side_effect, "123"
        )
        idle_mocks["serial_id"].assert_not_called()
        messages = idle_mocks["messages"]()
        assert len(messages) == 0

    def test_invalid_setpoints(self, idle_mocks, capsys):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].experiment_start_time == None
        assert idle_mocks["state"].status == "idle"
        idle_mocks["split_setpoints"].side_effect = ValueError("Test setpoints error")

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        captured = capsys.readouterr()
        assert "Validating experiment 123..." in captured.out
        idle_mocks["validate_experiment"].assert_called_once_with(
            "valid_file.json", idle_mocks["state"].config
        )
        idle_mocks["split_setpoints"].assert_called_once_with(["some data"], 42)
        assert idle_mocks["state"]._status_history == ["validating", "idle"]
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].status == "idle"
        assert idle_mocks["controller_client"].callback == c_idle
        idle_mocks["serial_id"].assert_not_called()
        idle_mocks["pub_err"].experiment_validation_error.assert_called_once_with(
            idle_mocks["split_setpoints"].side_effect, "123"
        )
        messages = idle_mocks["messages"]()
        assert len(messages) == 0
        idle_mocks["state"].set_hb_experiment_config.assert_not_called()

    def test_valid_file(self, idle_mocks, capsys):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].experiment_start_time == None
        assert idle_mocks["state"].status == "idle"

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        captured = capsys.readouterr()
        assert "Validating experiment 123..." in captured.out
        assert "Experiment 123 valid. Assigned experiment id: D123-456" in captured.out
        idle_mocks["validate_experiment"].assert_called_once_with(
            "valid_file.json", idle_mocks["state"].config
        )
        # Split setpoints called
        idle_mocks["split_setpoints"].assert_called_once_with(["some data"], 42)
        idle_mocks["serial_id"].assert_called_once_with(idle_mocks["state"])
        idle_mocks["save_running"].assert_called_once_with(idle_mocks["state"])
        assert idle_mocks["state"].experiment_start_time != None
        assert idle_mocks["state"].experiment_id == "D123-456"
        assert idle_mocks["state"].status == "validating"
        assert idle_mocks["controller_client"].callback == idle_mocks["c_starting"]
        messages = idle_mocks["messages"]()
        assert len(messages) == 2
        assert messages[0].topic == "controller/validator/passed"
        assert (
            '{"temp_id": "123", "experiment_id": "D123-456", "valid": true}'
            in messages[0].payload
        )
        assert messages[1].topic == "controller/command/start"
        assert '{"experiment_id": "D123-456"}' in messages[1].payload
        assert idle_mocks["state"].set_hb_experiment_config.call_args_list == [
            (("furnace", {"experiment_id": "D123-456"}),),
            (("pressure", {"experiment_id": "D123-456"}),),
            (("mass_flow", {"experiment_id": "D123-456"}),),
        ]

    def test_valid_file_with_instrument_config(self, idle_mocks, capsys):
        assert idle_mocks["state"].experiment_id == None
        assert idle_mocks["state"].experiment_start_time == None
        assert idle_mocks["state"].status == "idle"
        idle_mocks["validate_experiment"].return_value = {
            "temp_id": "123",
            "experiment_definition": ["some data"],
            "config": {
                "resolution": 42,
                "instruments": {
                    "furnace": {"temperature": {"calibration": {"offset": 273}}}
                },
            },
        }

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        captured = capsys.readouterr()
        assert "Validating experiment 123..." in captured.out
        assert "Experiment 123 valid. Assigned experiment id: D123-456" in captured.out
        idle_mocks["validate_experiment"].assert_called_once_with(
            "valid_file.json", idle_mocks["state"].config
        )
        # Split setpoints called
        idle_mocks["split_setpoints"].assert_called_once_with(["some data"], 42)
        idle_mocks["serial_id"].assert_called_once_with(idle_mocks["state"])
        assert idle_mocks["state"].experiment_start_time != None
        assert idle_mocks["state"].experiment_id == "D123-456"
        assert idle_mocks["state"].status == "validating"
        assert idle_mocks["controller_client"].callback == idle_mocks["c_starting"]
        messages = idle_mocks["messages"]()
        assert len(messages) == 3
        assert messages[0].topic == "controller/validator/passed"
        assert (
            '{"temp_id": "123", "experiment_id": "D123-456", "valid": true}'
            in messages[0].payload
        )
        assert messages[1].topic == "instruments/furnace/configure"
        assert (
            messages[1].payload == '{"temperature": {"calibration": {"offset": 273}}}'
        )
        assert messages[2].topic == "controller/command/start"
        assert '{"experiment_id": "D123-456"}' in messages[2].payload
        assert idle_mocks["state"].set_hb_experiment_config.call_args_list == [
            (("furnace", {"temperature": {"calibration": {"offset": 273}}}),),
            (("furnace", {"experiment_id": "D123-456"}),),
            (("pressure", {"experiment_id": "D123-456"}),),
            (("mass_flow", {"experiment_id": "D123-456"}),),
        ]

    def test_valid_file_with_spc_config(self, idle_mocks):
        spc_config = {"pid": {"k_p": 1.0, "k_i": 0.1}}
        idle_mocks["validate_experiment"].return_value = {
            "temp_id": "123",
            "experiment_definition": ["some data"],
            "config": {"resolution": 42, "spcs": {"I_A-V_A--I_B-V_B": spc_config}},
        }

        c_idle(idle_mocks["controller_client"], idle_mocks["msg"], idle_mocks["state"])

        messages = idle_mocks["messages"]()
        assert len(messages) == 3
        assert messages[0].topic == "controller/validator/passed"
        assert messages[1].topic == "setpoint_controllers/I_A-V_A--I_B-V_B/configure"
        assert json.loads(messages[1].payload) == spc_config
        assert messages[2].topic == "controller/command/start"


class TestStarting:
    @pytest.fixture
    def start_mocks(self, message_bus, mock_state, mqtt_mocks):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.c_ready") as mock_c_ready,
            patch("src.on_controller_message.c_stopping") as mock_c_stopping,
        ):
            state = mock_state("starting")
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_starting,
                obj=state,
            )
            mock_c_ready.return_value = None
            mock_c_ready.__name__ = "mock_c_ready"

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "c_ready": mock_c_ready,
                "c_stopping": mock_c_stopping,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
            }

    # ========================================

    def test_incompatible_controller_status(self, start_mocks):
        assert start_mocks["state"].status == "validating"
        assert start_mocks["controller_client"].callback == c_starting

        msg = MockMessage(topic="controller/command/run", payload="not important")
        c_starting(start_mocks["controller_client"], msg, start_mocks["state"])

        start_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            start_mocks["state"], msg
        )
        messages = start_mocks["messages"]()
        assert len(messages) == 0

    def test_accepts_stop_signal(self, start_mocks):
        assert start_mocks["state"].status == "validating"
        assert start_mocks["controller_client"].callback == c_starting

        msg = MockMessage(topic="controller/command/stop", payload="not important")
        c_starting(start_mocks["controller_client"], msg, start_mocks["state"])

        assert start_mocks["c_stopping"].called
        messages = start_mocks["messages"]()
        assert len(messages) == 0

    def test_valid_start(self, start_mocks, capsys):
        state = start_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "validating"
        assert start_mocks["controller_client"].callback == c_starting

        instrument_names = state.config.instruments.keys()

        msg = MockMessage(
            topic="controller/command/start",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_starting(start_mocks["controller_client"], msg, start_mocks["state"])

        captured = capsys.readouterr()
        assert "Awaiting instruments for experiment D123-456..." in captured.out
        # goes through starting to awaiting_instruments
        assert state._status_history == ["starting", "awaiting_instruments"]
        # State object updated correctly
        assert state.experiment_id == "D123-456"
        assert state.setpoints is not None
        assert state.status == "awaiting_instruments"
        assert start_mocks["controller_client"].callback == start_mocks["c_ready"]
        # Instrument config list updated correctly
        assert len(state.instrument_states) == len(instrument_names)
        assert state.instruments_ready == False
        for instrument_name, instrument in state.instrument_states.items():
            assert instrument_name in instrument_names
            assert instrument == {
                "last_contact": None,
                "config": None,
                "state": None,
                "setpoints": None,
            }
        # SPC config list updated correctly
        assert state.spc_states == {
            spc_id: {"last_contact": None, "config": None}
            for spc_id in state.config.spcs
        }
        # Timer message sent
        messages = start_mocks["messages"]()
        assert len(messages) == 1
        assert messages[0].topic == "controller/timer/command/start"
        assert messages[0].payload == json.dumps(
            {"source": "instrument_setup", "experiment_id": "D123-456"}
        )


class TestReady:
    @pytest.fixture
    def ready_mocks(self, message_bus, mock_state, mqtt_mocks):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.c_running") as mock_c_running,
            patch("src.on_controller_message.c_stopping") as mock_c_stopping,
        ):
            state = mock_state("ready")
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_ready,
                obj=state,
            )
            mock_c_running.return_value = None
            mock_c_running.__name__ = "mock_c_running"

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "c_running": mock_c_running,
                "c_stopping": mock_c_stopping,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
            }

    # ========================================

    def test_incompatible_controller_status(self, ready_mocks):
        assert ready_mocks["state"].experiment_id == "D123-456"
        assert ready_mocks["state"].status == "awaiting_instruments"
        assert ready_mocks["controller_client"].callback == c_ready

        msg = MockMessage(
            topic="controller/command/something_else",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_ready(ready_mocks["controller_client"], msg, ready_mocks["state"])

        ready_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            ready_mocks["state"], msg
        )
        messages = ready_mocks["messages"]()
        assert len(messages) == 0

    def test_accepts_stop_signal(self, ready_mocks):
        assert ready_mocks["state"].status == "awaiting_instruments"
        assert ready_mocks["controller_client"].callback == c_ready

        msg = MockMessage(topic="controller/command/stop", payload="not important")
        c_ready(ready_mocks["controller_client"], msg, ready_mocks["state"])

        assert ready_mocks["c_stopping"].called
        messages = ready_mocks["messages"]()
        assert len(messages) == 0

    def test_updates_states_correctly(self, ready_mocks, capsys):
        assert ready_mocks["state"].experiment_id == "D123-456"
        assert ready_mocks["state"].status == "awaiting_instruments"
        assert ready_mocks["controller_client"].callback == c_ready

        msg = MockMessage(
            topic="controller/event/ready",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_ready(ready_mocks["controller_client"], msg, ready_mocks["state"])

        captured = capsys.readouterr()
        assert "Instruments ready, starting experiment D123-456..." in captured.out
        assert ready_mocks["state"].status == "ready"
        assert ready_mocks["state"].experiment_id == "D123-456"
        assert ready_mocks["controller_client"].callback == ready_mocks["c_running"]
        messages = ready_mocks["messages"]()
        assert len(messages) == 1
        assert messages[0].topic == "controller/command/run"
        assert messages[0].payload == '{"experiment_id": "D123-456"}'


class TestRunning:
    @pytest.fixture
    def run_mocks(self, message_bus, mock_state, mqtt_mocks):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.c_stopping") as mock_c_stopping,
        ):
            state = mock_state("running")
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_running,
                obj=state,
            )

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "c_stopping": mock_c_stopping,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
            }

    # ========================================

    def test_incompatible_controller_status(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running

        msg = MockMessage(
            topic="controller/command/something_else",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert state.status == "ready"
        run_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            state, msg
        )
        messages = run_mocks["messages"]()
        assert len(messages) == 0

    def test_accepts_stop_signal(self, run_mocks):
        state = run_mocks["state"]
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running

        msg = MockMessage(topic="controller/command/stop", payload="not important")
        c_running(run_mocks["controller_client"], msg, state)

        assert run_mocks["c_stopping"].called
        messages = run_mocks["messages"]()
        assert len(messages) == 0

    def test_sends_end_signal_when_setpoints_empty(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert run_mocks["controller_client"].callback == c_running
        state.setpoints = []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert run_mocks["controller_client"].callback == run_mocks["c_stopping"]
        messages = run_mocks["messages"]()
        assert len(messages) == 1
        assert messages[0].topic == "controller/event/end"
        assert messages[0].payload == json.dumps({"experiment_id": "D123-456"})

    def test_updates_state_on_first_setpoint_only(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        assert state.setpoints != []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        # Should update state on first setpoint
        assert state.status == "running"
        assert state.current_setpoint is not None

        # Should not update state on second setpoint
        state.status = "idle"
        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert state.status == "idle"

    def test_saves_past_setpoints(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        assert state.setpoints != []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        # Should not have saved "None" as past setpoint
        assert state.past_setpoints == []
        assert state.current_setpoint is not None
        new_sp = state.current_setpoint

        # Should save current setpoint on next run
        c_running(run_mocks["controller_client"], msg, state)

        assert state.past_setpoints == [new_sp]

    def test_sets_current_setpoint(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        all_setpoints = state.setpoints.copy()
        assert all_setpoints != []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert state.current_setpoint == all_setpoints[0]

    def test_drops_current_setpoint_from_list(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        all_setpoints = state.setpoints.copy()
        assert all_setpoints != []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert state.setpoints == all_setpoints[1:]

    def test_sends_setpoint(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        first_sp = state.setpoints[0]
        instruments = [k for k in first_sp if k != "duration"]

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        messages = run_mocks["messages"]()
        assert len(messages) == 1 + len(instruments)

        for i, column in enumerate(instruments, start=1):
            instr_name, var_name = column.split("/", 1)
            assert messages[i].topic == f"instruments/{instr_name}/{var_name}/setpoint"
            assert json.loads(messages[i].payload) == {
                "value": first_sp[column],
            }

    def test_starts_setpoint_timer(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert state.status == "ready"
        assert run_mocks["controller_client"].callback == c_running
        assert state.current_setpoint is None
        first_sp = state.setpoints[0]
        instruments = [k for k in first_sp if k != "duration"]

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        messages = run_mocks["messages"]()
        assert len(messages) == 1 + len(instruments)

        assert messages[0].topic == "controller/timer/command/start"
        assert json.loads(messages[0].payload) == {
            "source": "setpoint",
            "experiment_id": "D123-456",
            "duration": first_sp["duration"],
        }

    def test_saves_and_clears_last_setpoint(self, run_mocks):
        state = run_mocks["state"]
        assert state.experiment_id == "D123-456"
        assert run_mocks["controller_client"].callback == c_running
        last_setpoint = state.setpoints[-1].copy()
        state.current_setpoint = last_setpoint.copy()
        state.status = "running"
        state.setpoints = []

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_running(run_mocks["controller_client"], msg, state)

        assert state.current_setpoint is None
        assert state.past_setpoints == [last_setpoint]


class TestPaused:
    @pytest.fixture
    def pause_mocks(self, message_bus, mock_state, mqtt_mocks, mqtt_validator_mocks):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.experiment_id_matches") as mock_id_matches,
            patch("src.on_controller_message.c_stopping") as mock_c_stopping,
        ):
            mock_id_matches.return_value = True
            # Running its first setpoint
            state = mock_state("end")
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_running,
                obj=state,
            )

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "id_matches": mock_id_matches,
                "c_stopping": mock_c_stopping,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
            }

    # ========================================

    def test_running_pauses(self, pause_mocks, capsys):
        state = pause_mocks["state"]
        assert state.status == "running"

        msg = MockMessage(
            topic="controller/command/pause",
            payload=json.dumps({"experiment_id": "D123-456", "source": "ui"}),
        )
        c_running(pause_mocks["controller_client"], msg, state)

        assert state.status == "paused"
        assert pause_mocks["controller_client"].callback == c_paused
        pause_mocks["id_matches"].assert_called_once_with(msg, state)
        # A pause from the UI never times out
        assert state.failure_paused_at is None
        assert capsys.readouterr().out == "Experiment D123-456 paused by the ui.\n"
        # The setpoints are held: nothing is sent
        assert len(pause_mocks["messages"]()) == 0

    def test_running_pauses_after_a_failure(self, pause_mocks, capsys):
        state = pause_mocks["state"]
        state.config.globals["pause_timeout"] = 600

        msg = MockMessage(
            topic="controller/command/pause",
            payload=json.dumps({"experiment_id": "D123-456", "source": "controller"}),
        )
        with patch("src.on_controller_message.t.time", return_value=1000.0):
            c_running(pause_mocks["controller_client"], msg, state)

        assert state.status == "paused"
        assert pause_mocks["controller_client"].callback == c_paused
        assert state.failure_paused_at == 1000.0
        assert capsys.readouterr().out == (
            "Experiment D123-456 paused by the controller.\n"
            "It will be stopped unless resumed within 600s.\n"
        )

    def test_running_ignores_pause_if_id_does_not_match(self, pause_mocks):
        pause_mocks["id_matches"].return_value = False
        state = pause_mocks["state"]

        msg = MockMessage(
            topic="controller/command/pause",
            payload=json.dumps({"experiment_id": "other", "source": "ui"}),
        )
        c_running(pause_mocks["controller_client"], msg, state)

        pause_mocks["id_matches"].assert_called_once_with(msg, state)
        assert state.status == "running"
        assert pause_mocks["controller_client"].callback == c_running

    def test_paused_resumes(self, pause_mocks, capsys):
        state = pause_mocks["state"]
        state.status = "paused"
        pause_mocks["controller_client"].callback = c_paused

        msg = MockMessage(
            topic="controller/command/resume",
            payload=json.dumps({"experiment_id": "D123-456", "source": "ui"}),
        )
        state.failure_paused_at = 1000.0
        c_paused(pause_mocks["controller_client"], msg, state)

        assert state.status == "running"
        assert pause_mocks["controller_client"].callback == c_running
        pause_mocks["id_matches"].assert_called_once_with(msg, state)
        state.reset_bad_instrument_counts.assert_called_once_with()
        assert state.failure_paused_at is None
        assert "Experiment D123-456 resumed." in capsys.readouterr().out
        assert len(pause_mocks["messages"]()) == 0

    def test_paused_ignores_resume_if_id_does_not_match(self, pause_mocks):
        pause_mocks["id_matches"].return_value = False
        state = pause_mocks["state"]
        state.status = "paused"
        pause_mocks["controller_client"].callback = c_paused

        msg = MockMessage(
            topic="controller/command/resume",
            payload=json.dumps({"experiment_id": "other", "source": "ui"}),
        )
        c_paused(pause_mocks["controller_client"], msg, state)

        assert state.status == "paused"
        assert pause_mocks["controller_client"].callback == c_paused
        pause_mocks["id_matches"].assert_called_once_with(msg, state)
        state.reset_bad_instrument_counts.assert_not_called()

    def test_paused_accepts_stop_signal(self, pause_mocks):
        state = pause_mocks["state"]
        state.status = "paused"

        msg = MockMessage(topic="controller/command/stop", payload="not important")
        c_paused(pause_mocks["controller_client"], msg, state)

        pause_mocks["c_stopping"].assert_called_once_with(
            pause_mocks["controller_client"], msg, state
        )

    def test_paused_defers_the_next_setpoint(self, pause_mocks):
        # The setpoint's timer finished just as it was paused
        state = pause_mocks["state"]
        state.status = "paused"
        setpoints = list(state.setpoints)

        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_paused(pause_mocks["controller_client"], msg, state)

        # No setpoint is sent, and the timer is restarted with no time left
        assert state.setpoints == setpoints
        messages = pause_mocks["messages"]()
        assert len(messages) == 1
        assert messages[0].topic == "controller/timer/command/start"
        assert json.loads(messages[0].payload) == {
            "source": "setpoint",
            "experiment_id": "D123-456",
            "duration": 0,
        }

    def test_paused_ignores_a_repeated_pause(self, pause_mocks, capsys):
        state = pause_mocks["state"]
        state.status = "paused"
        state.failure_paused_at = 1000.0

        msg = MockMessage(
            topic="controller/command/pause",
            payload=json.dumps({"experiment_id": "D123-456", "source": "controller"}),
        )
        c_paused(pause_mocks["controller_client"], msg, state)

        assert state.status == "paused"
        # Still times out from the first pause
        assert state.failure_paused_at == 1000.0
        pause_mocks["pub_err"].incompatible_controller_status.assert_not_called()
        assert capsys.readouterr().out == "Experiment D123-456 already paused.\n"

    def test_paused_incompatible_controller_status(self, pause_mocks):
        state = pause_mocks["state"]
        state.status = "paused"

        msg = MockMessage(
            topic="controller/command/something_else",
            payload=json.dumps({"experiment_id": "D123-456", "source": "ui"}),
        )
        c_paused(pause_mocks["controller_client"], msg, state)

        assert state.status == "paused"
        pause_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            state, msg
        )


class TestStopping:
    @pytest.fixture
    def stop_mocks(self, message_bus, mock_state, mqtt_mocks, mqtt_validator_mocks):
        with (
            patch("src.on_controller_message.pub_err") as mock_publish_error,
            patch("src.on_controller_message.experiment_id_matches") as mock_id_matches,
            patch("src.on_controller_message.c_idle") as mock_c_idle,
            patch("src.on_controller_message.dump_database_for_experiment") as mck_d,
            patch("src.on_controller_message.clear_running_experiment") as mock_cr,
        ):
            mock_id_matches.return_value = True
            state = mock_state("end")
            mqtt_mocks["client_class"](
                id="controller",
                topics="controller/#",
                callback=c_stopping,
                obj=state,
            )
            mock_c_idle.return_value = None
            mock_c_idle.__name__ = "mock_c_idle"
            mck_d.return_value = None

            def get_decoded_bus_messages(topic=None):
                return message_bus.get_messages(topic=topic, decoded=True)

            yield {
                "pub_err": mock_publish_error,
                "id_matches": mock_id_matches,
                "c_idle": mock_c_idle,
                "state": state,
                "controller_client": mqtt_mocks["client_instance"],
                "messages": get_decoded_bus_messages,
                "dump": mck_d,
                "clear_running": mock_cr,
            }

    # ========================================

    def test_incompatible_controller_status(self, stop_mocks):
        assert stop_mocks["state"].experiment_id == "D123-456"
        assert stop_mocks["state"].status == "running"
        assert stop_mocks["controller_client"].callback == c_stopping

        msg = MockMessage(
            topic="controller/command/something_else",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])

        assert stop_mocks["state"].status == "running"
        stop_mocks["pub_err"].incompatible_controller_status.assert_called_once_with(
            stop_mocks["state"], msg
        )
        messages = stop_mocks["messages"]()
        assert len(messages) == 0

    def test_ignores_run_command(self, stop_mocks):
        # A setpoint ended as the experiment was stopped
        msg = MockMessage(
            topic="controller/command/run",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])

        stop_mocks["pub_err"].incompatible_controller_status.assert_not_called()
        stop_mocks["dump"].assert_not_called()
        assert len(stop_mocks["messages"]()) == 0

    def test_ignores_stop_if_id_does_not_match(self, stop_mocks):
        stop_mocks["id_matches"].return_value = False
        assert stop_mocks["state"].status == "running"

        msg = MockMessage(
            topic="controller/command/stop",
            payload=json.dumps({"experiment_id": "456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])

        stop_mocks["id_matches"].assert_called_once_with(msg, stop_mocks["state"])
        assert stop_mocks["state"].status == "running"
        assert stop_mocks["controller_client"].callback == c_stopping
        stop_mocks["dump"].assert_not_called()
        assert len(stop_mocks["messages"]()) == 0

    def test_valid_end(self, stop_mocks, capsys):
        assert stop_mocks["state"].experiment_id == "D123-456"
        assert stop_mocks["state"].status == "running"
        assert stop_mocks["controller_client"].callback == c_stopping

        msg = MockMessage(
            topic="controller/event/end",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])

        stop_mocks["id_matches"].assert_called_once_with(msg, stop_mocks["state"])
        # Stopping, until the database is dumped (in the background)
        assert stop_mocks["state"]._status_history == ["stopping"]
        assert stop_mocks["controller_client"].callback == c_stopping
        stop_mocks["dump"].assert_called_once_with(stop_mocks["state"], on_done=ANY)
        stop_mocks["state"].reset.assert_not_called()
        # The dump clears the running experiment, once done
        stop_mocks["clear_running"].assert_not_called()

        stop_mocks["dump"].call_args.kwargs["on_done"]()

        assert stop_mocks["state"]._status_history == ["stopping", "idle"]
        stop_mocks["state"].reset.assert_called_once()
        assert stop_mocks["controller_client"].callback == stop_mocks["c_idle"]
        messages = stop_mocks["messages"]()
        assert len(messages) == 0
        stop_message = (
            f"Experiment D123-456 finished and the controller has been reset."
        )
        assert stop_message in capsys.readouterr().out

    def test_ignores_stop_while_stopping(self, stop_mocks):
        msg = MockMessage(
            topic="controller/event/end",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])
        stop_msg = MockMessage(
            topic="controller/command/stop",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], stop_msg, stop_mocks["state"])

        # Dumped once
        stop_mocks["dump"].assert_called_once()
        assert stop_mocks["state"]._status_history == ["stopping"]

    def test_does_not_reset_if_already_moved_on(self, stop_mocks, capsys):
        msg = MockMessage(
            topic="controller/event/end",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])
        # e.g. reset by an exception, and started another experiment, before the dump was done
        stop_mocks["state"].experiment_id = "D123-457"

        stop_mocks["dump"].call_args.kwargs["on_done"]()

        stop_mocks["state"].reset.assert_not_called()
        assert stop_mocks["state"].experiment_id == "D123-457"
        assert "has been reset" not in capsys.readouterr().out

    def test_valid_stop_from_any_callback(self, stop_mocks, capsys):
        assert stop_mocks["state"].experiment_id == "D123-456"
        assert stop_mocks["state"].status == "running"
        stop_mocks["controller_client"].callback = "mock_callback"

        msg = MockMessage(
            topic="controller/command/stop",
            payload=json.dumps({"experiment_id": "D123-456"}),
        )
        c_stopping(stop_mocks["controller_client"], msg, stop_mocks["state"])

        assert stop_mocks["state"]._status_history == ["stopping"]
        assert stop_mocks["controller_client"].callback == c_stopping
        stop_mocks["dump"].assert_called_once_with(stop_mocks["state"], on_done=ANY)

        stop_mocks["dump"].call_args.kwargs["on_done"]()

        assert stop_mocks["state"]._status_history == ["stopping", "idle"]
        stop_mocks["state"].reset.assert_called_once()
        messages = stop_mocks["messages"]()
        assert len(messages) == 0
        stop_message = (
            f"Experiment D123-456 was stopped and the controller has been reset."
        )
        assert stop_message in capsys.readouterr().out
