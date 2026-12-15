# Deployments

This page lists the experimental setups that use **`comodo`**, or are being set up to use it.
Each entry describes the experiment and how far along the deployment is.
It also explains what **`comodo`** does there:
which instruments it controls or monitors, which firmware modules it uses, and any results it has contributed to.

Are you using **`comodo`** in your own experiment? [Share your deployment with us!](../CONTRIBUTING.md#sharing-your-deployment).

- [Deployments](#deployments)
  - [GDPS](#gdps)
  - [DANTE](#dante)
  - [Minimak](#minimak)

<!-- Template
Please use this template to add a new deployment to the list.

## Project Title
### Overview
Name, date, summary
**Roadmap:** Planned -> Evaluated -> In development -> Deploying -> Commissioned
### Experimental setup
Explain which instruments are used, how they are connected, and what is being measured.
### Role of **`comodo`**
What is **comodo**'s role in the deployment? Is it used for data acquisition, control, or both? How does it interact with other components of the setup?
### Firmware used
Which firmware modules were used and or developed for this experiment?
### Results
Link any publications, reports, or other outputs that resulted from this deployment.
### Media
Share any images that showcase your experiment and use of **`comodo`**.
Please ensure you have the right to share any media you include.
### Funding
Acknowledge any funding sources that supported the deployment, including grant numbers and funding agencies.
-->

## GDPS

### Overview

As part of the [LIBRTI](https://www.ukaea.org/work/librti/) project, a deployment of **comodo** was undertaken on the Gas-Driven Permeation System (GDPS) experiment at the University of Manchester. The experiment aims to determine the permeability of various fusion related materials by relevant gasses.

**Roadmap:** **Planned -> Evaluated -> In development -> Deploying** -> Commissioned

### Experimental setup

The GDPS is formed of a pressurised tube which passes through a furnace, into which gas mixtures can be introduced. Discs of sample material are clamped part way through the tube.

Upstream, flow meters and valves are used to control the gas mixture and to achieve the desired pressure for the experiment. Downstream, a mass spectrometer monitors the quantity of target gas which has permeated through the sample discs.

### Role of **`comodo`**

Prior to the introduction of **comodo**, the GDPS was being controlled using a mixture of manufacturer produced interfaces, manufacturer produced labview components, custom labview components. Control was largely manual, with experimentalists continuously adjusting e.g. flow rates through a UI and furnace temperatures using the instrument's front panel.

**comodo** was used to replace the mixture of interfaces with a single application and the opportunity was taken to automate previously manually controlled elements of the experiment.

### Firmware used

- Furnace - [Carbolite Gero ](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/carbolite_gero_thermocouple.py)
- Flow controller - [EL-FLOW Select](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/el_flow_select_massflow.py)
- Pressure meter - [Pfeiffer MPT 200](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/pfeiffer_mpt_200_pressure.py)
- Mass Spectrometer - [Pfeiffer PrismaPro ](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/pfeiffer_prismapro.py)

### Results

Results enabled by **comodo** were presented at the [eighteenth international conference on civil, structural and environmental engineering computing](https://www.ctresources.info/ccc/pub.html?f=v10cc25), with an [accompanying paper](https://www.ctresources.info/ccc/download/ccc.10542.pdf) highlighting the role of **comodo**, including its use in a Digital Twin Stack.

### Media

<img width="995" height="318" alt="foo_306" src="https://github.com/user-attachments/assets/b2839042-e458-4c73-8d6d-47c950ec4b71" />

GDPS system (left), sample chamber and sample holder Illustration (right)

<img width="1023" height="616" alt="foo_307" src="https://github.com/user-attachments/assets/2081fc92-7413-4c0e-8d5c-ed48320f4dc5" />

Network topology of Digital Twin stack, including **comodo**

<img width="871" height="557" alt="foo_308" src="https://github.com/user-attachments/assets/1dd85d26-5ac7-4e91-be07-80ebba209026" />

Screengrab of (deprecated) **comodo** web UI running an experiment

### Funding

The authors gratefully acknowledge support for this work from multiple sources including the UK Atomic Energy Authority through the Fusion Industry Programme, UKRI through grant UKRI/MR/C0037. The Fusion Industry programme is stimulating the growth of the UK fusion ecosystem and preparing it for the future global fusion power plant market. More information about the Fusion Industry Programme can be found online at [https://ccfe.ukaea.uk/programmes/fusion-industry-programme/](https://ccfe.ukaea.uk/programmes/fusion-industry-programme/).

## DANTE

### Overview

DANTE is an experiment which uses a high pressure hydraulic ram and heating elements to simulate geological activity. Samples of prepared rock are placed in a chamber and subjected to pressure from a powerful hydraulic ram.

> The measurement of deformation and physical property measurement of Earth forming minerals at high pressure and temperature is critical to understanding the Earth’s deep interior as well as the discovery and characterisation of novel materials. The proposed apparatus will “substantially  improve research capability beyond what currently exists opening up significant new scientific opportunities”

**Roadmap:** **Planned -> Evaluated -> In development -> Deploying** -> Commissioned

### Experimental setup

The DANTE experiment consists of a frame in which a hydraulic ram is situated, the ram presses upon a sample mounted in a chamber containing heating elements. Samples 

The pressure of the hydraulic system is monitored and used as the feedback loop for controlling electronically controlled valves to modulate the experiment pressure. Heating is applied and movement of the sample is monitored using acoustic sensors.

### Role of **`comodo`**

The previous iteration of this experiment was completely manually controlled, with experimental manually entering all setpoints from the machine's front panel. Data recording was also manual. 

**comodo** was created to allow the automation of this experiment and control each of the instruments which make it up. Further **comodo** is responsible for gathering all the experimental data and storing it for later analysis.

### Firmware used

- Current and voltage monitors - [Raspberry PI ADC Hat](https://github.com/comodo-lab/comodo/blob/dev/firmware/src/instruments/adafruit/ads1115.py])
- Pressure monitors - [ESI HP1410B](https://github.com/comodo-lab/comodo/blob/dev/firmware/src/instruments/esi/hp1410b.py)
- Heater controller - [Eurotherm 3204](https://github.com/comodo-lab/comodo/blob/dev/firmware/src/instruments/eurotherm/3204.py)
- Motor valve controller - In house development, not yet implemented

### Results

The DANTE experiment is still under development with the mechanical platform only being delivered late in 2026 and with the apparatus for the motor valve controllers yet to be assembled. 

Nonetheless, **comodo** has been deployed in the lab and testing and commissioning is underway for the available components. It is possible that **comodo** will be used in a pure data gathering mode on the previous iteration of the experiment.

### Media

<img width="600" height="800" alt="image" src="https://github.com/user-attachments/assets/bb607dd3-94be-462f-ba5e-24804a9789ec" />

DANTE Hydraulic Press

<img width="2048" height="1536" alt="image" src="https://github.com/user-attachments/assets/9e3a882d-a8fe-4bd2-8d35-e60130926a98" />

Control electronics for DANTE heating

### Funding

UKRI Natural Environment Research Council for funding support of this work (NE/V018272/1).

## Minimak

### Overview

Minimak is a miniaturised nuclear fusion experiment, supported by the UK Atomic Energy Authority's FOSTER programme. The experiment aims to act as a testbed for developing skills in the student community and act as a proving ground for Digital Twin technologies being developed at the University of Manchester.

**Roadmap:** **Planned -> Evaluated -> In development** -> Deploying -> Commissioned

### Experimental setup

The Minimak consists of a pressured chamber, filled with atmospheric gas. When enabled, a voltage probe causes the pressurised gas to decompose into plasma, toroidal and poloidal field (TF / PF) magnets then constrain the plasma into the shape of a torus.

A pump is electronically controlled to set the level of vacuum in the experiment chamber and computer controlled power supplies control the strength of the TF and PF magnets via voltage. Voltage is sourced on the voltage probe to cause plasma breakdown. Currently experiment mointoring is visual only, but is expected UV spectroscopy and possibly a langmuir probe will be added to extract plasma properties.

### Role of **`comodo`**

**comodo** is planned to be the control system and data gathering platform for this experiment. The developers of **comodo** have received the source code for the current control system on which to base the **comodo** firmware, which under development.

### Firmware used

Not yet developed

### Results

Yet to be obtained

### Media

<img width="740" height="504" alt="image" src="https://github.com/user-attachments/assets/7b6aef83-7239-49f9-bac3-f0de1c00bab4" />

Minimak chamber assembled at the manufacturer 

### Funding

 Fusion Opportunities in Skills, Training, Education, and Research (FOSTER) programme (T-PJP102-24)
