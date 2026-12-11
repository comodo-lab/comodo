---
title: '**`comodo`**: A Python framework for experiment control and automation'
tags:
  - experiments
  - automation
  - telemetry
  - Python
  - firmware
authors:
  - name: Francisco Herrerías-Azcué
    orcid: 0000-0002-5906-221X
    equal-contrib: true
    corresponding: true
    affiliation: '1'
  - name: Oliver J. Woolland
    orcid: 0000-0002-4565-9760
    equal-contrib: true
    affiliation: '1'
affiliations:
 - name: The University of Manchester, United Kingdom
   index: 1
   ror: 027m9bs27
date: 23 November 2026
bibliography: paper.bib

---

# Summary

**`comodo`** is a software stack that allows you to control, monitor, design and oversee laboratory experiments.
Through a friendly web interface, users create a timeline for their experiment and trigger its execution.
The stack handles the delivery of the experiment; controlling, monitoring and reporting throughout. 

**`comodo`** employs a distributed architecture:
Users interact with the experiment via a web interface;
A central controller module performs orchestration and executes the experiment;
Firmware modules running at the edge control individual instruments.
The system also maintains a full record of all activity and data.
This creates a detailed audit trail of experiments and allows detailed reconstruction.

The stack is deployed with Docker Compose, which provides a versionable and repeatable setup process.
Further automation using a central executable (`comodo.sh`) reduces the whole deployment to only a few steps.

# Statement of need

Laboratory experiments remain the bedrock of scientific endeavour and discovery.
Despite this, data is not always collected, let alone preserved, or analysed.
Many experiments are run manually, often through manufacturer provided interfaces, or automated with scripts which cannot be reused.
This is time consuming, duplicates work, is rarely thoroughly tested, and removes scientists from their primary purpose.

**`comodo`** proposes a generalised framework for automating the running of laboratory experiments, using modern technologies and architectures.
It is designed to be easy to set up, easy to apply and easy to use.
It removes the need for a user to write experiment command logic and handles instrument control and monitoring without user input.
This reduces the complexity and time needed to digitally enable any laboratory, giving time back to researchers to focus on the experiments themselves and interpreting their results.

# State of the field

The automation of scientific experiments has been explored for several decades.

Hardware abstraction layers provide manufacturer-independent interfaces to interacting with equipment [@pyvisa; @qcodes; @pymeasure; @pylabrobot; @instrumental].
At a higher level, efforts have focused on separating procedures from their execution [@autoprotocol; @sila2; @antha; @xdl] to facilitate reproducibility and portability,
or orchestrating sequences of operations and automate data acquisition and processing [@helao; @chemos; @clarity; @mahos].

These approaches address important individual aspects, but do not necessarily provide a complete infrastructure for controlling and automating scientific experiments.
Such infrastructure must bring together hardware integration, experiment configuration, execution and coordination, data acquisition, user interaction and operational monitoring.

A number of frameworks providing this more comprehensive functionality predate **`comodo`**.
For example, EPICS [@epics] provides very flexible and comprehensive infrastructure,
but with high configuration overhead for smaller labs.
Bluesky [@bluesky] and Qudi-Core [@qudi] offer programmatic control and modular approaches,
but typically require significant Python development effort.
PLACE [@place] offers a browser interface for configuring and executing experiments,
but has had little recent development activity and limited documentation, making it less accessible.


Each of the above makes trade-offs between flexibility, programming effort, deployment complexity and ease of use.
We believe there is room for an alternative approach that places a different emphasis on them.

With **`comodo`**, we take an opinionated stance in regards to experiment control.
Rather than providing a general-purpose programming environment for defining experimental procedures, we reduce experiment descriptions to timelines of setpoints.
Together with similarly deliberate infrastructure choices, explained in the Software design section, it aims to provide an accessible and lightweight infrastructure, that does not require users to develop extensive experiment control software.


# Software design

The word **`comodo`** literally translates from spanish to "comfortable".
Trying to be true to the word, the stack is designed to be simple, modular, extensible, transparent, robust and easy to deploy.

An experiment automated with **`comodo`** consists of: a central configuration file, firmware for each instrument, a controller,
a web user interface and dashboard, an MQTT broker and a database.
Despite all the different components, experiment owners should only need to interact with the configuration file, and people running the experiment should only need to interact with the user interface.

