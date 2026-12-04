from dash import (
    Dash,
    dash_table,
    html,
    dcc,
    callback,
    Output,
    Input,
    State,
    no_update,
    ctx,
    MATCH,
    ALL,
    clientside_callback,
)
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate
import plotly.express as px
import uuid
import json
import time


import dash_ag_grid as dag
import dash_daq as daq

import pandas as pd
import plotly.graph_objects as go

from utils.mqtt_clients import MQTTPublisher
import src.saved_configs as sc
import src.heartbeats as hb
import src.instrument_setup as ins
import src.spc_setup as spc

# Seconds to wait for the controller state to change after a click, before giving up
CLICK_TIMEOUT = 5

RESET_MESSAGE = (
    "Reset all instruments and setpoint controllers to their default setpoints?\n\n"
    "This also clears any safe stops, so make sure whatever caused them has been fixed."
)


def get_control_panel(params=[]):
    toggle_label, toggle_color = manual_toggle(False, enabled=False)
    layout = html.Div(
        [
            dbc.Row(
                [
                    dbc.Col(
                        dbc.Button(
                            content("Start experiment", "play-circle"),
                            color="success",
                            id="experiment-button",
                        ),
                        width=6,
                        className="d-grid",
                    ),
                    dbc.Col(
                        # Enabled by update_pause_button while running or paused
                        dbc.Button(
                            content("Pause experiment", "pause-circle"),
                            color="secondary",
                            id="pause-button",
                            disabled=True,
                        ),
                        width=3,
                        className="d-grid",
                    ),
                    dbc.Col(
                        [
                            # Enabled by update_manual_toggle while the experiment is paused
                            dbc.Button(
                                toggle_label,
                                color=toggle_color,
                                id="manual-control-toggle",
                                n_clicks=0,
                                disabled=True,
                            ),
                            # Enabled by update_reset_button while the controller is idle
                            dbc.Button(
                                content(
                                    "Reset", "arrow-counterclockwise", SMALL_ICON_SIZE
                                ),
                                color="warning",
                                id="reset-button",
                                disabled=True,
                            ),
                            dcc.ConfirmDialog(
                                id="reset-confirm", message=RESET_MESSAGE
                            ),
                        ],
                        width=3,
                        className="d-grid gap-2",
                    ),
                ],
                className="g-2",
            ),
            dcc.Store(id="experiment-button-click"),
            # Hidden rather than removed, so its controls keep updating
            dbc.Collapse(
                get_manual_panel(params=params),
                id="manual-control-collapse",
                is_open=False,
            ),
        ],
        className="d-grid gap-2",
    )
    return layout


def manual_toggle(is_open, enabled=True):
    """
    Returns the (content, color) of the manual control toggle:
    blue while it can be opened (paused), and grey while disabled.
    """
    if is_open:
        return content("Hide Manual Control", "sliders", SMALL_ICON_SIZE), "warning"
    take = content("Take Manual Control", "sliders", SMALL_ICON_SIZE)
    return take, TOGGLE_ENABLED_COLOR if enabled else "light"


TOGGLE_ENABLED_COLOR = "info"  # Blue in the Lux theme


@callback(
    Output("manual-control-collapse", "is_open"),
    Output("manual-control-toggle", "children"),
    Output("manual-control-toggle", "color"),
    Output({"type": "control-slider", "index": ALL}, "value"),
    Input("manual-control-toggle", "n_clicks"),
    State("manual-control-collapse", "is_open"),
    State("heartbeat-store", "data"),
    State({"type": "control-slider", "index": ALL}, "id"),
    prevent_initial_call=True,
)
def toggle_manual_control(n_clicks, is_open, data, slider_ids):
    """
    Opens or closes the manual control panel. When opened, its sliders start at the current setpoints.
    """
    # Fires when the tab is rendered, as prevent_initial_call does not apply
    # to inputs inserted by another callback (render_page)
    if not n_clicks:
        raise PreventUpdate
    values = [no_update] * len(slider_ids)
    if not is_open:
        setpoints = [manual_values(data, s["index"])[1] for s in slider_ids]
        values = [no_update if v is None else v for v in setpoints]
    return not is_open, *manual_toggle(not is_open), values


