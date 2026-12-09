# Controller
The controller is the backbone of Comodo, and communicates with all other components through MQTT messages.
It is responsible for receiving, validating, orchestrating, monitoring and terminating experiments.

- [Controller](#controller)
  - [Standard flow](#standard-flow)
  - [Graphical representation](#graphical-representation)
  - [MQTT driven state machine](#mqtt-driven-state-machine)
    - [Stopping and errors](#stopping-and-errors)
  - [Helper clients](#helper-clients)
  - [Experiment message](#experiment-message)
  - [Experiment data](#experiment-data)
  - [Configuration](#configuration)
  - [Running tests](#running-tests)

## Standard flow
A normal flow of an experiment is as follows:
- The experiment is received from the UI through a `ui/start` MQTT message.
- The controller validates the experiment against the [message schema](../schemas/mqtt_schema.yaml) and against `comodo.yaml`,
  and assigns it an experiment id.
- The controller sends the live configuration to the instruments and setpoint controllers,
  and waits until their heartbeats confirm they are configured and running.
- The experiment is then run: the controller sends setpoints to the instruments at regular intervals (the experiment's resolution).
- The controller monitors the experiment through the heartbeats of the instruments and setpoint controllers.
- The experiment can be paused and resumed from the UI.
- When the experiment is finished, the controller saves the experiment data and reverts to an idle state.

## Graphical representation
The following diagram summarises the controller's flow:

```mermaid
%%{
    init: {
        'theme':'forest'
    }
}%%
flowchart TB

    %% States
      I([Idle])
      V(Validating)
      S(Starting)
      A(Awaiting instruments)
      Rd(Ready)
      Rg(Running)
      P(Paused)
      Stp[Stopping]

    %% Helper clients
      UI((UI))
      T((Timer))
      H((Heartbeat))
      classDef helper_client fill:#3ddd,stroke:#a6ad,stroke-width:4px,color:#000
      class UI,T,H helper_client

    %% External clients
      IN{Instruments and <br> setpoint controllers}
      classDef external_client fill:#3335,stroke:#313,stroke-width:1px,color:#fff
      class IN external_client

    %% Main flow
      UI  ==>  |controller/command/validate| I
      I   ==>  V
      V   ==>  |controller/command/start| S
      V   -.-> |instruments/+/configure <br> setpoint_controllers/+/configure| IN
      S   ==>  |controller/timer/command/start| A
      IN  ==> |instruments/+/heartbeat <br> setpoint_controllers/+/heartbeat| H
      H   ==>  |controller/event/ready| Rd
      A   ==>  H
      Rd  ==>  |controller/command/run| Rg
      Rg  -.-> |instruments/+/variable/setpoint| IN
      Rg  ==>  |controller/timer/command/start| T
      T   ==>  |controller/command/run| Rg
      Rg  ==>  |controller/event/end| Stp
      Stp ==>  I

    %% Pause
      UI  -.-> |controller/command/pause| Rg
      H   -.-> |failure, with pause: controller/command/pause| Rg
      Rg  -.-> P
      UI  -.-> |controller/command/resume| P
      P   -.-> Rg

    %% Stop and errors
      UI  -.-> |controller/command/stop| Stp
      P   -.-> |controller/command/stop| Stp
      V   -.-> |error/validator| I
      A   -.-> |timeout: error/controller| Stp
      H   -.-> |bad heartbeat: error/...| Stp
```

## MQTT driven state machine

The controller is implemented as a state machine, changing state by updating its callback, and reacting to MQTT messages.
The controller can be in one of the following states:

- **Idle**: The controller is waiting for an experiment.
  In this state, the controller expects a `controller/command/validate` message, containing the experiment's `temp_id`,
  and a `file` key with the path to the experiment file (saved by the [UI client](#helper-clients)).
- **Validating**: The controller validates the experiment (see [experiment message](#experiment-message)).
  If the validation fails, the controller publishes an error on `error/validator` and resets to the "idle" state.
  If the validation passes:
  - It computes the intermediate setpoints at the experiment's resolution.
  - It assigns a serial id to the experiment (`DYY-XXX`), and publishes it on `controller/validator/passed`, together with the `temp_id`.
  - It sends the live configuration to the instruments (`instruments/<name>/configure`) and setpoint controllers (`setpoint_controllers/<id>/configure`).
  - It publishes a `controller/command/start` message.
- **Starting**: The controller prepares to track the state of every instrument and setpoint controller in `comodo.yaml`.
  It then updates the state to "awaiting_instruments", and starts the instrument setup timer with a `controller/timer/command/start` message.
- **Awaiting instruments**: The controller waits for all instruments to report a "running" status, and for all setpoint controllers to report their configuration, through their heartbeats.
  When they are all ready, the heartbeat client publishes a `controller/event/ready` message.
  If they are not ready within `global.instrument_setup.wait` seconds (from `comodo.yaml`), the timer publishes an error and stops the experiment.
- **Ready**: The controller is ready to start the experiment.
  It updates the state to "running", and triggers the experiment with a `controller/command/run` message.
- **Running**: For each `controller/command/run` message, the controller starts a timer for the next setpoint's duration,
  and publishes the setpoint to each instrument (`instruments/<name>/<variable>/setpoint`).
  The timer is started first, so the timeline carries on even if publishing a setpoint fails. When the timer is done, it publishes the next `controller/command/run`.
  When there are no more setpoints, the controller publishes a `controller/event/end` message.
  A `controller/command/pause` message (with the experiment id, and its `source`) pauses the experiment.
- **Paused**: The experiment's timeline is held: the setpoint timer stops counting, so no new setpoints are sent,
  and the instruments, which also listen to `controller/command/pause`, hold in place.
  Instruments are not checked against their setpoints (see [stopping and errors](#stopping-and-errors)), as they may be off them
  on purpose (e.g. set by hand) or being fixed.
  A `controller/command/resume` message carries on from where it was paused, so the rest of the timeline is shifted by the pause,
  and the instruments' counts of bad states start afresh. A `controller/command/stop` message stops it, as when running.
  A pause after a failure (`"source": "controller"`, see [stopping and errors](#stopping-and-errors)) is stopped
  if it isn't resumed within `pause_timeout` seconds. A pause from the UI never times out.
- **Stopping**: The controller saves the [experiment data](#experiment-data), and then resets to the "idle" state.

Most of the state machine logic is implemented in [`on_controller_message.py`](src/on_controller_message.py).
Several callback functions are implemented for the controller, and switched as it transitions states.

### Stopping and errors
- The experiment can be stopped at any point, except when the controller is idle, with a `controller/command/stop` message containing the experiment id.
- If an instrument or setpoint controller reports a configuration that does not match the live configuration, the controller publishes an error and stops the experiment.
  This is not checked while the experiment is paused (e.g. while an instrument is being fixed), only once it is resumed.
- If an instrument stays in a bad state, or takes too long to reach its setpoint, the controller moves to the "error" state
  (see `global.experiment_monitoring` in `comodo.yaml`). While in the "error" state, it publishes a `controller/command/stop` message with every heartbeat.
  This is not checked while the experiment is paused.
- If an instrument reports `paused` while the experiment is running,
  the controller publishes an error (`code` `instrument_paused`) and stops/pauses the whole experiment.
- If a state callback raises an unexpected exception, the controller moves to the "error" state, and stops the experiment if it had started.
  The exception is published on `error/mqtt`, and the controller carries on (it isn't restarted).

With `global.experiment_monitoring.on_experiment_failure: pause` in `comodo.yaml`,
these failures pause a running experiment instead of stopping it, so someone can fix the problem and resume it.
The error is still published, and the controller publishes `controller/command/pause` with `"source": "controller"`.
If the experiment isn't resumed within `pause_timeout` seconds, the controller publishes an error and stops it.
- An experiment that hasn't started running yet (e.g. awaiting instruments) is still stopped.
- An experiment already paused (from the UI, or after an earlier failure) stays paused, and keeps its timeout (none if paused from the UI).

All errors are published on `error/<source>` topics, and shown in the UI's log.

## Helper clients

There are a few helper clients to the controller, each listening to its own topics:
- The **ui** client listens to `ui/start`, `ui/stop`, `ui/pause`, `ui/resume` and `ui/reset`
  (not `ui/#`, as the UI's manual control setpoints, on `ui/manual_control/#`, go straight to the instruments and setpoint controllers).
  - When it receives a `ui/start` message, and the controller is idle, it saves the experiment to a temporary file
    and sends a `controller/command/validate` message, to trigger the controller.
  - When it receives a `ui/stop` message with the current experiment id, it sends a `controller/command/stop` message.
  - When it receives a `ui/pause` (or `ui/resume`) message with the current experiment id, and the controller is running (or paused),
    it sends a `controller/command/pause` (or `controller/command/resume`) message, with `"source": "ui"`.
  - When it receives a `ui/reset` message, and the controller is idle, it sends a `controller/command/reset` message (with `"source": "ui"`).
- The **timer** client listens to `controller/timer/#`. It offloads waiting from the controller, so that it can still respond to messages.
  It is used to wait for the instruments to be ready, and for each setpoint's duration.
- The **heartbeat** client listens to `instruments/+/heartbeat` and `setpoint_controllers/+/heartbeat`.
  It updates the state of each instrument and setpoint controller, checks their configuration, and signals when they are all ready.
- The **watchdog** and **watchdog timer** clients check that the controller is alive, by listening to `controller/heartbeat` and `error/exception`.
  If no heartbeat is received within `global.watchdog.timeout` seconds, or if an exception is published, the controller exits,
  and Docker restarts it.

The controller itself publishes its state on `controller/heartbeat` every `global.heartbeat.interval` seconds.
Before its first heartbeat, when it starts, it publishes a `controller/command/reset` message (with `"source": "controller"`),
as it doesn't know the state of the instruments and setpoint controllers (e.g. after a restart mid-experiment).
They go back to their defaults, which also clears an instrument's safe stop (see the [firmware's safe stop](../firmware/README.md#safe-stop)).
The controller itself ignores the reset while idle. The UI can also ask for a reset (see the [ui client](#helper-clients)), e.g. to clear a safe stop.

While an experiment runs, the controller records it in `data/running_experiment.json`, until it ends or is stopped.
If the controller stops mid-experiment (e.g. it crashes, or is restarted), the record is still there when it starts again, so before the reset it:
- Publishes an error on `error/controller` (`code` `experiment_lost`).
- Dumps the experiment's database, as stopping it would have (see [experiment data](#experiment-data)).
- Removes the record.

The reset then ends the experiment in the instruments and setpoint controllers, which also publish an error each (`code` `experiment_reset`).

## Experiment message
An experiment is started with a `ui/start` message, normally sent by the UI. For example:
```json
{
  "temp_id": "123",
  "config": {
    "resolution": 2,
    "instruments": {
      "furnace": {"temperature": {"tolerance": 5}},
      "pressure": {"pressure": {"tolerance": 0.2}}
    },
    "spcs": {
      "pressure-pressure--mass_flow-mass_flow": {
        "pid": {"k_p": 10.0, "k_i": 1.0, "k_d": 0.1, "k_aw": 0.05, "k_df": 0.02, "max_rate": null}
      }
    }
  },
  "experiment_definition": [
    {"time": 0, "furnace/temperature": 25, "pressure/pressure": 1},
    {"time": 10, "furnace/temperature": 50, "pressure/pressure": 1.5, "pressure/pressure_profile": "step"}
  ]
}
```
- `temp_id`: A temporary id, used until the controller assigns the experiment id.
- `config`: The live configuration of the experiment.
  - `resolution`: Time in seconds between setpoints.
  - `instruments`: Live configuration sent to each instrument. It must include a `tolerance` for every variable that drives an actuator.
    The configuration of each of the instrument's variables in `comodo.yaml` must be an object. Any other keys are sent as they are.
    A variable's `calibration`, if given, must be `{"offset": number, "scaling": number}` (both optional), with a `scaling` other than 0
    (see [calibration](../firmware/README.md#calibration) in the firmware's README).
    The controller completes it with the defaults (`{"offset": 0, "scaling": 1}`) for every variable of every instrument in `comodo.yaml`,
    so every instrument is sent its full calibration.
  - `spcs`: The PID parameters for each setpoint controller in `comodo.yaml`. All of them must be included.
    The id of a setpoint controller is `<sensor instrument>-<sensor variable>--<actuator instrument>-<actuator variable>`.
- `experiment_definition`: The list of setpoints. Each row has:
  - `time`: Time in seconds from the start of the experiment.
  - `<instrument>/<variable>`: The setpoint for each variable that drives an actuator, within the variable's `min` and `max`.
  - `<instrument>/<variable>_profile`: [optional] How to get to this setpoint from the previous one: `linear` (default), `exponential`, `logarithmic` or `step`.

The time between rows must be at least the `resolution`.

## Experiment data
Experiments are saved in the `data/` folder (mounted from `controller/data/`):
- `DYY-XXX.json`: The experiment message, where `YY` is the year and `XXX` a serial number, while the experiment runs.
- `DYY-XXX/`: Once the experiment has stopped, and its data has been saved (in the background, while the controller is `stopping`):
  - `DYY-XXX.json`: The experiment message, moved here.
  - The InfluxDB data recorded during the experiment (from every bucket in `INFLUX_BUCKET`):
    - `history.csv`: Every value of every message, in time order, to explore what happened.
      Columns: `time`, `topic`, `field` (nested keys joined by `_`, e.g. `state_status`) and `value`.
    - `data.csv`: The measurements and setpoints of every variable, as recorded, to plot them.
      Setpoints set by hand from the UI (`ui/manual_control/...`) are in the same columns as the experiment's.
      Columns: `time`, `elapsed_s` (seconds since the start), and for each variable `<instrument>/<variable>` (its measurements)
      and `<instrument>/<variable>_setpoint` (its setpoints, if it has any).
      Values recorded at the same time share a row, and the other columns are left empty.
      Nothing is resampled or filled in, so e.g. to plot a variable, drop its empty rows (`df[column].dropna()` in pandas),
      or forward-fill the setpoints to get the setpoint in force at each measurement.

If saving the data fails, the controller logs a warning and tries again after a `DUMP_RETRY_WAIT` seconds.
Up to `DUMP_ATTEMPTS` retries are made.
If all attempts fail, an error is published and a file called `dump.fail` is written to `DYY-XXX/`,
with the experiment's start and end times (`t0` and `tf`, in UTC), as a reference for future export attempts from InfluxDB.
Any files written by the last attempt before it failed are kept.

Regardless of the data export outcome, the experiment message is moved to `DYY-XXX/`, and the controller goes back to `idle`.

## Configuration
The controller reads `comodo.yaml` from `/app/comodo.yaml`, and the following environment variables:
- `MQTT_HOST`, `MQTT_USER` and `MQTT_PASS` (or `MQTT_PASS_FILE`): The MQTT broker and its credentials.
- `MQTT_KEEPALIVE`: [optional] Seconds between the keepalive pings of the controller's MQTT clients. The broker drops a client after about 1.5 times as long without hearing from it. Defaults to 10.
- `INFLUX_HOST`, `INFLUX_ORG`, `INFLUX_BUCKET` and `INFLUX_TOKEN` (or `INFLUX_TOKEN_FILE`): The InfluxDB instance, used to save the experiment data.

These are set by the core stack's [`compose/core.yaml`](../compose/core.yaml) from the `compose/.env` file.
`INFLUX_HOST` is set from `DATA_HOST`, or to `influxdb` (the data stack's service name) if it is empty.

## Running tests

The controller comes with a full suite of unit and integration tests. It can be
useful to run these for development purposes or for finding the cause of failures.

We recommend running the tests using the scaffolding provided by Docker Compose. From the `controller/` directory:

```shell
docker compose up --build
```

To check the coverage report after the tests have run:

```shell
xdg-open $(docker volume inspect controller-tests_memory -f '{{ .Mountpoint }}')/htmlcov/class_index.html
```
