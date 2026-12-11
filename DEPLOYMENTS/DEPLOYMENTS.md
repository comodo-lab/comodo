# Deployments

This page lists the experimental setups that use **`comodo`**, or are being set up to use it.
Each entry describes the experiment and how far along the deployment is.
It also explains what **`comodo`** does there:
which instruments it controls or monitors, which firmware modules it uses, and any results it has contributed to.

Are you using **`comodo`** in your own experiment? [Share your deployment with us!](../CONTRIBUTING.md#sharing-your-deployment).

- [Deployments](#deployments)
  - [GDPS](#gdps)
  - [DANTE](#dante)
  - [MiniMak](#minimak)

<!-- Template
Please use this template to add a new deployment to the list.

## Project Title
### Overview
Name, date, summary
**Roadmap:** Planned -> Evaluated -> In development -> Deploying -> Commissioned
### Experimental setup
Explain which instruments are used, how they are connected, and what is being measured.
### Role of **`comodo`**
What is comodo's role in the deployment? Is it used for data acquisition, control, or both? How does it interact with other components of the setup?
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

As part of the [LIBRTI](https://www.ukaea.org/work/librti/) project, a deployment of Comodo was undertaken on the Gas-Driven Permeation System (GDPS) experiment at the University of Manchester. The experiment aims to determine the permeability of various fusion related materials by relevant gasses.

**Roadmap:** **Planned -> Evaluated -> In development -> Deploying** -> Commissioned

### Experimental setup

The GDPS is formed of a pressurised tube which passes through a furnace, into which gas mixtures can be introduced. Discs of sample material are clamped part way through the tube.

Upstream, flow meters and valves are used to control the gas mixture and to achieve the desired pressure for the experiment. Downstream, a mass spectrometer monitors the quantity of target gas which has permeated through the sample discs.

### Role of **`comodo`**

Prior to the introduction of Comodo, the GDPS was being controlled using a mixture of manufacturer produced interfaces, manufacturer produced labview components, custom labview components. Control was largely manual, with experimentalists continuously adjusting e.g. flow rates through a UI and furnace temperatures using the instrument's front panel.

Comodo was used to replace the mixture of interfaces with a single application and the opportunity was taken to automate previously manually controlled elements of the experiment.

### Firmware used

- Furnace - [Carbolite Gero ](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/carbolite_gero_thermocouple.py)
- Flow controller - [EL-FLOW Select](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/el_flow_select_massflow.py)
- Pressure meter - [Pfeiffer MPT 200](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/pfeiffer_mpt_200_pressure.py)
- Mass Spectrometer - [Pfeiffer PrismaPro ](https://github.com/comodo-lab/comodo/blob/lab-with-PID/firmware/sensors/pfeiffer_prismapro.py)

### Results

Results enabled by Comodo were presented at the [eighteenth international conference on civil, structural and environmental engineering computing](https://www.ctresources.info/ccc/pub.html?f=v10cc25), with an [accompanying paper](https://www.ctresources.info/ccc/download/ccc.10542.pdf) highlighting the role of Comodo, including its use in a Digital Twin Stack.

### Media

<img width="995" height="318" alt="foo_306" src="https://github.com/user-attachments/assets/b2839042-e458-4c73-8d6d-47c950ec4b71" />
GDPS system (left), sample chamber and sample holder Illustration (right)

<img width="1023" height="616" alt="foo_307" src="https://github.com/user-attachments/assets/2081fc92-7413-4c0e-8d5c-ed48320f4dc5" />
Network topology of Digital Twin stack, including Comodo

<img width="871" height="557" alt="foo_308" src="https://github.com/user-attachments/assets/1dd85d26-5ac7-4e91-be07-80ebba209026" />
Screengrab of (deprecated) Comodo web UI running an experiment

### Funding

The authors gratefully acknowledge support for this work from multiple sources including the UK Atomic Energy Authority through the Fusion Industry Programme, UKRI through grant UKRI/MR/C0037. The Fusion Industry programme is stimulating the growth of the UK fusion ecosystem and preparing it for the future global fusion power plant market. More information about the Fusion Industry Programme can be found online at [https://ccfe.ukaea.uk/programmes/fusion-industry-programme/](https://ccfe.ukaea.uk/programmes/fusion-industry-programme/).

## DANTE

### Overview

Name, date, summary

**Roadmap:** Planned -> Evaluated -> In development -> Deploying -> Commissioned

### Experimental setup


### Role of **`comodo`**


### Firmware used


### Results


### Media


### Funding


## MiniMak

### Overview

Name, date, summary

**Roadmap:** Planned -> Evaluated -> In development -> Deploying -> Commissioned

### Experimental setup


### Role of **`comodo`**


### Firmware used


### Results


### Media


### Funding
