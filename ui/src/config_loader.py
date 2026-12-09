import copy
import uuid

from utils.comodo_config import ComodoConfig
from utils.pid import PID

CALIBRATION_DEFAULTS = '{"offset": 0, "scaling": 1}'
PID_DEFAULTS = PID().get_config()
PID_NAME_MAP = {
    "k_p": "Proportional",
    "k_i": "Integral",
    "k_d": "Derivative",
    "k_aw": "Anti-Windup",
    "k_df": "Derivative Filter",
    "max_rate": "Max Rate of Change",
}


class UiConfig:
    """UI-specific views over the shared Comodo configuration."""

    def __init__(self, config_path=None, path=None):
        self.config = ComodoConfig(path=config_path or path or "/app/comodo.yaml")
        self.config.load()

    @property
    def params(self):
        names = []
        spc_actuators = {spc["actuator"] for spc in self.config.spcs.values()}
        for actuator_name, actuator in self.config.actuators.items():
            if actuator_name not in spc_actuators:
                names.append(actuator["driving_sensor"])
        names.extend(spc["external_sensor"] for spc in self.config.spcs.values())
        return names

    def variable_range(self, name):
        """The (min, max) of an instrument/variable in comodo.yaml."""
        instrument, variable = name.split("/", 1)
        variable_config = self.config.instruments[instrument]["variables"][variable]
        return variable_config["min"], variable_config["max"]

    @property
    def param_dicts(self):
        """
        The variables the experiment sets, with their range, for the manual control panel.
        The sensor of a setpoint controller also has its id ("spc") and actuator, which
        is set directly instead while the setpoint controller isn't regulating.
        """
        spcs = {
            spc["external_sensor"]: (id, spc) for id, spc in self.config.spcs.items()
        }
        dicts = []
        for name in self.params:
            param = {
                "name": name,
                "min": self.config.sensors[name]["min"],
                "max": self.config.sensors[name]["max"],
                "step": 1,
                "default_setpoint": self.config.sensors[name].get(
                    "default_setpoint", 0
                ),
            }
            if name in spcs:
                spc_id, spc = spcs[name]
                actuator_min, actuator_max = self.variable_range(spc["actuator"])
                param["spc"] = spc_id
                param["actuator"] = {
                    "name": spc["actuator"],
                    "min": actuator_min,
                    "max": actuator_max,
                    "step": 1,
                }
            dicts.append(param)
        return dicts

    @property
    def ini_data_dict(self):
        default_row = self.config.get_default_experiment()[0]
        return [{**copy.deepcopy(default_row), "id": str(uuid.uuid4())}]

    @property
    def ini_instrument_dict(self):
        """
        Default instrument live config rows ({name, key, value}), where name is an
        instrument or one of its variables (instrument/variable).
        Every variable driving an actuator gets a tolerance row, with its tolerance in comodo.yaml.
        Every variable gets a calibration row with no calibration, so it is explicit what is
        sent and easy to change. The value is JSON text, as it is edited as text in the table.
        """
        result = []
        driving_sensors = {a["driving_sensor"] for a in self.config.actuators.values()}
        for name in driving_sensors:
            result.append(
                {
                    "name": name,
                    "key": "tolerance",
                    "value": self.config.sensors[name]["tolerance"],
                }
            )
        for instrument_name, instrument in self.config.instruments.items():
            for variable in instrument["variables"]:
                result.append(
                    {
                        "name": f"{instrument_name}/{variable}",
                        "key": "calibration",
                        "value": CALIBRATION_DEFAULTS,
                    }
                )
        return sorted(result, key=lambda row: (row["name"], row["key"]))

    @property
    def ini_spc_dict(self):
        """
        Default setpoint controller rows ({name, k_p, ..., disable_on_pause}) with the PID parameters
        and disable_on_pause from comodo.yaml, or their defaults if not set
        """
        return [
            {
                "name": spc_id,
                **{
                    key: spc.get(key.upper(), PID_DEFAULTS[key]) for key in PID_NAME_MAP
                },
                "disable_on_pause": spc.get("disable_on_pause", True),
            }
            for spc_id, spc in self.config.spcs.items()
        ]

    @property
    def ini_experiment_config(self):
        return [
            {
                "name": "resolution",
                "display_name": "Simulation Resolution (s)",
                "value": 1,
            }
        ]