@callback(
    Output("manual-control-toggle", "disabled"),
    Output("manual-control-collapse", "is_open", allow_duplicate=True),
    Output("manual-control-toggle", "children", allow_duplicate=True),
    Output("manual-control-toggle", "color", allow_duplicate=True),
    Input("heartbeat-store", "data"),
    State("manual-control-collapse", "is_open"),
    prevent_initial_call=True,
)
def update_manual_toggle(data, is_open):
    """
    Enables manual control only while the experiment is paused (see hb.experiment_paused),
    and closes the panel when it no longer is (e.g. resumed).
    """
    if hb.experiment_paused(data):
        # Blue while closed, so it shows it can be opened
        return (
            False,
            no_update,
            no_update,
            no_update if is_open else TOGGLE_ENABLED_COLOR,
        )
    if is_open:
        return True, False, *manual_toggle(False, enabled=False)
    return True, no_update, no_update, "light"


@callback(
    Output("reset-button", "disabled"),
    Input("heartbeat-store", "data"),
)
def update_reset_button(data):
    """
    Enables the reset button only while the controller is idle,
    as it doesn't reset a running experiment (it has to be stopped first).
    """
    current = hb.controller_state(data)
    return current is None or current[0] != "idle"


@callback(
    Output("reset-confirm", "displayed"),
    Input("reset-button", "n_clicks"),
    prevent_initial_call=True,
)
def confirm_reset(n_clicks):
    """Asks for confirmation before resetting, as it moves the actuators and clears safe stops."""
    # Fires when the tab is rendered (see toggle_manual_control)
    if not n_clicks:
        raise PreventUpdate
    return True


@callback(
    Output("reset-button", "disabled", allow_duplicate=True),
    Input("reset-confirm", "submit_n_clicks"),
    prevent_initial_call=True,
)
def reset(submit_n_clicks):
    """
    Asks the controller to reset the instruments and setpoint controllers.
    The button is disabled until the next heartbeat update, to prevent double clicks.
    """
    if not submit_n_clicks:
        raise PreventUpdate
    MQTTPublisher.get_instance().publish("ui/reset", json.dumps({"source": "ui"}))
    return True


@callback(
    Output("pause-button", "children"),
    Output("pause-button", "color"),
    Output("pause-button", "disabled"),
    Input("heartbeat-store", "data"),
)
def update_pause_button(data):
    """
    Sets the button from the controller heartbeat: pause while running, resume while paused,
    and disabled otherwise.
    """
    current = hb.controller_state(data)
    if current is not None and current[0] == "running":
        return content("Pause experiment", "pause-circle"), "warning", False
    if current is not None and current[0] == "paused":
        return content("Resume experiment", "play-circle"), "success", False
    return content("Pause experiment", "pause-circle"), "secondary", True


@callback(
    Output("pause-button", "disabled", allow_duplicate=True),
    Input("pause-button", "n_clicks"),
    State("heartbeat-store", "data"),
    prevent_initial_call=True,
)
def pause_or_resume(n_clicks, data):
    """
    Asks the controller to pause the running experiment, or resume the paused one.
    The button is disabled until the next heartbeat update, to prevent double clicks.
    """
    # Fires when the tab is rendered (see toggle_manual_control)
    if not n_clicks:
        raise PreventUpdate
    current = hb.controller_state(data)
    if current is None or current[0] not in ("running", "paused"):
        raise PreventUpdate
    state, experiment_id = current
    topic = "ui/pause" if state == "running" else "ui/resume"
    MQTTPublisher.get_instance().publish(
        topic, json.dumps({"experiment_id": experiment_id})
    )
    return True


# Disables the button in the browser as soon as it is clicked, to prevent double clicks.
# It is enabled again by update_experiment_button once the controller state changes.
clientside_callback(
    "function(n_clicks) { return true; }",
    Output("experiment-button", "disabled", allow_duplicate=True),
    Input("experiment-button", "n_clicks"),
    prevent_initial_call=True,
)


