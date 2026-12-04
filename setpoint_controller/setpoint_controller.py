import os
import json
import sys
import textwrap

import time as t

from utils import mqtt_clients as mqtt
from utils import mqtt_validator as mqtt_val

from src.pid import PID


def main():
    print(f"Starting...")
    # Load configuration
    heartbeat_interval = float(os.getenv("HEARTBEAT_INTERVAL", "1.0"))
    try:
        req_env_vars = [
            "MQTT_HOST",
            "MQTT_USER",
            "MQTT_PASS",
            "SENSOR",
            "DEFAULT_SETPOINT",
            "ACTUATOR",
        ]
        # Load required environment variables into a dictionary
        rev_dict = {key: os.getenv(key) for key in req_env_vars}
        # Check for missing values
        missing_req_env_vars = [k for k, v in rev_dict.items() if v is None]
        if missing_req_env_vars:
            raise KeyError(", ".join(missing_req_env_vars))
        # Validate SENSOR and ACTUATOR format
        if rev_dict["SENSOR"].count("/") != 1:
            raise ValueError("SENSOR must be instrument_name/variable_name")
        if rev_dict["ACTUATOR"].count("/") != 1:
            raise ValueError("ACTUATOR must be instrument_name/variable_name")

        mqtt_host = rev_dict["MQTT_HOST"]
        mqtt_user = rev_dict["MQTT_USER"]
        mqtt_pass = rev_dict["MQTT_PASS"]
        sensor_instrument, sensor_variable = rev_dict["SENSOR"].split("/", 1)
        actuator_instrument, actuator_variable = rev_dict["ACTUATOR"].split("/", 1)
        default_setpoint = rev_dict["DEFAULT_SETPOINT"]
    except KeyError as e:
        print(f"Missing required environment variables: {e}")
        sys.exit(1)
    except ValueError as e:
        print(f"Invalid environment variable: {e}")
        sys.exit(1)
    try:
        default_setpoint = float(default_setpoint)
    except ValueError as e:
        print(f"Invalid DEFAULT_SETPOINT value: '{default_setpoint}'. {e}")
        sys.exit(1)

    spc_id = f"{sensor_instrument}-{sensor_variable}--{actuator_instrument}-{actuator_variable}"

    # Initialise publisher singleton
    publisher = mqtt.MQTTPublisher.get_instance(
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        id=f"publisher_{spc_id}",
    )

    k_p = os.getenv("K_P", None)
    k_i = os.getenv("K_I", None)
    k_d = os.getenv("K_D", None)
    k_aw = os.getenv("K_AW", None)
    k_df = os.getenv("K_DF", None)
    max_output = os.getenv("OUT_MAX", None)
    min_output = os.getenv("OUT_MIN", None)
    max_rate = os.getenv("MAX_RATE", None)

    # create dict of PID parameters and filter out None values
    pid_params = {
        k: float(v)
        for k, v in {
            "k_p": k_p,
            "k_i": k_i,
            "k_d": k_d,
            "k_aw": k_aw,
            "k_df": k_df,
            "max": max_output,
            "min": min_output,
            "max_rate": max_rate,
        }.items()
        if v is not None
    }

    # Create SetpointController instance
    spc = SetpointController(
        mqtt_host=mqtt_host,
        mqtt_user=mqtt_user,
        mqtt_pass=mqtt_pass,
        heartbeat_interval=heartbeat_interval,
        spc_id=spc_id,
        sensor_instrument=sensor_instrument,
        sensor_variable=sensor_variable,
        default_setpoint=default_setpoint,
        actuator_instrument=actuator_instrument,
        actuator_variable=actuator_variable,
        **pid_params,
    )

    spc.start_heartbeat_loop()

    print(f"Exiting...")


