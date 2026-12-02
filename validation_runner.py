"""Loaded-network validation workbook (.xlsx), written in Python from the
summarize CSV.

This is the optional post-step of the Summarization tool. summarize.exe writes a
per-link loaded CSV (assigned volumes + the ground-count field); here we read that
CSV and write an Excel workbook comparing assigned volume to ground counts --
overall, by facility type, and by volume group (%RMSE, %error, correlation).

Pure Python (pandas + openpyxl). It reports progress through the `log` callback
(the panel History box + log file) and never opens a console window.

Each directed link is compared as-is (count on the link vs that link's assigned
volume); there is no two-way folding. Every counted link is listed; the stats
use links whose count and assigned volume both exceed MIN_STATS_VOL.
"""
import os

MIN_STATS_VOL = 100.0

# County tab: links with counts above this only.
COUNTY_MIN_COUNT = 10000.0

# County -> regional model (from PathSkim/data/zones_county_model_lookup.csv;
# Broward is SERPM by zone majority). Counties not listed -> "non-MPO".
_MODEL_COUNTIES = {
    "SERPM": ["Broward", "Miami-Dade", "Palm Beach"],
    "CFRPM": ["Brevard", "Flagler", "Lake", "Marion", "Orange", "Osceola",
              "Seminole", "Sumter", "Volusia"],
    "TBRPM": ["Citrus", "Hernando", "Hillsborough", "Pasco", "Pinellas"],
    "D1RPM": ["Charlotte", "Collier", "DeSoto", "Glades", "Hardee", "Hendry",
              "Highlands", "Lee", "Manatee", "Okeechobee", "Polk", "Sarasota"],
    "TCRPM": ["Indian River", "Martin", "St. Lucie"],
    "NERPM": ["Baker", "Clay", "Duval", "Nassau", "Putnam", "St. Johns"],
    "NWFRPM": ["Bay", "Calhoun", "Escambia", "Franklin", "Gadsden", "Gulf", "Holmes",
               "Jackson", "Jefferson", "Leon", "Liberty", "Okaloosa", "Santa Rosa",
               "Wakulla", "Walton", "Washington"],
    "Gainesville": ["Alachua"],
}
_COUNTY_MODEL = {c.lower(): m for m, cs in _MODEL_COUNTIES.items() for c in cs}


def _model_of(county):
    if county == "(none)":
        return "(no county)"
    return _COUNTY_MODEL.get(county.strip().lower(), "non-MPO")

# (lower, upper) ground-count groups for the by-volume-group breakdown.
_VOLUME_GROUPS = [
    (0, 5000), (5000, 10000), (10000, 20000),
    (20000, 35000), (35000, 50000), (50000, float("inf")),
]


def _group_label(lo, hi):
    if hi == float("inf"):
        return "{:,}+".format(int(lo))
    return "{:,}-{:,}".format(int(lo), int(hi))


def _count_col(df, count_field):
    """The ground-count column is the user's choice (Summarization > Count
    field) and nothing else: no fallback to TSMv5.COUNT_24 or to the first
    *count* column, so the workbook always says which counts it used."""
    if not count_field:
        raise RuntimeError("no count field chosen -- pick one in the Count field list "
                           "next to Run Validation Stats")
    if count_field not in df.columns:
        have = [c for c in df.columns
                if any(k in c.upper() for k in ("CNT", "AADT")) or
                ("COUNT" in c.upper() and "COUNTY" not in c.upper() and "COUNTIES" not in c.upper())]
        raise RuntimeError("count field '%s' is not in the loaded CSV (count columns there: %s)"
                           % (count_field, ", ".join(have) or "none"))
    return count_field


def _pick_assigned_col(df, preferred):
    """Resolve the model-volume column: the caller's preference if present,
    else the known daily-total names -- legacy summarize CSVs carry 'Total',
    HyDRA-mode loaded networks carry 'VOL_DAILY' (matched case-insensitively)."""
    if preferred and preferred in df.columns:
        return preferred
    lower = {c.lower(): c for c in df.columns}
    for name in ("total", "vol_daily"):
        if name in lower:
            return lower[name]
    return None