@callback(
    Output("experiment-button", "children", allow_duplicate=True),
    Output("experiment-button-click", "data"),
    Output("hidden-div", "children"),
    Output("experiment-meta-store", "data", allow_duplicate=True),
    Output("instruments-meta-store", "data", allow_duplicate=True),
    Output("config-meta-store", "data", allow_duplicate=True),
    Output("spcs-meta-store", "data", allow_duplicate=True),
    Input("experiment-button", "n_clicks"),
    State("experiment-button", "value"),
    State("heartbeat-store", "data"),
    State("experiment-designer-store", "data"),
    State("instrument-store", "data"),
    State("experiment-config-store", "data"),
    State("spc-store", "data"),
    State("experiment-meta-store", "data"),
    State("instruments-meta-store", "data"),
    State("config-meta-store", "data"),
    State("spcs-meta-store", "data"),
    prevent_initial_call=True,
)
def start_or_stop_experiment(n_clicks, experiment_id, heartbeats, *start_states):
    """
    Stops the running experiment if there is one, otherwise starts a new one.
    """
    if not n_clicks:
        raise PreventUpdate
    click = {"state": hb.controller_state(heartbeats), "time": time.time()}
    if experiment_id:
        client = MQTTPublisher.get_instance()
        client.publish("ui/stop", json.dumps({"experiment_id": experiment_id}))
        return (
            busy("Stopping experiment"),
            click,
            None,
            *[no_update] * len(sc.KINDS),
        )
    return busy("Starting experiment"), click, *start_experiment(*start_states)


def start_experiment(
    table_data,
    instruments,
    exp_config,
    spcs,
    exp_meta,
    inst_meta,
    config_meta,
    spcs_meta,
):
    # Group the instrument setup rows into the live config of each instrument,
    # which needs a tolerance for every variable with setpoints in the experiment
    try:
        instruments_config = ins.to_instrument_config(instruments)
        ins.check_tolerances(instruments_config, ins.experiment_variables(table_data))
    except ValueError as e:
        print(f"Invalid instrument setup: {e}")
        MQTTPublisher.get_instance().publish(
            "error/ui", json.dumps({"code": "instrument_setup", "message": str(e)})
        )
        return None, *[no_update] * len(sc.KINDS)
    # The PID gains of each setpoint controller, checked by the controller in their heartbeats
    try:
        spcs_config = spc.to_spc_config(spcs)
    except ValueError as e:
        print(f"Invalid setpoint controller setup: {e}")
        MQTTPublisher.get_instance().publish(
            "error/ui", json.dumps({"code": "spc_setup", "message": str(e)})
        )
        return None, *[no_update] * len(sc.KINDS)

    # Save any unsaved changes, so the run can link to the versions used
    files = {}
    metas = {}
    try:
        for kind, data, meta in (
            ("experiment", table_data, exp_meta),
            ("instruments", instruments, inst_meta),
            ("config", exp_config, config_meta),
            ("spcs", spcs, spcs_meta),
        ):
            files[kind], metas[kind] = sc.save_if_changed(kind, data, meta)
    except OSError as e:
        print(f"Error saving experiment files: {e}")

    # Prepare data for transmission
    temp_id = str(uuid.uuid4())[:8]

    for config in exp_config:
        if config["name"] == "resolution":
            resolution = config["value"]

    if resolution is None:
        print("No resolution set, defaulting to 1 second.")
        resolution = 1

    experiment_definition = [
        {key: value for key, value in row.items() if key != "id"} for row in table_data
    ]
    experiment_config = {
        "temp_id": temp_id,
        "config": {
            "resolution": resolution,
            "instruments": instruments_config,
            "spcs": spcs_config,
        },
        "experiment_definition": experiment_definition,
    }
    json_data = json.dumps(experiment_config).encode("utf-8")

    print(f"Data: {json_data}")
    # Publish data
    client = MQTTPublisher.get_instance()
    client.publish("ui/start", json_data)

    if len(files) == len(sc.KINDS):
        try:
            sc.save_run(temp_id, files)
        except OSError as e:
            print(f"Error saving run file: {e}")
    return (
        None,
        metas.get("experiment", no_update),
        metas.get("instruments", no_update),
        metas.get("config", no_update),
        metas.get("spcs", no_update),
    )


