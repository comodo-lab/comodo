import copy
import json
import os

DEFAULT_CONFIG = {
    "MQTT_USER": "comodo",
    "MQTT_PASS": "comodo",
    "MQTT_HOST": "rabbitmq",
    "INSTRUMENT_NAME": "No name",
    "FIRMWARE": "None specified",
    "ADDRESS": "",
    "DEVICE_ID": "",
    "SIMULATE": True,
    "ACTIVE_VARIABLES": [],
    "DEFAULT_SETPOINTS": {},
    "EXTERNAL_ACTUATORS": {},
    "SAFE_STOP_SETPOINTS": {},
    "MEASUREMENT_INTERVALS": {},
    "VARIABLE_RANGES": {},
    "SIMULATION_INPUTS": {},
    "HEARTBEAT_INTERVAL": 1.0,
    "MAX_MISSED_HEARTBEATS": 3,
    "ON_EXPERIMENT_FAILURE": "stop",
    "PAUSE_TIMEOUT": None,
    "experiment": {"experiment_id": None},
}


def load_config():
    """
    Load the default configuration and override using the environment

    Returns:
        dict: The configuration object
    """
    # Create config dict
    config = copy.deepcopy(DEFAULT_CONFIG)
    for key, value in DEFAULT_CONFIG.items():
        # Load booleans
        if isinstance(value, bool):
            config[key] = os.getenv(key, str(value)).lower() in ["true", "1", "yes"]
        # Load lists and dicts
        elif isinstance(value, (list, dict)):
            loaded = json.loads(os.getenv(key, json.dumps(value)))
            if loaded is None:
                loaded = {}
            config[key] = loaded
        # Load optional numbers, unset if empty
        elif value is None:
            loaded = os.getenv(key, "")
            config[key] = float(loaded) if loaded else None
        # Load anything else as the type of the default value
        else:
            config[key] = type(value)(os.getenv(key, value))

    return config
