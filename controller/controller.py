import sys
import os

import time as t
import json
import textwrap
import yaml

from utils import mqtt_clients as mqtt
from utils import comodo_config

from src.controller_helper import (
    get_env_or_secret,
    recover_lost_experiment,
    in_background,
)
from src.controller_state import cstate
from src.on_watchdog_message import on_watchdog_message
from src.on_watchdog_timer_message import on_wd_timer_message
from src.on_ui_message import on_ui_message
from src.on_controller_message import c_idle
from src.on_timer_message import on_timer_message
from src.on_heartbeat_message import on_heartbeat_message

# The UI's requests to the controller
UI_TOPICS = ["ui/start", "ui/stop", "ui/pause", "ui/resume", "ui/reset"]


def main():
    print(f"Starting...")
    # Load configuration from env
    expected_env_vars = [
        ["MQTT_HOST"],
        ["MQTT_USER"],
        ["MQTT_PASS", "MQTT_PASS_FILE"],
        ["MQTT_KEEPALIVE"],
        ["INFLUX_BUCKET"],
        ["INFLUX_HOST"],
        ["INFLUX_ORG"],
        ["INFLUX_TOKEN", "INFLUX_TOKEN_FILE"],
    ]
    env_vars = list(os.environ.keys())

    for var_group in expected_env_vars:
        if not any(var in env_vars for var in var_group):
            print(
                f"WARNING: environment variables not set for: {', '.join(var_group)}."
            )

    mqtt_host = os.getenv("MQTT_HOST", "rabbitmq")
    mqtt_user = os.getenv("MQTT_USER", None)
    mqtt_pass = get_env_or_secret("MQTT_PASS", "MQTT_PASS_FILE", None)
    keepalive = int(os.getenv("MQTT_KEEPALIVE", 10))

    # Load comodo.yaml
    config = comodo_config.ComodoConfig().load()

    wdog_state = {
        "interval": config.globals["watchdog_interval"],
        "timeout": config.globals["watchdog_timeout"],
        "time_remaining": None,
        "healthy": False,
    }
    # Initialize controller state
    state = cstate()
    state.config = config
    state.reset()
    print(f"  Creating clients...")

    # Initialise publisher singleton
    publisher = mqtt.MQTTPublisher.get_instance(
        id="publisher_controller",
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )

    # Load MQTT clients
    watchdog = mqtt.MQTTClient(
        id="watchdog",
        callback=on_watchdog_message,
        topics=[
            "watchdog/timer/event/+",
            "watchdog/timer/command/+",
            "controller/heartbeat",
            "error/exception",
        ],
        obj=wdog_state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    wd_timer = mqtt.MQTTClient(
        id="wd_timer",
        # Its timer runs for as long as the controller does
        callback=in_background(on_wd_timer_message),
        topics="watchdog/timer/command/start",
        obj=wdog_state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    ui = mqtt.MQTTClient(
        id="ui",
        callback=on_ui_message,
        topics=UI_TOPICS,
        obj=state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    controller = mqtt.MQTTClient(
        id="controller",
        callback=c_idle,
        topics="controller/#",
        obj=state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    timer = mqtt.MQTTClient(
        id="timer",
        # Its timers wait for the setpoint durations (and pauses)
        callback=in_background(on_timer_message),
        topics="controller/timer/#",
        obj=state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    heartbeat = mqtt.MQTTClient(
        id="heartbeat",
        callback=on_heartbeat_message,
        topics=["instruments/+/heartbeat", "setpoint_controllers/+/heartbeat"],
        obj=state,
        broker_address=mqtt_host,
        user=mqtt_user,
        password=mqtt_pass,
        keepalive=keepalive,
    )
    # measurement = mqtt.MQTTClient("measurement", on_client_message, topics="measurement/#")

    publisher.client.publish(
        "watchdog/timer/command/start", json.dumps({"source": "controller"})
    )
    t.sleep(1)
    if wdog_state["healthy"]:
        print(f"Controller started successfully.")
        recover_lost_experiment()
        publisher.client.publish(
            "controller/command/reset", json.dumps({"source": "controller"})
        )
    else:
        print(f"Controller failed to start. watchdog unhealthy.")
    while wdog_state["healthy"]:
        controller.publish("controller/heartbeat", json.dumps(state.heartbeat()))
        if state.status == "error":
            print("Controller in error state. Stopping...")
            publisher.client.publish(
                "controller/command/stop",
                json.dumps({"experiment_id": state.experiment_id}),
            )
        state.stop_timed_out_failure_pause()
        t.sleep(config.globals["heartbeat_interval"])

    print(f"Exiting...")


if __name__ == "__main__":
    main()  # pragma: no cover