@callback(
    Output("experiment-button", "children"),
    Output("experiment-button", "color"),
    Output("experiment-button", "value"),
    Output("experiment-button", "disabled"),
    Input("heartbeat-store", "data"),
    State("experiment-button-click", "data"),
)
def update_experiment_button(data, click):
    """
    Sets the button from the controller heartbeat: start when idle, stop when there is
    an experiment_id, and disabled while the controller is validating or stopping.
    After a click, the button stays busy until the controller state changes,
    or CLICK_TIMEOUT passes (e.g. the controller rejected the request).
    """
    current = hb.controller_state(data)
    if (
        click
        and (time.time() - click["time"] < CLICK_TIMEOUT)
        and ((current is None) or (list(current) == click["state"]))
    ):
        raise PreventUpdate

    if current is None:
        no_heartbeat = content("No controller heartbeat", "exclamation-circle")
        return no_heartbeat, "secondary", None, True
    state, experiment_id = current
    if state == "idle":
        return content("Start experiment", "play-circle"), "success", None, False
    if state == "validating":
        return busy("Validating experiment"), "success", None, True
    if state == "stopping":
        return busy("Stopping experiment"), "danger", None, True
    if experiment_id:
        return (
            content(f"Stop experiment {experiment_id}", "stop-circle"),
            "danger",
            experiment_id,
            False,
        )
    return content(f"Controller {state}", "hourglass-split"), "secondary", None, True


# Size of the icons in the experiment and manual control buttons
ICON_SIZE = "3.5rem"
SMALL_ICON_SIZE = "2rem"


def content(text, icon, size=ICON_SIZE):
    """Button content: a Bootstrap icon, with the text below it."""
    return [
        html.I(className=f"bi bi-{icon} d-block my-2", style={"fontSize": size}),
        html.Div(text),
    ]


def busy(text):
    spinner = dbc.Spinner(
        spinner_style={"width": ICON_SIZE, "height": ICON_SIZE},
        spinner_class_name="my-2",
    )
    return [spinner, html.Div(text)]


def get_manual_panel(params=[]):
    """
    Creates the control window for the experiment designer.
    """
    if not params:
        raise ValueError(
            "Parameter list cannot be empty. Please provide at least one parameter."
        )

    control_rows = [
        dbc.Row(html.Hr(className="border-warning border-2 opacity-100 mt-2")),
        dbc.Row(html.H2("Manual Control Window", className="mt-2")),
        dbc.Row(
            html.P(
                "Setpoints are sent straight to the instruments and setpoint controllers, "
                "which only set them while the experiment is paused. "
                "They are kept until the next setpoint of the experiment, once resumed.",
                className="text-muted",
            )
        ),
    ]

    for param in params:
        name = param["name"]
        control_rows.append(
            html.H4(f"Control: {' '.join(w.capitalize() for w in name.split('_'))}")
        )
        control_rows.append(get_control_component(param))

    # Define the layout of the control window
    control_window = dbc.Container(control_rows, fluid=True, className="pb-3")

    return control_window


def get_control_component(param):
    """
    Returns the manual control row of a parameter: a gauge with its measurement and setpoint,
    their readings, and a slider (with its number input) to send a new setpoint.
    For the sensor of a setpoint controller, the gauge and readings are always shown, followed by either
    the sensor's slider (while it is regulating), or the same controls for its actuator (otherwise),
    see update_control_modes.
    """
    spc_id = param.get("spc")
    extra = [] if spc_id is None else [spc_button(spc_id)]
    readout = readout_cols(param, widths=(3, 2), extra=extra)
    controls = control_cols(param, slider_width={"size": 4, "offset": 1})
    if spc_id is None:
        return dbc.Container(
            dbc.Row(readout + controls, align="center"), className=ROW_SPACING
        )

    actuator = param["actuator"]
    # The modes' wrappers are laid out as their contents (SHOWN), so the sensor's slider and
    # send button stay on the row's grid, aligned with the other rows'
    sensor_mode = html.Div(controls, id=mode_id(spc_id, "sensor"), style=SHOWN)
    actuator_block = dbc.Col(
        [
            html.Small(
                f"Setpoint controller inactive. Set {actuator['name']} directly.",
                className="text-muted",
            ),
            # On two lines, so the slider keeps its number input
            dbc.Row(
                readout_cols(actuator, widths=(4, 8), gauge_size=SMALL_GAUGE_SIZE),
                align="center",
            ),
            dbc.Row(
                control_cols(actuator, slider_width=9, send_width=3),
                align="center",
            ),
        ],
        width=7,
    )
    actuator_mode = html.Div(
        actuator_block,
        id=mode_id(spc_id, "actuator"),
        # Until the heartbeats tell otherwise, as if the setpoint controller is regulating
        style=HIDDEN,
    )
    return dbc.Container(
        dbc.Row(readout + [sensor_mode, actuator_mode], align="center"),
        className=ROW_SPACING,
    )


