"""Shared SDT run logic for the resident and visitor dialogs.

The SDT engine is a single exe (`sdt-run.exe --config <SDT_Res>/SDT_resident_model.toml`); resident and
visitor are toggled via the [models] flags. Either dialog can request a resident
run, a visitor run, or both — when both are requested a single process runs them
so the skims are read only once (the expensive step).

Outputs: resident results go to <Scenario Directory>/<SDT_Res subfolder> and
visitor results to <Scenario Directory>/<SDT_Vis subfolder> (Config
subdir_sdt_res / subdir_sdt_vis, set in the SDT dialogs; the engine's
visitor_output_dir keeps them apart within one run). The scenario directory is
never written here.

Land-use prep (26k -> 8.7k + derived columns) is converter #8, kept as the 1:1 R
step for now; it produces tsm_landuse.csv that the model reads as taz_data.
"""
import os
import subprocess
from .tsm_settings import Config
from .model_run import run_gated_model_result, begin_run_console, closes_run_console

TELEWORK_TO_SHARE = {"7%": "0.07", "10%": "0.10", "15%": "0.15", "20%": "0.20", "25%": "0.25"}


def _fwd(path):
    return str(path).replace("\\", "/")


# Resident stages (sdt-run [checkpoint] start_from). A run starts at the chosen
# stage and always runs to the end; earlier stages come from the checkpoint.
SDT_STAGE_TITLES = [
    "Work from home & usual locations (full run)",
    "Autos & telecommute",
    "Tours & daily pattern",
    "Stops & trips",
]
SDT_STAGE_NAMES = ["locations", "mobility", "tours", "stops_trips"]
CHECKPOINT_FILE_NAME = "sdt_resident_checkpoint.duckdb"


def default_checkpoint_file(out_dir):
    """Default checkpoint: <SDT_Res output folder>/sdt_resident_checkpoint.duckdb."""
    return _fwd(os.path.join(out_dir, CHECKPOINT_FILE_NAME)) if out_dir else ""


def checkpoint_info(path):
    """Text summary of the stages saved in a checkpoint (sdt-run --checkpoint-info)."""
    if not path:
        return "No checkpoint file set."
    if not os.path.isfile(path):
        return (f"Checkpoint file: {path}\n  (does not exist yet - a run starting "
                "from stage 1 creates it)")
    sdt_exe = Config().app_exe("sdt/sdt-run.exe")
    if not os.path.exists(sdt_exe):
        return f"sdt-run.exe not found at: {sdt_exe}"
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([sdt_exe, "--checkpoint-info", path], capture_output=True,
                           text=True, timeout=60, creationflags=flags)
        return (r.stdout or r.stderr or "").strip() or "(no information)"
    except Exception as e:
        return f"Could not read checkpoint: {e}"


def default_shadow_price_file(settings=None):
    """Default fixed shadow price file used when shadow prices are not generated:
    {tsm_location}/Inputs/shadowPrices/shadowPrices.csv."""
    settings = settings or Config()
    return _fwd(os.path.join(settings.tsm_root() or "", "Inputs", "shadowPrices", "shadowPrices.csv"))


