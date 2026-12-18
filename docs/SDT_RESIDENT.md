# Resident Simulated Daily Travel (SDT)

The resident SDT is an **activity- and tour-based microsimulation** of a typical
weekday for every synthetic household and person in the region. Instead of moving
zone-to-zone trip tables, it builds each person's **day as a chain of tours**, and
each tour as a sequence of **trips** linked by **stops**. Because travel is modeled
per person and per tour, it responds realistically to household structure, auto
availability, time of day, tolls, and value of time.

**Inputs:** synthetic households + persons (from PopSyn), zonal land use
(`tsm_landuse.csv`), and the distance/level-of-service skim. **Outputs:** household,
person, tour, and trip records that feed the trip-table and assignment steps.

---

## How a tour-based model works

A **tour** is a closed loop that starts and ends at an anchor (usually home), e.g.
*home → work → home*. Tours can carry intermediate **stops** (*home → daycare →
work → store → home*), and each leg between stops is a **trip** with its own mode.

The model runs in **four stages, in order**. Each stage is run for the whole
population before the next one starts, and each one **conditions** the next:
usual work locations shape auto ownership, auto ownership shapes mode choice,
tours frame where and when stops can be added, and stops define the trips.

---

## The four stages

1. **Work from home & usual locations** — which workers work from home (Telework
   Policy), shadow pricing, and each worker's / student's usual work, university
   or school zone.
2. **Autos & telecommute** — vehicles owned by each household, the type of each
   vehicle, and how often each worker telecommutes (and whether they do today).
3. **Tours & daily pattern** — work, university and school tours, then escort,
   maintenance and discretionary tours, and at-work subtours, each with a
   destination, time of day and mode. Each person is then labeled with their
   **daily pattern**: **M** (has a work/university/school tour), **N** (only other
   tours) or **H** (stays home). Shares by person type and work status are written
   to `sdt_resident_dap_summary_1.csv`.
4. **Stops & trips** — stops on each tour (how many, purpose, where, when), the
   mode of every trip, and the output files.

---

## Shadow prices

Shadow prices adjust work, university and school destination attractiveness so the
simulated workers and students in each zone match the zone's jobs and enrollment.

- **Generate shadow prices** (checked, default) — the model calibrates shadow
  prices during the run and writes them to the scenario folder (`shadowPrices`).
  The next run of the same scenario starts from that file. This adds the shadow
  pricing iterations to the run time.
- **Unchecked** — no calibration. The model reads the shadow price file given next
  to the checkbox (default `Inputs/shadowPrices/shadowPrices.csv` under the TSM
  location) and uses it as-is; nothing is written back. Use this to hold mandatory
  destinations fixed across alternatives or to save run time. The run will not
  start if the file does not exist. A scenario's own `shadowPrices` file can be
  copied into Inputs to serve as the fixed file.

---

## Outputs (a subfolder of the scenario directory)

Resident outputs go to the **Output subfolder** inside the Scenario Directory:
`<Scenario Directory>/SDT_Res` unless you type another name or leave it blank (the Scenario Directory itself). They include the
`sdt_resident_*_<iteration>.csv` files, `shadowPrices`, the checkpoint, the
generated `SDT_resident_model.toml`, `tsm_landuse.csv` and the SDT logs. The
folder is created on Save or Run, and the gray line under the field shows the
full path. When **Visitor** is also ticked, the visitor outputs
(`sdt_visitor_*`) go to the SDT Visitor subfolder (default `SDT_Vis`) in the
same run, so the skims are still read only once. The Scenario Directory itself
is set only in Project Settings. agentPlans and LDT Resident look for the SDT
outputs in these subfolders.

---

## Starting from a later stage (checkpoint)

Every stage saves its results to the **checkpoint file** (default
`sdt_resident_checkpoint.duckdb` in the output subfolder; any path can be chosen,
and the same file is both written and read). **Start from** picks the first stage
to run; the run always continues to the end, and the stages before it are read
from the checkpoint instead of being re-run.

- **1 - full run** — use for a new population, land use or Telework Policy.
- **2 - Autos & telecommute** — keeps work-from-home and usual locations (skips
  shadow pricing, the longest step).
- **3 - Tours** — keeps locations, autos and telecommute; e.g. a new skim in a
  feedback iteration.
- **4 - Stops & trips** — keeps all tours.

A stage that runs **replaces** its own saved results; the stages after it run in
the same run and are replaced too. The box under the checkpoint file shows, for
each stage, **when it last ran**, how long it took, and the settings it used
(Telework Policy, shadow prices, skim). A stage built on an older version of the
stage before it is marked **out of date**. Use it to decide whether a resume is
appropriate or a full run is needed.

The run refuses to resume when the checkpoint was made from a different synthetic
population or sample, or when a needed stage is missing or out of date. If the land
use, skim or Telework Policy changed since stage 1, the run continues but logs a
warning: the reused stages keep their earlier results. Shadow price settings apply
only when starting from stage 1.

With the same inputs, starting from a later stage gives exactly the same results as
a full run.

> **Tip:** Resident and Visitor can be run together (one run, shared skim read) or
> independently — use the **Models to run** checkboxes.