class SetpointController:
    """Setpoint controller, which has a PID controller and its MQTT client."""

    class State:
        """Setpoint controller orchestration state. PID values live only in the PID."""

        __slots__ = [
            "_status",
            "_sensor_setpoint",
            "_sensor_measurement",
            "_actuator_setpoint",
            "_paused",
            "experiment_id",
            "controller_paused",
        ]

        item_keys = tuple(slot.lstrip("_") for slot in __slots__)

        allowed_status = [
            "idle",
            "adjusting",
            "ready",
            "paused",
            "error",
        ]

        def __init__(self):
            self._status = "idle"
            self._sensor_setpoint = None
            self._sensor_measurement = None
            self._actuator_setpoint = None
            self._paused = False
            self.experiment_id = None
            self.controller_paused = False

        def as_dict(self):
            return {
                "state": {
                    "status": self.status,
                    "sensor_measurement": self.sensor_measurement,
                    "actuator_setpoint": self.actuator_setpoint,
                    "experiment_id": self.experiment_id,
                },
                "setpoints": {
                    "sensor_setpoint": self.sensor_setpoint,
                },
            }

        @property
        def status(self) -> str:
            return self._status

        @status.setter
        def status(self, value: str):
            if value not in self.allowed_status:
                raise ValueError(
                    f"Invalid status: {value}. Allowed values are: {self.allowed_status}"
                )
            self._status = value
            if value == "idle":
                self._sensor_setpoint = None
                self._sensor_measurement = None
                self._actuator_setpoint = None
                self._paused = False
                self.experiment_id = None
                self.controller_paused = False

        @property
        def paused(self) -> bool:
            return self._paused

        @paused.setter
        def paused(self, value: bool):
            if not isinstance(value, bool):
                raise TypeError(f"Paused must be a boolean value, got {type(value)}")
            self._paused = value
            if value:
                self._status = "paused"
            elif self._status == "paused":
                self._status = "adjusting"

        @property
        def sensor_setpoint(self):
            return getattr(self, "_sensor_setpoint", None)

        @sensor_setpoint.setter
        def sensor_setpoint(self, value: float):
            if not isinstance(value, (int, float)):
                raise TypeError(
                    f"Sensor setpoint must be a float value, got {type(value)}"
                )
            self._sensor_setpoint = value

        @property
        def sensor_measurement(self):
            return getattr(self, "_sensor_measurement", None)

        @sensor_measurement.setter
        def sensor_measurement(self, value: float):
            if not isinstance(value, (int, float)):
                raise TypeError(
                    f"Sensor measurement must be a float value, got {type(value)}"
                )
            self._sensor_measurement = value

        @property
        def actuator_setpoint(self):
            return getattr(self, "_actuator_setpoint", None)

        @actuator_setpoint.setter
        def actuator_setpoint(self, value: float):
            if not isinstance(value, (int, float)):
                raise TypeError(
                    f"Actuator setpoint must be a float value, got {type(value)}"
                )
            self._actuator_setpoint = value

    def __init__(
        self,
        mqtt_host: str,
        mqtt_user: str,
        mqtt_pass: str,
        heartbeat_interval: float,
        spc_id: str,
        sensor_instrument: str,
        sensor_variable: str,
        default_setpoint: float,
        actuator_instrument: str,
        actuator_variable: str,
        **pid_params,
    ):
        self.heartbeat_interval = heartbeat_interval
        self.sensor_instrument = sensor_instrument
        self.sensor_variable = sensor_variable
        self.default_setpoint = default_setpoint
        self.actuator_instrument = actuator_instrument
        self.actuator_variable = actuator_variable
        self.spc_id = spc_id
        self.disable_on_pause = True

        # Initialize PID controller
        self.pid = PID(
            **pid_params,
        )

        # Initialize MQTT client
        self.client = mqtt.MQTTClient(
            id=spc_id,
            callback=SetpointController.on_message,
            topics=[
                f"instruments/{sensor_instrument}/{sensor_variable}/setpoint",
                f"instruments/{sensor_instrument}/{sensor_variable}/measurement",
                f"ui/manual_control/instruments/{sensor_instrument}/{sensor_variable}/setpoint",
                f"ui/manual_control/setpoint_controllers/{spc_id}/pause",
                f"ui/manual_control/setpoint_controllers/{spc_id}/resume",
                f"setpoint_controllers/{spc_id}/configure",
                "controller/command/start",
                "controller/event/end",
                "controller/command/stop",
                "controller/command/reset",
                "controller/command/pause",
                "controller/command/resume",
            ],
            broker_address=mqtt_host,
            user=mqtt_user,
            password=mqtt_pass,
            obj=self,
        )

        self.state = SetpointController.State()
        print(f"SPC initialised: {self.spc_id}")
        self.state.sensor_setpoint = default_setpoint
        print(f"Default setpoint set: {self.default_setpoint}")

    @staticmethod  # Prevents passing 'self' as first argument, conflicting with MQTTClient callback signature
    def on_message(client, msg, spc):
        """Callback function for handling sensor messages."""
        try:
            message = mqtt_val.validate_message(msg.topic, msg.payload)
        except mqtt_val.MQTTValidationException as e:
            mqtt_val.print_and_publish_error("error/setpoint_controller", e)
            spc.state.status = "error"
            spc.publish_heartbeat()
            return

        if msg.topic == f"setpoint_controllers/{spc.spc_id}/configure":
            for k, v in message.items():
                if k not in ["experiment_id", "disable_on_pause", "pid"]:
                    error = (
                        f"Cannot configure spc parameter: {k}. Aborting configuration."
                    )
                    mqtt.MQTTPublisher.get_instance().publish(
                        "error/setpoint_controller",
                        json.dumps(
                            {"code": "spc_configuration_error", "message": error}
                        ),
                    )
                    spc.publish_heartbeat()
                    return
            experiment_id = message.get("experiment_id", None)
            disable_on_pause = message.get("disable_on_pause", None)
            pid_config = message.get("pid", {})
            not_configurable = []
            for k, v in pid_config.items():
                if k not in spc.pid.configurable:
                    not_configurable.append(k)
            if not_configurable:
                e = ", ".join(not_configurable)
                error = f"Cannot configure PID parameter: {e}. Aborting configuration."
                mqtt.MQTTPublisher.get_instance().publish(
                    "error/setpoint_controller",
                    json.dumps({"code": "pid_configuration_error", "message": error}),
                )
            elif (
                pid_config or disable_on_pause is not None
            ) and spc.state.experiment_id is not None:
                error = (
                    "Cannot configure PID or disable_on_pause while experiment "
                    f"{spc.state.experiment_id} is running. Aborting configuration."
                )
                mqtt.MQTTPublisher.get_instance().publish(
                    "error/setpoint_controller",
                    json.dumps({"code": "pid_configuration_error", "message": error}),
                )
            else:
                if experiment_id is not None:
                    spc.state.experiment_id = experiment_id
                if disable_on_pause is not None:
                    spc.disable_on_pause = disable_on_pause
                for k, v in pid_config.items():
                    setattr(spc.pid, k, v)
            spc.publish_heartbeat()
            return

        if msg.topic == "controller/command/reset":
            # Sent by the controller when it starts, or requested (e.g. from the UI): end any experiment
            # (and its pause), and go back to the default setpoint.
            if spc.state.experiment_id is not None:
                source = message.get("source", "unknown source")
                error = (
                    f"[{spc.spc_id}] Experiment {spc.state.experiment_id} "
                    f"ended by reset from {source}."
                )
                if source == "ui":
                    print(f"WARNING: {error}")
                else:
                    print(f"ERROR: {error}")
                    mqtt.MQTTPublisher.get_instance().publish(
                        "error/setpoint_controller",
                        json.dumps({"code": "experiment_reset", "message": error}),
                    )
            spc.state.experiment_id = None
            spc.state.controller_paused = False
            spc.state.paused = False
            spc.pid.reset_time()
            spc.state.sensor_setpoint = spc.default_setpoint
            print(f"Reset. Moving to default setpoint: {spc.default_setpoint}")
            return

        if msg.topic.startswith("ui/manual_control/instruments/"):
            setpoint = message.get("value")
            if spc.state.controller_paused:
                print(f"Manual setpoint received: {setpoint}.")
                spc.state.sensor_setpoint = setpoint
            else:
                print(
                    f"WARNING: Received manual setpoint {setpoint}, but experiment "
                    f"{spc.state.experiment_id} is not paused. "
                    "Manual control is only allowed while paused. Ignoring..."
                )
        elif msg.topic.endswith("/setpoint"):
            setpoint = message.get("value")
            if spc.state.sensor_setpoint != setpoint:
                print(f"New setpoint received: {setpoint}.")
                spc.state.sensor_setpoint = setpoint
        elif msg.topic.endswith("/measurement"):
            spc.state.sensor_measurement = message.get("value")
            if spc.state.paused:
                # Back to paused if it was in error
                spc.state.status = "paused"
            elif (
                spc.state.sensor_setpoint is not None
                and spc.state.sensor_measurement is not None
            ):
                spc.state.status = "adjusting"
                spc.state.actuator_setpoint = spc.pid.step(
                    spc.state.sensor_measurement, spc.state.sensor_setpoint
                )
                mqtt.MQTTPublisher.get_instance().publish(
                    f"instruments/{spc.actuator_instrument}/{spc.actuator_variable}/setpoint",
                    json.dumps({"value": spc.state.actuator_setpoint}),
                )
        elif msg.topic == "controller/command/start":
            spc.state.experiment_id = message["experiment_id"]
            print(f"Experiment started: {spc.state.experiment_id}")
        elif msg.topic in [
            "controller/command/pause",
            "controller/command/resume",
            f"ui/manual_control/setpoint_controllers/{spc.spc_id}/pause",
            f"ui/manual_control/setpoint_controllers/{spc.spc_id}/resume",
        ]:
            # Pausing or resuming the experiment, or this spc by hand while the experiment is paused
            manual = msg.topic.startswith("ui/manual_control/")
            exp_id = message.get("experiment_id")
            if exp_id != spc.state.experiment_id:
                print(
                    f"Received {msg.topic} for experiment {exp_id}, "
                    f"but current experiment is {spc.state.experiment_id}. Ignoring..."
                )
            elif manual and not spc.state.controller_paused:
                print(
                    f"WARNING: Received {msg.topic}, but experiment {exp_id} is not paused. "
                    "Manual control is only allowed while paused. Ignoring..."
                )
            elif msg.topic.endswith("/pause"):
                if not manual:
                    spc.state.controller_paused = True
                if manual or spc.disable_on_pause:
                    if manual:
                        print(f"Spc {spc.spc_id} paused through manual control.")
                    else:
                        print(f"Experiment {exp_id} paused, pausing spc {spc.spc_id}.")
                    spc.state.paused = True
                else:
                    print(
                        f"Experiment {exp_id} paused, "
                        f"spc {spc.spc_id} still active (disable_on_pause is false)."
                    )
            else:
                if not manual:
                    spc.state.controller_paused = False
                if spc.state.paused:
                    if manual:
                        print(f"Spc {spc.spc_id} activated through manual control.")
                    else:
                        print(f"Experiment {exp_id} resumed, spc {spc.spc_id} active.")
                    spc.state.paused = False
                    spc.pid.reset_time()
        elif msg.topic in ["controller/event/end", "controller/command/stop"]:
            exp_id = message.get("experiment_id")
            if exp_id == spc.state.experiment_id:
                spc.state.sensor_setpoint = spc.default_setpoint
                spc.state.experiment_id = None
                spc.state.controller_paused = False
                spc.state.paused = False
                spc.pid.reset_time()
                print(
                    f"Experiment ended: {exp_id}. "
                    f"Moving to default setpoint: {spc.default_setpoint}"
                )
            else:
                print(
                    f"Received end/stop for experiment {exp_id}, "
                    f"but current experiment is {spc.state.experiment_id}. Ignoring..."
                )

    def start_heartbeat_loop(self):
        """Start the heartbeat loop to publish SPC status at regular intervals."""
        while self.pid.healthy:
            self.publish_heartbeat()
            t.sleep(self.heartbeat_interval)

    def publish_heartbeat(self):
        """Publish the current status of the SPC, including PID controller config."""
        heartbeat = self.state.as_dict()
        heartbeat["config"] = {
            "sensor": f"{self.sensor_instrument}/{self.sensor_variable}",
            "actuator": f"{self.actuator_instrument}/{self.actuator_variable}",
            "disable_on_pause": self.disable_on_pause,
            "pid": self.pid.get_config(),
        }
        mqtt.MQTTPublisher.get_instance().publish(
            f"setpoint_controllers/{self.spc_id}/heartbeat",
            json.dumps(heartbeat),
        )


if __name__ == "__main__":
    main()  # pragma: no cover