@closes_run_console
def run_sdt_models(flags):
    """Run the SDT model(s). `flags` is a dict of the [models] toggles:
       resident, wfh, mandatory, auto_own, veh_type, tour, stop, trip,
       visitor, visitor_veh.  Returns (ok: bool, message: str)."""
    run_resident = flags.get("resident", False)
    run_visitor = flags.get("visitor", False)
    settings = Config()
    scenario_dir = settings.get("scenarioDir")
    # Resolve to the v6 default if General Configuration was never opened this
    # session, and seed it back (in-memory setting) so no step builds a path
    # relative to the process cwd. See Config.tsm_root().
    tsm_location = settings.tsm_root()
    settings.set("tsm_location", tsm_location)
    plugin_dir = settings.get("plugin_dir")

    if not (run_resident or run_visitor):
        return False, "Select at least one model to run (Resident and/or Visitor)."
    if not scenario_dir:
        return False, "No scenario directory set (Project Settings)."
    if not tsm_location:
        return False, "No TSM location set (General Configuration)."

    # Resident and visitor output subfolders (created if missing). The run's
    # shared files (control file, logs, land use) go to the resident folder,
    # or the visitor folder for a visitor-only run.
    try:
        res_dir = settings.step_dir("sdt_res", create=run_resident)
        vis_dir = settings.step_dir("sdt_vis", create=run_visitor)
    except (ValueError, OSError) as e:
        return False, f"SDT output subfolder: {e}"
    run_dir = res_dir if run_resident else vis_dir

    # One live-tail window for the whole SDT run (no per-step black windows).
    begin_run_console(os.path.join(run_dir, "SDT.log"), "SDT - run log")

    landuse_layer_path = settings.get("landuse_layer_path")
    skim_file = settings.get("skim_file")
    if not landuse_layer_path:
        return False, "Please select a land-use layer."
    if not skim_file:
        return False, "Please select a skim file."

    # ---- 1) Land-use prep (#8) -> tsm_landuse.csv -------------------------
    # se_aggregate.exe replaces SDT_resident_LUPrep.R (args: gpkg, out, default).
    se_exe = settings.app_exe("utilities/se_aggregate.exe")
    tsm_landuse = os.path.join(run_dir, "tsm_landuse.csv")
    # Default land-use table is a MODEL input ({tsm_location}/Inputs/landuse), not a plugin asset.
    tsm_landuse_default = os.path.join(tsm_location, "Inputs", "landuse",
                                       "tsm_landuse_default.csv").replace("\\", "/")
    if not os.path.exists(se_exe):
        return False, f"Land-use prep utility not found: {se_exe}"
    try:
        r = settings.run_app([se_exe, landuse_layer_path, tsm_landuse, tsm_landuse_default],
                             log_path=os.path.join(run_dir, "SDT_landuse.log"), console=True)
        if r.returncode != 0 or not os.path.exists(tsm_landuse):
            return False, "Land-use prep (26k -> 8.7k) failed."
    except Exception as e:
        return False, f"Land-use prep failed: {e}"

    # ---- 2) Generate <run_dir>/SDT_resident_model.toml from the template
    syn_hh = settings.get("synHH_file") or os.path.join(scenario_dir, "Combined", "synthetic_households.csv")
    syn_per = settings.get("synPer_file") or os.path.join(scenario_dir, "Combined", "synthetic_persons.csv")
    telework = settings.get("telework_share") or "15%"
    wfh_share = TELEWORK_TO_SHARE.get(telework, "0.15")
    year = settings.get("scenarioYear") or settings.get("networkYear") or "2024"
    threads = settings.num_processors()

    # Shadow prices are SCENARIO STATE, not a plugin asset: each scenario
    # converges its own. Prefer the scenario's own file (written to
    # the SDT_Res folder by the previous run) and fall back to the shipped TSMv4 seed
    # only to bootstrap a scenario that has never run shadow pricing -- so
    # scenarios never inherit each other's prices via the plugin config.
    # The engine writes and reads the same CSV layout
    # (TAZ,WORK_0..WORK_4,UNIV_SP,SCHOOL_SP), so the file round-trips.
    #
    # Generation is optional (SDT Resident dialog "Generate shadow prices"):
    #   on  -> calibrate in this run; read/write the scenario's shadowPrices (above)
    #   off -> no calibration; read the user's fixed file (default
    #          {tsm_location}/Inputs/shadowPrices/shadowPrices.csv); nothing is written.
    sp_generate = settings.get("sdt_shadow_pricing")
    sp_generate = True if sp_generate is None else bool(sp_generate)
    if sp_generate:
        sp_seed = os.path.join(plugin_dir, "config", "sdt_parameters",
                               "shadowPrices_TSMv4_3.csv")
        # Older runs wrote shadowPrices to the scenario folder itself.
        shadow_input = next((f for f in (os.path.join(res_dir, "shadowPrices"),
                                         os.path.join(scenario_dir, "shadowPrices"))
                             if os.path.exists(f)), sp_seed)
        print("SDT shadow prices: generated (start from %s)" % shadow_input)
    # Resident stage + checkpoint (stages before start_stage are read from it).
    start_stage = int(flags.get("start_stage") or 1)
    checkpoint_file = settings.get("sdt_checkpoint_file") or default_checkpoint_file(res_dir)
    if run_resident and start_stage > 1 and not os.path.isfile(checkpoint_file):
        return False, (f"Starting from stage {start_stage} needs the checkpoint file, "
                       f"which does not exist:\n{checkpoint_file}")
    if not sp_generate:
        shadow_input = settings.get("sdt_shadow_price_file") or default_shadow_price_file(settings)
        # Shadow prices are only read in stage 1.
        if run_resident and start_stage == 1 and not os.path.isfile(shadow_input):
            return False, ("Shadow prices are not being generated, so a shadow price file is "
                           f"required.\nFile not found: {shadow_input}")
        print("SDT shadow prices: fixed file %s (no calibration)" % shadow_input)

    repl = {
        # SDT coefficient/parameter dirs (config/...) are shipped IN the plugin and
        # resolved relative to project_dir, so point project_dir at the plugin folder.
        "{project_dir}": _fwd(plugin_dir).rstrip("/") + "/",
        # vehicle-type-choice alts are year/scenario inputs under Inputs/vehTypeChoice.
        "{tsm_location}": _fwd(tsm_location).rstrip("/"),
        "{syn_hh}": _fwd(syn_hh),
        "{syn_per}": _fwd(syn_per),
        "{tsm_landuse}": _fwd(tsm_landuse),
        "{output_dir}": _fwd(run_dir).rstrip("/"),
        "{visitor_output_dir}": _fwd(vis_dir).rstrip("/"),
        "{shadow_input}": _fwd(shadow_input),
        "{sp_enabled}": "true" if sp_generate else "false",
        "{checkpoint_file}": _fwd(checkpoint_file),
        "{start_from}": SDT_STAGE_NAMES[max(1, min(start_stage, 4)) - 1],
        "{skim}": _fwd(skim_file),
        "{wfh_share}": str(wfh_share),
        "{year}": str(year),
        "{threads}": str(threads),
        "{run_resident}": "true" if run_resident else "false",
        "{run_wfh}": "true" if flags.get("wfh") else "false",
        "{run_mandatory}": "true" if flags.get("mandatory") else "false",
        "{run_auto_own}": "true" if flags.get("auto_own") else "false",
        "{run_veh_type}": "true" if flags.get("veh_type") else "false",
        "{run_tour}": "true" if flags.get("tour") else "false",
        "{run_stop}": "true" if flags.get("stop") else "false",
        "{run_trip}": "true" if flags.get("trip") else "false",
        "{run_visitor}": "true" if run_visitor else "false",
        "{run_visitor_veh}": "true" if flags.get("visitor_veh") else "false",
    }

    # The generated run config is SCENARIO-specific, so it is written to the
    # run's output folder (SDT_resident_model.toml), never into the plugin. The
    # coefficient/parameter dirs it references stay in the plugin and resolve
    # against project_dir (absolute), not against this file's location.
    template = os.path.join(plugin_dir, "templates", "sdt_model_template.toml")
    model_toml = os.path.join(run_dir, "SDT_resident_model.toml")
    try:
        with open(template, "r", encoding="utf-8") as f:
            text = f.read()
        for k, v in repl.items():
            text = text.replace(k, v)
        os.makedirs(run_dir, exist_ok=True)
        with open(model_toml, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Wrote SDT config: {model_toml}")
    except Exception as e:
        return False, f"Error writing SDT_resident_model.toml: {e}"

    # ---- 3) Run sdt-run.exe --config SDT_resident_model.toml ------------
    sdt_exe = settings.app_exe("sdt/sdt-run.exe")
    if not os.path.exists(sdt_exe):
        return False, f"sdt-run.exe not found at: {sdt_exe}"
    # Run via the shared gated runner in its own console window (live output,
    # interruptible) with the output tee'd to a per-model log so a resident run and
    # a visitor run don't overwrite each other's log:
    #   resident only -> SDT_resident.log,  visitor only -> SDT_visitor.log,
    #   both          -> SDT_resident_visitor.log
    which = "_".join(m for m, on in (("resident", run_resident), ("visitor", run_visitor)) if on) or "sdt"
    sdt_log = os.path.join(run_dir, f"SDT_{which}.log")
    label = f"SDT {which.replace('_', '+')} model"
    ok, _title, msg = run_gated_model_result([sdt_exe, "--config", model_toml], label,
                                             log_path=sdt_log, console=True)
    if not ok:
        return False, msg

    which = " + ".join([m for m, on in (("Resident", run_resident), ("Visitor", run_visitor)) if on])
    where = "\n".join(f"{m} outputs: {d}" for m, d, on in (("Resident", res_dir, run_resident),
                                                            ("Visitor", vis_dir, run_visitor)) if on)
    return True, f"SDT model completed ({which}).\n\n{where}"