The different components are glued together using four Docker compose files, which can be run independently ([documentation](https://github.com/comodo-lab/comodo#what-is-comodo)).

## Configuration, flexibility and extensibility

A central `yaml` configuration file, set up by the owner, defines the instruments that are part of the experiment.
Each *instrument* runs a generic, well-tested firmware module, to which the specific instrument functionality is added as a plug-in.

Adding a new instrument is then reduced to writing methods to read measurements and apply setpoints
([documentation](https://github.com/comodo-lab/comodo/blob/main/firmware/README.md#instrument-modules)).

## Decentralisation and modularity

**`comodo`** is designed as a decentralised stack of smaller software components.
Each component performs a specific task in its own Docker container.
This makes the code modular and portable, and lets the system conform to any network or deployment topology.
It also makes each component robust to failures of the others, and allows off-the-shelf components to be used and swapped easily.

Each software module in **`comodo`** is conceived as a state machine, keeping it's own internal account of it's state and what actions it can and cannot undertake.
Each module's state is streamed out and other components may react to it.

## Transparency and openness

Communication between the elements that make up the **`comodo`** stack is via MQTT, an established messaging protocol widely used in Internet of Things applications.
Small text messages, containing commands, status reports, telemetry or errors, are relayed by a central broker ([documentation](https://github.com/comodo-lab/comodo#mqtt-topics)).
This enables centralised monitoring and logging, so all messages can be checked for correctness and stored for later recall, which facilitates debugging and analysis.
It also decouples the components, so they operate independently, and can be replaced or extended.

Additionally, other actors from the research group can tap into the communications, and start analysing the data, without interfering in the experiment execution.
This makes the setup inherently available to more complete Digital Twinning implementations [@digital_twin].

## Simplicity: Experiment definition and control

We achieve part of **`comodo`**'s simplicity by choosing to *only* cover experiments in which controlled parameters can be described as a collection of setpoints over time.
Although we say *only*, this is almost as wide a definition of an experiment as one could imagine.
If an experiment can be described as a list of time steps, with the desired value of each input variable given at each step, then it is covered.

In the user interface, this is visualised as a table, with specified instruments as the columns and time steps as the rows.
For day to day users, running an experiment is simplified to editing this table, and starting the automated control.

### Indirect control

Often, the variable that needs to be controlled is not directly acted on.
For example, pressure in a tank, controlled by opening or closing a valve.
**`comodo`** handles this with *setpoint controllers*, which implement Proportional-Integral-Derivative (PID) control loops ([documentation](https://github.com/comodo-lab/comodo/blob/main/setpoint_controller/README.md)).

For the end user, "pressure" appears as a *controllable* variable in the experiment table, and the stack adjusts the valve to achieve it.

### Walkthrough

This section provides a walkthrough of the **`comodo`** user interface, which is what its day to day use looks like.

![Configure the experiment timeline.](images/00_timeline.png){height="240pt"}

![Optionally adjust instrument settings (a), setpoint controllers (b) or global settings (c).](images/fig2.png)

![The experiment can be started and run automatically (a,b), or paused (c) and manually controlled (d). Setpoint controllers can also be used during the pause, or be paused themselves (e), to directly control actuators.](images/fig3.png)

![The data monitor (a) and event log (b) provide real-time information about the experiment.](images/fig4.png)

To try it yourself, the [repository readme](https://github.com/comodo-lab/comodo#where-to-start) contains instructions on how to run an example setup with simulated instruments.

# Research Impact

The need for **`comodo`** arose from the need to control and automate a yet-to-exist experimental setup (DANTE, NE/V018272/1).
Without existing instruments to interact with, the idea was conceived from the start as a very flexible and expansible setup.
Because of this, its applicability to other experimental setups was very clear.
The stack was developed and grew in features and complexity to accommodate various experimental needs.

Its first successful deployment was actually for a second experimental setup (UKRI/MR/C0037).
The deployment not only proved that the stack could successfully control and automate the experimental process,
it also demonstrated its effectiveness in connecting to a wider digital twin setup [@librti_digital_twin].

Deployment on the DANTE project (NE/V018272/1) is currently under way, and development towards a miniaturised nuclear fusion experiment is underway (T-PJP102-24).

A portfolio of known deployments is maintained in the repository ([deployments](https://github.com/comodo-lab/comodo/blob/main/DEPLOYMENTS/DEPLOYMENTS.md)).

# AI usage disclosure
Generative AI assistance was used in different ways by the different developers.
Individual model names and versions were not recorded.
It was used to autocomplete code, draft tests and documentation, and look for and implement stack wide changes.
It was also used during the drafting of this manuscript to provide feedback and suggestions.
Human authors reviewed, edited, and validated all AI-assisted outputs and made all design decisions.

# Acknowledgements

The authors gratefully acknowledge support for this work from multiple sources, including
the UKRI Natural Environment Research Council, through grant NE/V018272/1,
UK Research and Innovation (UKRI) under grant number UKRI3713,
the UK Atomic Energy Authority, both through the Fusion Industry Programme (UKRI/MR/C0037) and the Fusion Opportunities in Skills, Training, Education, and Research (FOSTER) programme (T-PJP102-24),
and the Research Software Engineering department of the University of Manchester.
We would also like to thank William Smith, who worked hard to deploy this software in the GDPS laboratory.

The Fusion Industry programme is stimulating the growth of the UK fusion ecosystem and preparing it for the future global fusion power plant market. More information about the Fusion Industry Programme can be found online at https://ccfe.ukaea.uk/programmes/fusion-industry-programme/.

# References