def component_id(kind, name):
    return {"type": f"control-{kind}", "index": name}


def mode_id(spc_id, role):
    return {"type": "control-mode", "index": spc_id, "role": role}


def readout_cols(param, widths, gauge_size=None, extra=()):
    """The gauge (measurement and setpoint) and readings of a parameter, followed by any extra components."""
    name, min_val, max_val = param["name"], param.get("min", 0), param.get("max", 100)
    return [
        dbc.Col(
            daq.Gauge(
                id=component_id("gauge", name),
                min=min_val,
                max=max_val,
                value=min_val,
                color=gauge_color(min_val, max_val, None),
                size=gauge_size or GAUGE_SIZE,
            ),
            width=widths[0],
        ),
        dbc.Col(
            [
                html.Div(
                    "Measurement: N/A",
                    id=component_id("measurement", name),
                    className="fs-5",
                    style={"color": MEASUREMENT_COLOR},
                ),
                html.Div(
                    "Setpoint: N/A",
                    id=component_id("setpoint", name),
                    className="fs-5",
                    style={"color": SETPOINT_COLOR},
                ),
                *extra,
            ],
            width=widths[1],
        ),
    ]


def control_cols(param, slider_width, send_width=2):
    """The slider (with its number input) and send button of a parameter."""
    name, min_val, max_val = param["name"], param.get("min", 0), param.get("max", 100)
    return [
        # The slider has its own number input (allow_direct_input)
        dbc.Col(
            dcc.Slider(
                id=component_id("slider", name),
                min=min_val,
                max=max_val,
                step=param.get("step", 1),
                value=(min_val + max_val) // 2,
                marks=None,
                tooltip={"placement": "bottom", "always_visible": False},
            ),
            width=slider_width,
            style=GUTTER,
        ),
        dbc.Col(
            [
                # Wide enough for e.g. "Sent 12345" on one line
                dbc.Button(
                    SEND_LABEL,
                    id=component_id("set", name),
                    color=SEND_COLOR,
                    className="w-100 text-nowrap",
                ),
                # Restores the button a while after sending (see send_manual_setpoint)
                dcc.Interval(
                    id=component_id("sent-timer", name),
                    interval=SENT_DISPLAY_MS,
                    max_intervals=1,
                    disabled=True,
                ),
            ],
            width=send_width,
            style=GUTTER,
        ),
    ]


def spc_button(spc_id):
    """Pauses or activates the setpoint controller by hand (see update_spc_buttons)."""
    return dbc.Button(
        SPC_NO_HEARTBEAT[0],
        id={"type": "control-spc", "index": spc_id},
        color=SPC_NO_HEARTBEAT[1],
        size="sm",
        className="mt-2 text-nowrap",
        disabled=True,
    )


# (label, color) of the setpoint controller's button
SPC_PAUSE = ("Pause SPC", "warning")
SPC_ACTIVATE = ("Activate SPC", "info")
SPC_NO_HEARTBEAT = ("No SPC heartbeat", "secondary")


def spc_command_topic(spc_id, command):
    """Where to pause or resume a setpoint controller by hand: command is "pause" or "resume"."""
    return f"ui/manual_control/setpoint_controllers/{spc_id}/{command}"


@callback(
    Output({"type": "control-spc", "index": ALL}, "children"),
    Output({"type": "control-spc", "index": ALL}, "color"),
    Output({"type": "control-spc", "index": ALL}, "disabled"),
    Input("heartbeat-store", "data"),
    State({"type": "control-spc", "index": ALL}, "id"),
)
def update_spc_buttons(data, button_ids):
    """
    Each setpoint controller's button pauses it while it is regulating, and activates it while paused,
    from its heartbeat. Disabled without one, as there is nothing to act on.
    """
    labels, colors, disabled = [], [], []
    for button in button_ids:
        status = hb.spc_status(data, button["index"])
        if status is None:
            label, color = SPC_NO_HEARTBEAT
        else:
            label, color = SPC_ACTIVATE if status == "paused" else SPC_PAUSE
        labels.append(label)
        colors.append(color)
        disabled.append(status is None)
    return labels, colors, disabled