def _stats_row(label, a, c):
    """Validation metrics for one group: a=assigned array, c=count array."""
    import numpy as np
    n = len(a)
    sa, sc = float(a.sum()), float(c.sum())
    diff = a - c
    rmse = float(np.sqrt(np.mean(diff ** 2))) if n else 0.0
    mean_c = sc / n if n else 0.0
    fit = _fit(a, c)
    return {
        "Group": label,
        "N (links)": n,
        "Total Count": round(sc),
        "Total Assigned": round(sa),
        "Assigned/Count": round(sa / sc, 4) if sc else 0.0,
        "% Error": round((sa - sc) / sc * 100, 2) if sc else 0.0,
        "% RMSE": round(rmse / mean_c * 100, 2) if mean_c else 0.0,
        "R2": round(fit[0], 4),          # fit through the origin (no constant)
    }


def _fit(a, c):
    """Regression of assigned (y) on count (x) through the origin (no constant):
    y = b0*x, b0 = sum(xy)/sum(x^2), R2 = 1 - SSE/sum(y^2) (uncentered, the
    standard through-origin R2). Returns (R2, b0)."""
    import numpy as np
    x = np.asarray(c, float); y = np.asarray(a, float)
    if len(x) < 2:
        return (0.0, 0.0)
    xx = float((x * x).sum()); yy = float((y * y).sum())
    b0 = float((x * y).sum()) / xx if xx > 0 else 0.0
    r2_0 = 1.0 - float(((y - b0 * x) ** 2).sum()) / yy if yy > 0 else 0.0
    return (r2_0, b0)


# Overall rows appended at the bottom of every table: (label, count floor).
# Groups are (lo, hi], so "excl. < 5,000" keeps counts > 5,000.
_TOTALS = [("ALL", 0), ("ALL excl. counts <= 5,000", 5000),
           ("ALL excl. counts <= 10,000", 10000)]


def _total_rows(asg, cnt):
    return [_stats_row(label, asg[cnt > floor], cnt[cnt > floor])
            for label, floor in _TOTALS if (cnt > floor).any()]


