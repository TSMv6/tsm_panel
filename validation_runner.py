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
    return {
        "Group": label,
        "N (links)": n,
        "Total Count": round(sc),
        "Total Assigned": round(sa),
        "Assigned/Count": round(sa / sc, 4) if sc else 0.0,
        "% Error": round((sa - sc) / sc * 100, 2) if sc else 0.0,
        "RMSE": round(rmse, 1),
        "% RMSE": round(rmse / mean_c * 100, 2) if mean_c else 0.0,
    }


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

    def _with_r(row, a_, c_):
        corr = float(np.corrcoef(a_, c_)[0, 1]) if len(a_) > 1 else 0.0
        row["R"] = round(corr, 4)
        row["R2"] = round(corr * corr, 4)
        return row

    # ---- Summary sheet: ALL, and ALL without the 0-5,000 count group ----------
    lo_cut = _VOLUME_GROUPS[0][1]
    hi_m = cnt > lo_cut          # groups are (lo, hi], as in summarize.exe
    summary_rows = [_with_r(_stats_row("ALL", asg, cnt), asg, cnt)]
    if hi_m.any():
        summary_rows.append(_with_r(_stats_row("ALL excl. %s group" % _group_label(*_VOLUME_GROUPS[0]),
                                               asg[hi_m], cnt[hi_m]), asg[hi_m], cnt[hi_m]))
    summary_df = pd.DataFrame(summary_rows)

    # ---- By facility type -----------------------------------------------------
    fac_rows = []
    if facility_col:
        fac = used[facility_col].fillna("(blank)").astype(str)
        for name, g in used.groupby(fac):
            fac_rows.append(_stats_row(name, g["_asg"].to_numpy(float),
                                       g["_cnt"].to_numpy(float)))
    fac_df = pd.DataFrame(fac_rows) if fac_rows else pd.DataFrame(
        [{"Group": "(no facility column)"}])

    # ---- By volume group (of the count) ---------------------------------------
    vol_rows = []
    for lo, hi in _VOLUME_GROUPS:
        m = (cnt > lo) & (cnt <= hi)
        if m.any():
            vol_rows.append(_stats_row(_group_label(lo, hi), asg[m], cnt[m]))
    vol_df = pd.DataFrame(vol_rows) if vol_rows else pd.DataFrame(
        [{"Group": "(none)"}])

    # ---- Every counted link (for scatter plots / link-by-link checks) ---------
    detail_cols = {"A": counted["_a"].astype("Int64"),
                   "B": counted["_b"].astype("Int64")}
    if facility_col:
        detail_cols["Facility"] = counted[facility_col].astype(str)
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
        "Summary row 2 drops the %s count group to show the effect of low-volume links."
        % _group_label(*_VOLUME_GROUPS[0]),
        "%% RMSE = RMSE / mean(count) x 100, over the links in the group.",
        "%% Error = (total assigned - total count) / total count x 100.",
    ]})

    # ---- Write workbook -------------------------------------------------------
    log("[validation] writing %s ..." % os.path.basename(xlsx_path))
    try:
        with pd.ExcelWriter(xlsx_path, engine="openpyxl") as xw:
            summary_df.to_excel(xw, sheet_name="Summary", index=False)
            fac_df.to_excel(xw, sheet_name="By_FacilityType", index=False)
            vol_df.to_excel(xw, sheet_name="By_VolumeGroup", index=False)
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