@callback(
    Output({"type": "control-spc", "index": MATCH}, "disabled", allow_duplicate=True),
    Input({"type": "control-spc", "index": MATCH}, "n_clicks"),
    State({"type": "control-spc", "index": MATCH}, "id"),
    State("heartbeat-store", "data"),
    prevent_initial_call=True,
)
def toggle_spc(n_clicks, button_id, data):
    """
    Pauses the setpoint controller if it is regulating, or activates it if paused,
    straight on the setpoint controller, which only acts on it while the experiment is paused.
    It is sent with the setpoint controller's experiment id, which it checks as for the experiment's pause and resume.
    The button is disabled until the next heartbeat update, to prevent double clicks.
    """
    spc_id = button_id["index"]
    state = hb.spc_state(data, spc_id) or {}
    experiment_id = state.get("experiment_id")
    if not n_clicks or experiment_id is None or not hb.experiment_paused(data):
        raise PreventUpdate
    command = "resume" if state.get("status") == "paused" else "pause"
    MQTTPublisher.get_instance().publish(
        spc_command_topic(spc_id, command),
        json.dumps({"experiment_id": experiment_id}),
    )
    return True


HIDDEN = {"display": "none"}
# Bootstrap's gutter, which columns only get as direct children of a row (not under a SHOWN wrapper)
GUTTER = {
    "paddingLeft": "calc(var(--bs-gutter-x) * .5)",
    "paddingRight": "calc(var(--bs-gutter-x) * .5)",
}
SHOWN = {"display": "contents"}
# Space below each parameter's row
ROW_SPACING = "mb-4"


@callback(
    Output({"type": "control-mode", "index": ALL, "role": ALL}, "style"),
    Input("heartbeat-store", "data"),
    State({"type": "control-mode", "index": ALL, "role": ALL}, "id"),
)
def update_control_modes(data, mode_ids):
    """
    For each setpoint controller, shows its sensor's controls while it is regulating,
    and its actuator's otherwise (paused, or no heartbeat), as then nothing drives the actuator but manual control.
    """
    styles = []
    for mode in mode_ids:
        regulating = hb.spc_regulating(data, mode["index"])
        shown = regulating if mode["role"] == "sensor" else not regulating
        styles.append(SHOWN if shown else HIDDEN)
    return styles


GAUGE_SIZE = 150
SMALL_GAUGE_SIZE = 110
SEND_LABEL = "Send"
SEND_COLOR = "info"  # Blue in the Lux theme (its primary is near-black)
# How long the send button shows what was sent, disabled, before it can be used again
SENT_DISPLAY_MS = 3000
MEASUREMENT_COLOR = "black"
SETPOINT_COLOR = "#0d6efd"  # Bootstrap's primary blue
TRACK_COLOR = "#dee2e6"
# The track after the setpoint, as the gauge's colour ranges are keyed by colour
TRACK_COLOR_AFTER = "#dee2e7"
# Width of the setpoint's mark on the gauge's track, as a fraction of its range
SETPOINT_MARK_WIDTH = 0.02


def gauge_color(min_val, max_val, setpoint):
    """
    The colour of the gauge's track, with the setpoint marked on it (if known),
    as the gauge has a single needle, for the measurement.
    The gauge needs its colour ranges to cover its whole track, one range per colour.
    """
    if setpoint is None:
        return TRACK_COLOR
    width = (max_val - min_val) * SETPOINT_MARK_WIDTH
    # Kept within the range, so it stays visible at its ends
    low = min(max(setpoint - width / 2, min_val), max_val - width)
    high = low + width
    ranges = {SETPOINT_COLOR: [low, high]}
    if low > min_val:
        ranges[TRACK_COLOR] = [min_val, low]
    if high < max_val:
        ranges[TRACK_COLOR_AFTER] = [high, max_val]
    return {"gradient": False, "ranges": ranges}


def reading(value):
    # Rounded, so e.g. a simulated 4.5e-22 reads 0
    return "N/A" if value is None else f"{round(value, 3):g}"