def write_validation_xlsx(csv_path, xlsx_path, count_field=None,
                          assigned_col="Total", facility_col=None,
                          a_col="A", b_col="B", log=print):
    """Read the summarize loaded CSV and write the validation workbook.

    Returns the number of counted (two-way) locations validated. Raises on
    missing dependencies or unusable input so the caller can surface the error.
    """
    try:
        import pandas as pd
        import numpy as np
    except ImportError as e:
        raise RuntimeError(
            "Validation stats need pandas + openpyxl in the QGIS Python "
            "environment (%s)." % e)

    if not os.path.exists(csv_path):
        raise FileNotFoundError("loaded CSV not found: %s" % csv_path)

    log("[validation] reading %s ..." % os.path.basename(csv_path))
    df = pd.read_csv(csv_path, low_memory=False)
    log("[validation] %d link rows read" % len(df))

    count_col = _count_col(df, count_field)
    assigned_col = _pick_assigned_col(df, assigned_col)
    if not assigned_col:
        raise RuntimeError("no assigned-volume column ('Total' / 'VOL_DAILY') "
                           "in the loaded CSV")
    if facility_col is None:
        facility_col = "FNAME" if "FNAME" in df.columns else (
            "FTYPE" if "FTYPE" in df.columns else None)
    log("[validation] count='%s'  assigned='%s'  facility='%s'"
        % (count_col, assigned_col, facility_col or "(none)"))

    # One row per DIRECTED link, exactly as on the link layer: no two-way
    # folding of volumes or counts, so each link's count is compared with that
    # link's own assigned volume and can be checked link by link.
    df = df.assign(
        _a=pd.to_numeric(df[a_col], errors="coerce"),
        _b=pd.to_numeric(df[b_col], errors="coerce"),
        _asg=pd.to_numeric(df[assigned_col], errors="coerce").fillna(0.0),
        _cnt=pd.to_numeric(df[count_col], errors="coerce").fillna(0.0),
    )
    counted = df[df["_cnt"] > 0].copy()
    if counted.empty:
        raise RuntimeError("count field '%s' has no positive counts -- nothing to validate"
                           % count_col)
    # County of the link: from_county, else to_county; model region from county.
    cty_cols = [c for c in ("from_county", "to_county") if c in counted.columns]
    if cty_cols:
        cty = counted[cty_cols[0]].astype("string").str.strip()
        for c in cty_cols[1:]:
            cty = cty.mask(cty.isna() | (cty == ""), counted[c].astype("string").str.strip())
        counted["_county"] = cty.mask(cty.isna() | (cty == ""), "(none)").astype(str)
        counted["_model"] = counted["_county"].map(_model_of)
    else:
        log("[validation] no from_county/to_county column: county and model-region tabs skipped")
    # Stats use links with both count and assigned volume above MIN_STATS_VOL;
    # every counted link is still listed on the Counted_Links sheet.
    counted["_use"] = (counted["_cnt"] > MIN_STATS_VOL) & (counted["_asg"] > MIN_STATS_VOL)
    used = counted[counted["_use"]]
    log("[validation] %d counted links; %d with count and volume > %g used in stats"
        % (len(counted), len(used), MIN_STATS_VOL))
    if used.empty:
        raise RuntimeError("no link has both count and assigned volume above %g" % MIN_STATS_VOL)

    asg = used["_asg"].to_numpy(float)
    cnt = used["_cnt"].to_numpy(float)

    # ---- Summary sheet: ALL, ALL excl. counts <= 5,000, ALL excl. <= 10,000 --
    summary_rows = _total_rows(asg, cnt)
    summary_df = pd.DataFrame(summary_rows)

    # ---- By facility type -----------------------------------------------------
    fac_rows = []
    if facility_col:
        fac = used[facility_col].fillna("(blank)").astype(str)
        for name, g in used.groupby(fac):
            fac_rows.append(_stats_row(name, g["_asg"].to_numpy(float),
                                       g["_cnt"].to_numpy(float)))
        fac_rows += _total_rows(asg, cnt)
    fac_df = pd.DataFrame(fac_rows) if fac_rows else pd.DataFrame(
        [{"Group": "(no facility column)"}])

    # ---- By volume group (of the count) ---------------------------------------
    vol_rows = []
    for lo, hi in _VOLUME_GROUPS:
        m = (cnt > lo) & (cnt <= hi)
        if m.any():
            vol_rows.append(_stats_row(_group_label(lo, hi), asg[m], cnt[m]))
    vol_rows += _total_rows(asg, cnt)
    vol_df = pd.DataFrame(vol_rows) if vol_rows else pd.DataFrame(
        [{"Group": "(none)"}])

    # ---- By county (counts > COUNTY_MIN_COUNT) and by model region ------------
    def _grouped(frame, key, order=None):
        rows = []
        keys = order or sorted(frame[key].unique(), key=lambda k: (k.startswith("("), k))
        for k in keys:
            g = frame[frame[key] == k]
            if len(g):
                rows.append(_stats_row(k, g["_asg"].to_numpy(float), g["_cnt"].to_numpy(float)))
        return rows

    cty_df = mdl_df = None
    if "_county" in used.columns:
        big = used[used["_cnt"] > COUNTY_MIN_COUNT]
        cty_rows = _grouped(big, "_county")
        if len(big):
            cty_rows.append(_stats_row("ALL counties (counts > {:,.0f})".format(COUNTY_MIN_COUNT),
                                       big["_asg"].to_numpy(float), big["_cnt"].to_numpy(float)))
        cty_df = pd.DataFrame(cty_rows) if cty_rows else pd.DataFrame(
            [{"Group": "(no links with counts > {:,.0f})".format(COUNTY_MIN_COUNT)}])
        cty_df = cty_df.rename(columns={"Group": "County"})
        order = [m for m in _MODEL_COUNTIES] + ["non-MPO", "(no county)"]
        mdl_rows = _grouped(big, "_model", [m for m in order if (big["_model"] == m).any()])
        if len(big):
            mdl_rows.append(_stats_row("ALL regions (counts > {:,.0f})".format(COUNTY_MIN_COUNT),
                                       big["_asg"].to_numpy(float), big["_cnt"].to_numpy(float)))
        mdl_df = pd.DataFrame(mdl_rows) if mdl_rows else pd.DataFrame(
            [{"Group": "(no links with counts > {:,.0f})".format(COUNTY_MIN_COUNT)}])
        mdl_df = mdl_df.rename(columns={"Group": "Model Region"})

    # ---- Every counted link (for scatter plots / link-by-link checks) ---------
    detail_cols = {"A": counted["_a"].astype("Int64"),
                   "B": counted["_b"].astype("Int64")}
    if facility_col:
        detail_cols["Facility"] = counted[facility_col].astype(str)
    if "_county" in counted.columns:
        detail_cols["County"] = counted["_county"]
        detail_cols["Model Region"] = counted["_model"]
    detail_cols["Count"] = counted["_cnt"].round().astype("Int64")
    detail_cols["Assigned"] = counted["_asg"].round().astype("Int64")
    detail_df = pd.DataFrame(detail_cols)
    detail_df["Diff"] = detail_df["Assigned"] - detail_df["Count"]
    detail_df["In_Stats"] = counted["_use"].map({True: "Y", False: "N"})

    notes_df = pd.DataFrame({"Notes": [
        "Source CSV: %s" % csv_path,
        "Count column: %s   Assigned column: %s" % (count_col, assigned_col),
        "One row per directed link: no two-way folding of volumes or counts.",
        "Counted_Links lists every link with count > 0 (%d links)." % len(counted),
        "Stats use links with count > %g AND assigned volume > %g (%d links; In_Stats = Y)."
        % (MIN_STATS_VOL, MIN_STATS_VOL, len(used)),
        "Every table ends with three overall rows: ALL, ALL excl. counts <= 5,000 and",
        "ALL excl. counts <= 10,000, to show how low-volume links move the metrics.",
        "By_County_gt10k: links with counts > {:,.0f} only, by county (from_county, else"
        " to_county).".format(COUNTY_MIN_COUNT),
        "By_ModelRegion_gt10k: same links, by regional model from the county (SERPM, CFRPM,",
        "TBRPM, D1RPM, TCRPM, NERPM, NWFRPM, Gainesville; other counties non-MPO).",
        "% RMSE = RMSE / mean(count) x 100, over the links in the group.",
        "% Error = (total assigned - total count) / total count x 100.",
        "R2: least-squares fit through the origin (no constant), assigned = Slope x count;",
        "R2 = 1 - sum((assigned - Slope x count)^2) / sum(assigned^2) (uncentered).",
    ]})

    # ---- Write workbook -------------------------------------------------------
    log("[validation] writing %s ..." % os.path.basename(xlsx_path))
    try:
        with pd.ExcelWriter(xlsx_path, engine="openpyxl") as xw:
            summary_df.to_excel(xw, sheet_name="Summary", index=False)
            fac_df.to_excel(xw, sheet_name="By_FacilityType", index=False)
            vol_df.to_excel(xw, sheet_name="By_VolumeGroup", index=False)
            if cty_df is not None:
                cty_df.to_excel(xw, sheet_name="By_County_gt10k", index=False)
                mdl_df.to_excel(xw, sheet_name="By_ModelRegion_gt10k", index=False)
            detail_df.to_excel(xw, sheet_name="Counted_Links", index=False)
            notes_df.to_excel(xw, sheet_name="Notes", index=False)
            for ws in xw.book.worksheets:
                for col in ws.columns:
                    width = max((len(str(c.value)) for c in col if c.value is not None),
                                default=10)
                    ws.column_dimensions[col[0].column_letter].width = min(width + 2, 40)
    except PermissionError:
        raise RuntimeError(
            "cannot write %s -- close it in Excel and re-run." % xlsx_path)

    log("[validation] DONE -- %d counted links, %d in stats, overall %%RMSE %.1f, R2 %.3f"
        % (len(counted), len(used), summary_rows[0]["% RMSE"], summary_rows[0]["R2"]))
    return len(counted)
