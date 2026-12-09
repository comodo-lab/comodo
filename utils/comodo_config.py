import yaml


def find_missing_params(dict_obj, required_params):
    """
    Tries to find required parameters in the given dictionary.
    Required parameters are specified as a list of strings, where each string is a dot-separated path to the parameter in the nested dictionary.
    For example, "global.heartbeat.interval" would look for dict_obj["global"]["heartbeat"]["interval"].

    Returns None if all required parameters are present, otherwise returns string with the concatenated missing parameters.
    """
    missing_params = []
    for param in required_params:
        try:
            # Navigate through the nested dictionary using the dot notation
            keys = param.split(".")
            value = dict_obj
            for k in keys:
                value = value[k]
        except KeyError:
            missing_params.append(param)

    if missing_params == []:
        return None

    if len(missing_params) > 1:
        missing_str = "', '".join(missing_params[:-1])
        missing_str = f"'{missing_str}' and '{missing_params[-1]}' parameters"
    else:
        missing_str = f"'{missing_params[0]}' parameter"
    return missing_str


class ComodoConfig:
    def __init__(self, path="/app/comodo.yaml"):
        # Path to the config file
        self.path = path

        # Initialise the instance variables
        self.raw = {}  # Raw: Parsed yaml config file

        # Global Parameters
        self.globals = {
            "heartbeat_interval": None,
            "watchdog_interval": None,
            "watchdog_timeout": None,
            "instrument_setup_wait": None,
            "max_missed_heartbeats": None,
            "bad_state_tolerance": None,
            "missed_setpoint_tolerance": None,
            "on_experiment_failure": None,
            "pause_timeout": None,
        }

        # Instruments and their variables
        self.instruments = {}
        self.sensors = {}
        self.actuators = {}
        self.spcs = {}

    def load(self):
        """
        Loads the configuration from a YAML file and populates the instance variables.
        """
        # Load the YAML configuration file
        with open(self.path, "r") as f:
            self.raw = yaml.safe_load(f)

        # Populate global parameters
        self.populate_globals()

        # Populate instruments
        self.populate_instruments()

        # Populate variables
        self.populate_sensors_actuators_spcs()

        return self

    def populate_globals(self):
        """
        Populate global parameters from the configuration
        """
        # Check for required global parameters and raise KeyError if any are missing
        req_params = [
            "global.heartbeat.interval",
            "global.watchdog.interval",
            "global.watchdog.timeout",
            "global.instrument_setup.wait",
            "global.experiment_monitoring.max_missed_heartbeats",
            "global.experiment_monitoring.bad_state_tolerance",
            "global.experiment_monitoring.missed_setpoint_tolerance",
        ]
        missing_params = find_missing_params(self.raw, req_params)
        if missing_params:
            raise KeyError(f"Missing {missing_params} in configuration.")

        glob = self.raw["global"]
        # Populate the globals dictionary with the values from the configuration
        self.globals["heartbeat_interval"] = glob["heartbeat"]["interval"]
        self.globals["watchdog_interval"] = glob["watchdog"]["interval"]
        self.globals["watchdog_timeout"] = glob["watchdog"]["timeout"]
        self.globals["instrument_setup_wait"] = glob["instrument_setup"]["wait"]
        exp_mon = glob["experiment_monitoring"]
        self.globals["max_missed_heartbeats"] = exp_mon["max_missed_heartbeats"]
        self.globals["bad_state_tolerance"] = exp_mon["bad_state_tolerance"]
        self.globals["missed_setpoint_tolerance"] = exp_mon["missed_setpoint_tolerance"]

        # Check that all required global parameters are positive numbers
        for key, value in self.globals.items():
            if key in ("on_experiment_failure", "pause_timeout"):
                continue
            if not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(
                    f"Global parameter '{key}' must be a positive number. Found: {value}"
                )

        # Check that the watchdog timeout is greater than the watchdog interval
        if self.globals["watchdog_timeout"] <= self.globals["watchdog_interval"]:
            raise ValueError(
                f"Global parameter 'watchdog_timeout' must be greater than 'watchdog_interval'."
            )

        self.populate_experiment_failure(exp_mon)

    def populate_experiment_failure(self, exp_mon):
        """
        Configure what to do when an experiment fails: stop it (default), or pause it for up to pause_timeout seconds.
        """
        EXPERIMENT_FAILURE_ACTIONS = ("stop", "pause")
        action = exp_mon.get("on_experiment_failure", "stop")
        if action not in EXPERIMENT_FAILURE_ACTIONS:
            raise ValueError(
                f"Global parameter 'on_experiment_failure' must be one of {EXPERIMENT_FAILURE_ACTIONS}. Found: {action}"
            )
        pause_timeout = exp_mon.get("pause_timeout")
        if action == "pause" and pause_timeout is None:
            raise ValueError(
                "Global parameter 'pause_timeout' is required when 'on_experiment_failure' is 'pause'."
            )
        if pause_timeout is not None and (
            not isinstance(pause_timeout, (int, float)) or pause_timeout <= 0
        ):
            raise ValueError(
                f"Global parameter 'pause_timeout' must be a positive number. Found: {pause_timeout}"
            )
        self.globals["on_experiment_failure"] = action
        self.globals["pause_timeout"] = pause_timeout

    def populate_instruments(self):
        """
        Populate instruments from the configuration
        Expects to find firmware, address, and variables for each instrument
        """
        try:
            instruments_config = self.raw["instruments"]
        except KeyError:
            raise KeyError(f"Missing 'instruments' section in configuration.")

        for instrument_name, instrument_data in instruments_config.items():
            req_params = ["firmware", "address", "variables"]
            missing_params = find_missing_params(instrument_data, req_params)
            if missing_params:
                raise KeyError(
                    f"Missing {missing_params} for instrument '{instrument_name}' in configuration."
                )
            if len(instrument_data["variables"]) == 0:
                raise ValueError(
                    f"Instrument '{instrument_name}' must have at least one variable defined."
                )

        for instrument_name, instrument_data in instruments_config.items():
            self.instruments[instrument_name] = {
                "firmware": instrument_data["firmware"],
                "address": instrument_data["address"],
                "device_id": str(instrument_data.get("device_id", "")),
                "simulate": instrument_data.get("simulate", False),
                "simulation_inputs": instrument_data.get("simulation_inputs") or {},
                "variables": instrument_data["variables"],
                "default_setpoints": {
                    var_name: var_data["default_setpoint"]
                    for var_name, var_data in instrument_data["variables"].items()
                    if var_data.get("default_setpoint") is not None
                },
                "safe_stop_setpoints": {
                    var_name: var_data["actuator"]["safe_stop_setpoint"]
                    for var_name, var_data in instrument_data["variables"].items()
                    if var_data.get("actuator", {}).get("safe_stop_setpoint")
                    is not None
                },
                "measurement_intervals": {
                    var_name: var_data["sensor"]["interval"]
                    for var_name, var_data in instrument_data["variables"].items()
                    if var_data.get("sensor", {}).get("interval") is not None
                },
            }

        self.check_shared_addresses()
        self.check_simulation_inputs()

    def check_simulation_inputs(self):
        """
        Raises an error if an instrument's simulation_inputs is not a map of names (the ones its firmware expects)
        to variables with a sensor of other instruments, as "instrument/variable".
        In simulation, the instrument receives their measurements, which its firmware may use to simulate its own.
        """
        for instrument_name, instrument in self.instruments.items():
            simulation_inputs = instrument["simulation_inputs"]
            if not isinstance(simulation_inputs, dict):
                raise ValueError(
                    f"Invalid simulation_inputs for instrument '{instrument_name}': {simulation_inputs}. "
                    "Expected a map of {name: instrument/variable}."
                )
            for input_name, source in simulation_inputs.items():
                input_instrument, _, input_variable = str(source).partition("/")
                variable = (
                    self.instruments.get(input_instrument, {})
                    .get("variables", {})
                    .get(input_variable)
                )
                if (
                    input_instrument == instrument_name
                    or not isinstance(variable, dict)
                    or "sensor" not in variable
                ):
                    raise ValueError(
                        f"Invalid simulation input '{input_name}' ({source}) for instrument '{instrument_name}'. "
                        "Expected a variable with a sensor of another instrument, as 'instrument/variable'."
                    )

    def check_shared_addresses(self):
        """
        Raises an error if several (not simulated) instruments use the same serial address (e.g. /dev/ttyUSB0).
        Each instrument's firmware runs in its own container, which opens it, so their messages can get mixed up
        (e.g. one reads the other's reply), causing intermittent errors, or even wrong measurements.
        An I2C bus (e.g. /dev/i2c-1) can be shared, as each transfer is addressed to one device on it,
        so it only raises if they also use the same device_id (their I2C address).
        """
        instruments_by_address = {}
        for instrument_name, instrument in self.instruments.items():
            address = str(instrument["address"])
            if instrument["simulate"] or not address.startswith("/dev/"):
                continue
            device_id = (
                instrument["device_id"] if address.startswith("/dev/i2c-") else None
            )
            instruments_by_address.setdefault((address, device_id), []).append(
                instrument_name
            )
        for (address, device_id), instrument_names in instruments_by_address.items():
            if len(instrument_names) > 1:
                if device_id is not None:
                    address = f"{address}, device_id '{device_id}'"
                raise ValueError(
                    f"Instruments {', '.join(instrument_names)} use the same address ({address}). "
                    "Each opens it from its own firmware container, so their messages would get mixed up, "
                    "causing errors or wrong measurements. "
                    "Give each instrument its own address (or device_id, on an I2C bus)."
                )

    def populate_sensors_actuators_spcs(self):
        """
        Populates the sensors, actuators and setpoint controllers from the configuration.
        Iterates through each instrument and its variables, creating a unique key for each variable in the format "instrument_name/variable_name".
        """
        for instrument_name, instrument_data in self.instruments.items():
            for variable_name, variable_data in instrument_data["variables"].items():
                # Create a unique key for each variable
                var_key = f"{instrument_name}/{variable_name}"

                missing_params = find_missing_params(variable_data, ["min", "max"])
                if missing_params:
                    raise KeyError(
                        f"Missing {missing_params} for variable '{var_key}' in configuration."
                    )
                # Make sure default and safe setpoints are within variable's range
                var_min, var_max = variable_data["min"], variable_data["max"]
                actuator_data = variable_data.get("actuator") or {}
                for setpoint_name, setpoint in [
                    ("default_setpoint", variable_data.get("default_setpoint")),
                    ("safe_stop_setpoint", actuator_data.get("safe_stop_setpoint")),
                ]:
                    if setpoint is not None and not var_min <= setpoint <= var_max:
                        raise ValueError(
                            f"The {setpoint_name} of variable '{var_key}' ({setpoint}) "
                            f"is outside its range ({var_min} to {var_max})."
                        )

                # If there is a relevant tag, add the variable to the appropriate dictionary
                if "sensor" in variable_data:
                    self.sensors[var_key] = variable_data["sensor"].copy()
                    self.sensors[var_key]["min"] = variable_data["min"]
                    self.sensors[var_key]["max"] = variable_data["max"]
                    if "unit" in variable_data:
                        self.sensors[var_key]["unit"] = variable_data["unit"]
                    if "default_setpoint" in variable_data:
                        self.sensors[var_key]["default_setpoint"] = variable_data[
                            "default_setpoint"
                        ]
                    if "tolerance" in variable_data:
                        self.sensors[var_key]["tolerance"] = variable_data["tolerance"]
                if "actuator" in variable_data:
                    self.actuators[var_key] = variable_data["actuator"].copy()
                    self.actuators[var_key]["driving_sensor"] = var_key
                # If the variable is linked to a Setpoint Controller (SPC), add it to the SPCs dictionary
                if "setpoint_controller" in variable_data:
                    if "actuator" not in variable_data:
                        raise KeyError(
                            "SPC can only be linked to a variable with an 'actuator' in configuration."
                            f" Variable '{var_key}' does not have an 'actuator' defined."
                        )
                    spc_data = variable_data["setpoint_controller"].copy()
                    missing_params = find_missing_params(spc_data, ["external_sensor"])
                    if missing_params:
                        raise KeyError(
                            f"Missing {missing_params} for SPC linked to variable '{var_key}' in configuration."
                        )
                    self.actuators[var_key]["driving_sensor"] = spc_data[
                        "external_sensor"
                    ]
                    spc_data["actuator"] = var_key
                    spc_sensor = spc_data["external_sensor"]
                    spc_id = f"{spc_sensor}--{var_key}".replace("/", "-")
                    self.spcs[spc_id] = spc_data

        # Make sure each actuator has a safe_stop_setpoint, and each driving sensor is defined with a default_setpoint and tolerance
        for actuator_key, actuator_data in self.actuators.items():
            if "safe_stop_setpoint" not in actuator_data:
                raise KeyError(
                    f"Actuator '{actuator_key}' does not have a 'safe_stop_setpoint' defined."
                )
            driving_sensor_key = actuator_data["driving_sensor"]
            if driving_sensor_key not in self.sensors:
                raise KeyError(
                    f"Driving sensor '{driving_sensor_key}' for actuator '{actuator_key}' not found in sensors."
                )
            if "default_setpoint" not in self.sensors[driving_sensor_key]:
                raise KeyError(
                    f"Driving sensor '{driving_sensor_key}' for actuator '{actuator_key}' does not have a 'default_setpoint' defined."
                )
            if "tolerance" not in self.sensors[driving_sensor_key]:
                raise KeyError(
                    f"Driving sensor '{driving_sensor_key}' for actuator '{actuator_key}' does not have a 'tolerance' defined."
                )

    def get_expected_heartbeat(self, instrument_name):
        """
        Returns the expected heartbeat config for a given instrument.
        Constructs the canonical heartbeat config shape from the instrument's
        comodo.yaml data, matching what the firmware should publish.
        """
        try:
            inst = self.instruments[instrument_name]
        except KeyError:
            raise KeyError(
                f"Instrument '{instrument_name}' not found in configuration."
            )

        external_actuators = {}
        for spc in self.spcs.values():
            instr, var = spc["external_sensor"].split("/")
            if instrument_name == instr:
                external_actuators[var] = spc["actuator"]

        # With the range of each input's source, as the firmware gets it
        simulation_inputs = {}
        for input_name, source in inst["simulation_inputs"].items():
            input_instrument, input_variable = source.split("/")
            variable = self.instruments[input_instrument]["variables"][input_variable]
            simulation_inputs[input_name] = {
                "source": source,
                "min": variable["min"],
                "max": variable["max"],
            }

        return {
            "name": instrument_name,
            "firmware": inst["firmware"],
            "address": inst["address"],
            "device_id": inst["device_id"],
            "simulate": inst["simulate"],
            "variables": list(inst["variables"].keys()),
            "default_setpoints": inst["default_setpoints"],
            "external_actuators": external_actuators,
            "safe_stop_setpoints": inst["safe_stop_setpoints"],
            "measurement_intervals": inst["measurement_intervals"],
            "variable_ranges": {
                var_name: {"min": var_data["min"], "max": var_data["max"]}
                for var_name, var_data in inst["variables"].items()
            },
            "simulation_inputs": simulation_inputs,
            "heartbeat_interval": self.globals["heartbeat_interval"],
            "max_missed_heartbeats": self.globals["max_missed_heartbeats"],
            "on_experiment_failure": self.globals["on_experiment_failure"],
            "pause_timeout": self.globals["pause_timeout"],
            "experiment": {},  # This is reserved for the live experiment config, which is arbitrary
        }

    def get_default_experiment(self):
        """
        Iterates over the actuators to generate the default experiment.
        The experiment is expected to configure the setpoints that drive each actuator.
        For regular actuators, this is the setpoint for the same variable's sensor.
        For SPC controlled actuators, this is the setpoint for the SPC's external sensor.

        Returns a list of dicts with one element, the row for time 0, with the default setpoints and profiles.
        """
        row = {"time": 0}
        for actuator_key, actuator_data in self.actuators.items():
            setpoint_key = actuator_data["driving_sensor"]
            row[setpoint_key] = self.sensors[setpoint_key]["default_setpoint"]
            row[f"{setpoint_key}_profile"] = actuator_data.get("profile", "linear")

        default_experiment = [row]

        return default_experiment