def manual_values(data, param_name):
    """
    Returns the (measurement, setpoint) of param_name (instrument/variable) from the
    heartbeats in the heartbeat-store, or None for each one not available.
    The setpoint comes from the setpoint controller driving the variable, if any,
    as the instrument only reports setpoints of its actuators.
    """
    heartbeats = (data or {}).get("heartbeats", {})
    stale = (data or {}).get("stale", [])
    fresh = {t: hb["payload"] for t, hb in heartbeats.items() if t not in stale}

    instrument, variable = param_name.split("/", 1)
    payload = fresh.get(hb.instrument_topic(instrument), {})
    measurement = payload.get("state", {}).get("measurements", {}).get(variable)
    setpoint = payload.get("setpoints", {}).get(variable)
    for topic, spc_payload in fresh.items():
        if (
            topic.startswith("setpoint_controllers/")
            and spc_payload["config"]["sensor"] == param_name
        ):
            setpoint = spc_payload["setpoints"]["sensor_setpoint"]
    return measurement, setpoint


@callback(
    Output({"type": "control-gauge", "index": MATCH}, "value"),
    Output({"type": "control-gauge", "index": MATCH}, "color"),
    Output({"type": "control-measurement", "index": MATCH}, "children"),
    Output({"type": "control-setpoint", "index": MATCH}, "children"),
    Input("heartbeat-store", "data"),
    State({"type": "control-slider", "index": MATCH}, "id"),
    State({"type": "control-slider", "index": MATCH}, "min"),
    State({"type": "control-slider", "index": MATCH}, "max"),
)
def update_control_component(data, slider_id, min_val, max_val):
    """
    Shows the latest measurement (needle) and setpoint (mark on the track) of the parameter on its gauge,
    and both as text.
    The slider is left alone, as it holds the value to send.
    """
    measurement, setpoint = manual_values(data, slider_id["index"])
    return (
        no_update if measurement is None else measurement,
        gauge_color(min_val, max_val, setpoint),
        f"Measurement: {reading(measurement)}",
        f"Setpoint: {reading(setpoint)}",
    )


def manual_setpoint_topic(param_name):
    return f"ui/manual_control/instruments/{param_name}/setpoint"


@callback(
    Output({"type": "control-set", "index": MATCH}, "children"),
    Output({"type": "control-set", "index": MATCH}, "color"),
    Output({"type": "control-set", "index": MATCH}, "disabled"),
    Output({"type": "control-sent-timer", "index": MATCH}, "disabled"),
    Output({"type": "control-sent-timer", "index": MATCH}, "n_intervals"),
    Input({"type": "control-set", "index": MATCH}, "n_clicks"),
    State({"type": "control-slider", "index": MATCH}, "value"),
    State({"type": "control-slider", "index": MATCH}, "id"),
    State("heartbeat-store", "data"),
    prevent_initial_call=True,
)
def send_manual_setpoint(n_clicks, value, slider_id, data):
    """
    Sends the slider's value straight to the instrument (or setpoint controller) of the parameter,
    which only sets it while the experiment is paused.
    The button then shows what was sent, disabled, until its timer restores it (restore_send_button).
    """
    if not n_clicks or value is None or not hb.experiment_paused(data):
        raise PreventUpdate
    MQTTPublisher.get_instance().publish(
        manual_setpoint_topic(slider_id["index"]), json.dumps({"value": value})
    )
    return f"Sent {value}", "success", True, False, 0


@callback(
    Output({"type": "control-set", "index": MATCH}, "children", allow_duplicate=True),
    Output({"type": "control-set", "index": MATCH}, "color", allow_duplicate=True),
    Output({"type": "control-set", "index": MATCH}, "disabled", allow_duplicate=True),
    Output(
        {"type": "control-sent-timer", "index": MATCH}, "disabled", allow_duplicate=True
    ),
    Input({"type": "control-sent-timer", "index": MATCH}, "n_intervals"),
    prevent_initial_call=True,
)
def restore_send_button(n_intervals):
    """Restores the send button once the time showing what was sent is up."""
    if not n_intervals:
        raise PreventUpdate
    return SEND_LABEL, SEND_COLOR, False, True
