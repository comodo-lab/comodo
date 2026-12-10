"""
Keeps the latest heartbeat of the controller, instruments and setpoint controllers,
received over MQTT, so the Dash callbacks can read them without querying InfluxDB.
"""

import json
import threading
import time

from utils.mqtt_clients import MQTTClient

CONTROLLER_TOPIC = "controller/heartbeat"
# Global state of the heartbeats received over MQTT. The Dash callbacks read this state.
_timeout = None  # Set as heartbeat_interval*2 when start() is called
_sources = []  # Instruments and setpoint controllers expected to send heartbeats
_counter = 0  # Increases with every heartbeat, used to check when something arrived
_latest = {}  # topic -> {"payload": dict, "received": epoch seconds}
_lock = threading.Lock()


def instrument_topic(name):
    return f"instruments/{name}/heartbeat"


def spc_topic(spc_id):
    return f"setpoint_controllers/{spc_id}/heartbeat"


def get_sources(config):
    """
    Returns the heartbeat sources of the instruments and setpoint controllers in the
    ComodoConfig, as a list of {"topic", "label", "kind"} in config order.
    """
    sources = [
        {"topic": instrument_topic(name), "label": name, "kind": "instrument"}
        for name in config.instruments
    ]
    sources += [
        {
            "topic": spc_topic(spc_id),
            "label": f"{spc['external_sensor']} → {spc['actuator']}",
            "kind": "spc",
        }
        for spc_id, spc in config.spcs.items()
    ]
    return sources


def on_heartbeat(client, msg, obj):
    global _counter
    try:
        payload = json.loads(msg.payload)
    except ValueError as e:
        print(f"Invalid heartbeat on {msg.topic}: {e}")
        return
    with _lock:
        _latest[msg.topic] = {"payload": payload, "received": time.time()}
        _counter += 1


def snapshot(now=None):
    """
    Returns the expected sources, the latest heartbeats, the counter and the topics that have gone quiet.
    """
    now = now or time.time()
    with _lock:
        latest = dict(_latest)
        counter = _counter
    stale = sorted(t for t, hb in latest.items() if now - hb["received"] > _timeout)
    return {
        "sources": list(_sources),
        "counter": counter,
        "heartbeats": latest,
        "stale": stale,
    }


def controller_state(data):
    """
    Returns the state and experiment_id in the latest controller heartbeat of a
    snapshot, or None if there is no recent heartbeat.
    """
    heartbeat = (data or {}).get("heartbeats", {}).get(CONTROLLER_TOPIC)
    if heartbeat is None or CONTROLLER_TOPIC in data["stale"]:
        return None
    state = heartbeat["payload"].get("state", {})
    config = heartbeat["payload"].get("config", {})
    return (state.get("status"), config.get("experiment_id"))


def spc_state(data, spc_id):
    """The state in the setpoint controller's recent heartbeat, or None if it has none."""
    topic = spc_topic(spc_id)
    heartbeat = (data or {}).get("heartbeats", {}).get(topic)
    if heartbeat is None or topic in data.get("stale", []):
        return None
    return heartbeat["payload"].get("state", {})


def spc_status(data, spc_id):
    """The status in the setpoint controller's recent heartbeat, or None if it has none."""
    return (spc_state(data, spc_id) or {}).get("status")


def spc_regulating(data, spc_id):
    """
    Whether the setpoint controller is driving its actuator: it has a recent heartbeat, and isn't paused.
    """
    return spc_status(data, spc_id) not in (None, "paused")


def experiment_paused(data):
    """
    Whether the experiment is paused, from the controller's latest heartbeat,
    or if it has none (e.g. it is down), from the instruments' (any of them paused),
    so manual control is still possible without the controller.
    """
    current = controller_state(data)
    if current is not None:
        return current[0] == "paused"
    stale = (data or {}).get("stale", [])
    return any(
        heartbeat["payload"].get("state", {}).get("status") == "paused"
        for topic, heartbeat in (data or {}).get("heartbeats", {}).items()
        if topic.startswith("instruments/") and topic not in stale
    )


def start(config, id, **mqtt_kwargs):
    """
    Subscribes to the heartbeats of the controller, instruments and
    setpoint controllers in the ComodoConfig.
    """
    global _timeout, _sources
    _timeout = config.globals["heartbeat_interval"] * 2
    _sources = get_sources(config)
    topics = [s["topic"] for s in _sources]
    topics.append(CONTROLLER_TOPIC)
    MQTTClient(id=id, callback=on_heartbeat, topics=topics, **mqtt_kwargs)
