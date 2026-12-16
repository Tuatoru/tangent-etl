import re
import geopandas as gpd
import pandas as pd

try:
    from ._lnm_codes import (
        parse_aid_authority,
        parse_district_code,
        parse_district_name,
        parse_effective_window,
        parse_ll_colors,
        parse_lnm_aid_category,
        parse_signal_summary,
        parse_summary_clean,
        parse_vhf_channels,
        translate_atonis_status,
    )
except ImportError:
    from converters.lnm._lnm_codes import (
        parse_aid_authority,
        parse_district_code,
        parse_district_name,
        parse_effective_window,
        parse_ll_colors,
        parse_lnm_aid_category,
        parse_signal_summary,
        parse_summary_clean,
        parse_vhf_channels,
        translate_atonis_status,
    )

_LLNR_RE = re.compile(r"LLNR[:\s-]+(\d+(?:\.\d+)?)", re.IGNORECASE)
_ACTION_RE = re.compile(r"Action:\s*([A-Za-z_]+)", re.IGNORECASE)
_RESTRICTED_RE = re.compile(
    r"gunnery|danger\s*zone|closed\s*waters?|closed\s*at\s*all\s*times|security\s*zone|restricted\s*area|safety\s*zone|space\s*operations?|launch\s*hazard|space\s*debris|haz\s*nav|sinking|adrift",
    re.IGNORECASE,
)
_ADMIN_NOTICE_RE = re.compile(
    r"WAMS\s+review|Waterways\s+Analysis\s+and\s+Management\s+System|transitioned\s+to\s+a\s+visual\s+Maritime\s+Safety",
    re.IGNORECASE,
)
_DISCONTINUED_TOKENS_RE = re.compile(
    r"\b(?:DISCONTINUE|DISCONTINUED|STRUCT\s+DEST|STRUCT\s+MISSING|MISSING|ADRIFT)\b",
    re.IGNORECASE,
)
_ESTABLISHED_TOKENS_RE = re.compile(r"\b(?:ESTABLISH|ESTABLISHED)\b", re.IGNORECASE)

_DATE_COLS = ("BEGIN_DATE", "END_DATE", "CREATE_DATE", "MODIFIED_DATE")
_EPOCH_UTC = pd.Timestamp("1970-01-01", tz="UTC")

_INT_COLS = (
    "MSI_UID",
    "ESRI_OID",
    "AID_UID",
    "ATU",
    "WTRW_UID",
)

_FLOAT_COLS = (
    "llnr",
    "PRIMARY_LIGHT_LIST_NUMBER",
    "DECIMAL_LONGITUDE",
    "DECIMAL_LATITUDE",
)

_BOOL_COLS = (
    "is_restricted",
    "is_private",
    "is_admin_notice",
)

_LIST_COLS = ("structure_colors",)

_CANONICAL_STRING_COLS = (
    "TITLE",
    "STATUS",
    "MSI_GROUP",
    "SUB_CATEGORY",
    "TYPE",
    "WATERWAY_NAME",
    "DESCRIPTION",
    "COORDINATES_TYPE",
    "AID_NAME",
    "AID_TYPE",
    "DESCRIPTION_TYPE",
    "COLOR",
    "BNM_NUM",
    "DISCREP_STATUS",
    "TC_STATUS",
    "action",
    "modification_status",
    "notice_category",
    "aid_category",
    "aid_authority",
    "district_code",
    "district_name",
    "effective_window_text",
    "signal_summary",
    "vhf_channels",
    "summary_clean",
)


def _clean_text(val) -> str | None:
    if val is None or pd.isna(val):
        return None
    s = str(val).strip()
    return s if s and s.upper() != "N/A" else None


def _coalesce_cols(df: pd.DataFrame, candidates: tuple[str, ...]) -> pd.Series:
    result = pd.Series(pd.NA, index=df.index, dtype="object")
    for col in candidates:
        if col in df.columns:
            result = result.where(result.notna(), df[col])
    return result


def _filter_approved(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    status_raw = _coalesce_cols(df, ("STATUS", "MSI_STATUS"))
    status_str = status_raw.astype("string").str.strip().str.casefold()
    # Keep rows explicitly "approved" OR rows where status is null/missing (older active discFed rows)
    keep_mask = status_str.isna() | (status_str == "") | (status_str == "approved")
    return df[keep_mask].copy()


def _extract_llnr(row: pd.Series) -> float | None:
    for col in ("PRIMARY_LIGHT_LIST_NUMBER", "LLNR"):
        raw_num = row.get(col)
        if raw_num is not None and not pd.isna(raw_num):
            try:
                val = float(raw_num)
                if pd.notna(val) and val > 0:
                    return val
            except (TypeError, ValueError):
                pass

    desc = _clean_text(row.get("DESCRIPTION"))
    if desc:
        m = _LLNR_RE.search(desc)
        if m:
            return float(m.group(1))
    return None


def _extract_action(row: pd.Series) -> str | None:
    for col in ("DISCREP_STATUS", "TC_STATUS"):
        raw = _clean_text(row.get(col))
        if raw:
            return raw.upper()
    desc = _clean_text(row.get("DESCRIPTION"))
    if desc:
        m = _ACTION_RE.search(desc)
        if m:
            return m.group(1).upper()
    return None


def _resolve_mod_status(action: str | None) -> str:
    if not isinstance(action, str) or not action:
        return "Modified"
    if _DISCONTINUED_TOKENS_RE.search(action):
        return "Discontinued"
    if _ESTABLISHED_TOKENS_RE.search(action):
        return "NewlyAdded"
    return "Modified"



def _resolve_notice_category(row: pd.Series) -> str | None:
    for col in ("TYPE", "SUB_CATEGORY", "ATON_GROUP", "MSI_GROUP"):
        val = _clean_text(row.get(col))
        if val:
            return val
    return None


def _is_restricted_row(row: pd.Series) -> bool:
    for col in ("TYPE", "SUB_CATEGORY", "DISCREP_STATUS", "TC_STATUS", "DESCRIPTION"):
        val = _clean_text(row.get(col))
        if val and _RESTRICTED_RE.search(val):
            return True
    return False


def _is_private_row(row: pd.Series) -> bool:
    aid_type = _clean_text(row.get("AID_TYPE"))
    if aid_type and aid_type.upper() in {"PA", "PR"}:
        return True
    aton_grp = _clean_text(row.get("ATON_GROUP"))
    if aton_grp and "private" in aton_grp.lower():
        return True
    desc = _clean_text(row.get("DESCRIPTION"))
    if desc and "private aid" in desc.lower():
        return True
    return False


def _is_admin_notice_row(row: pd.Series) -> bool:
    if "WTRW_UID" in row.index and pd.isna(row.get("WTRW_UID")):
        return True
    desc = _clean_text(row.get("DESCRIPTION"))
    if desc and _ADMIN_NOTICE_RE.search(desc):
        return True
    return False


def _build_clean_summary(row: pd.Series) -> str | None:
    cleaned_desc = parse_summary_clean(_clean_text(row.get("DESCRIPTION")))
    if cleaned_desc:
        return cleaned_desc

    status_label = translate_atonis_status(
        _clean_text(row.get("DISCREP_STATUS")) or _clean_text(row.get("TC_STATUS"))
    )
    bnm = _clean_text(row.get("BNM_NUM"))
    if status_label and bnm:
        return f"{status_label} (BNM {bnm})"
    return status_label


def _to_epoch_ms(series: pd.Series) -> pd.Series:
    """Normalizes epoch ms/s or ISO-8601 strings into nullable Int64 UTC epoch milliseconds."""
    if series.empty:
        return pd.Series(pd.NA, index=series.index, dtype="Int64")

    numeric = pd.to_numeric(series, errors="coerce").astype("float64")
    sec_mask = numeric.notna() & (numeric.abs() > 0) & (numeric.abs() < 10_000_000_000)
    numeric = numeric.where(~sec_mask, numeric * 1000.0)

    missing = numeric.isna() & series.notna()
    if missing.any():
        parsed_dt = pd.to_datetime(series[missing], errors="coerce", utc=True)
        valid = parsed_dt.notna()
        if valid.any():
            ms_vals = (
                (parsed_dt[valid] - _EPOCH_UTC) // pd.Timedelta(milliseconds=1)
            ).astype("float64")
            numeric.loc[ms_vals.index] = ms_vals

    return numeric.round().astype("Int64")


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Filters approved USCG MSI/ATONIS notices and derives typed, human-readable LNM fields."""
    df = _filter_approved(gdf.copy())

    if df.empty:
        return normalize_schema(df)

    # Coalesce General MSI and ATONIS schemas into unified canonical columns
    df["AID_UID"] = _coalesce_cols(df, ("AID_UID", "AID_NUMBER"))
    df["MSI_UID"] = _coalesce_cols(df, ("MSI_UID", "LNM_UID", "ESRI_OID"))
    df["AID_NAME"] = _coalesce_cols(df, ("AID_NAME", "NAME"))

    descriptions = (
        df["DESCRIPTION"].apply(_clean_text)
        if "DESCRIPTION" in df.columns
        else pd.Series([None] * len(df), index=df.index)
    )

    df["llnr"] = df.apply(_extract_llnr, axis=1)
    df["action"] = df.apply(_extract_action, axis=1)
    df["modification_status"] = df["action"].apply(_resolve_mod_status)
    df["notice_category"] = df.apply(_resolve_notice_category, axis=1)
    df["is_restricted"] = df.apply(_is_restricted_row, axis=1)
    df["is_admin_notice"] = df.apply(_is_admin_notice_row, axis=1)

    color_series = (
        df["COLOR"] if "COLOR" in df.columns else pd.Series([None] * len(df), index=df.index)
    )
    df["structure_colors"] = color_series.apply(parse_ll_colors)

    df["aid_category"] = (
        df["DESCRIPTION_TYPE"].apply(parse_lnm_aid_category)
        if "DESCRIPTION_TYPE" in df.columns
        else pd.Series([None] * len(df), index=df.index)
    )
    df["aid_authority"] = (
        df["AID_TYPE"].apply(parse_aid_authority)
        if "AID_TYPE" in df.columns
        else pd.Series([None] * len(df), index=df.index)
    )
    df["is_private"] = df.apply(_is_private_row, axis=1)

    atu_series = (
        df["ATU"] if "ATU" in df.columns else pd.Series([None] * len(df), index=df.index)
    )
    df["district_code"] = atu_series.apply(parse_district_code)
    df["district_name"] = atu_series.apply(parse_district_name)

    df["effective_window_text"] = descriptions.apply(parse_effective_window)
    df["signal_summary"] = descriptions.apply(parse_signal_summary)
    df["vhf_channels"] = descriptions.apply(parse_vhf_channels)
    df["summary_clean"] = df.apply(_build_clean_summary, axis=1)

    return normalize_schema(df)


def normalize_schema(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Ensures uniform Arrow types across Point, LineString, and Polygon LNM files."""
    df = gdf.copy()
    geom_col = df.geometry.name

    for col in _DATE_COLS:
        if col not in df.columns:
            df[col] = pd.Series(pd.NA, index=df.index, dtype="Int64")
        else:
            df[col] = _to_epoch_ms(df[col])

    for col in _INT_COLS:
        if col not in df.columns:
            df[col] = pd.Series(pd.NA, index=df.index, dtype="Int64")
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

    for col in _FLOAT_COLS:
        if col not in df.columns:
            df[col] = pd.Series(float("nan"), index=df.index, dtype="float64")
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")

    for col in _BOOL_COLS:
        if col not in df.columns:
            df[col] = pd.Series(False, index=df.index, dtype="bool")
        else:
            df[col] = df[col].fillna(False).astype("bool")

    for col in _LIST_COLS:
        if col not in df.columns:
            df[col] = pd.Series([[] for _ in range(len(df))], index=df.index, dtype="object")
        else:
            df[col] = df[col].apply(lambda v: list(v) if isinstance(v, (list, tuple)) else [])

    for col in _CANONICAL_STRING_COLS:
        if col not in df.columns:
            df[col] = pd.Series(pd.NA, index=df.index, dtype="string")

    for col in df.columns:
        if (
            col == geom_col
            or col in _DATE_COLS
            or col in _INT_COLS
            or col in _FLOAT_COLS
            or col in _BOOL_COLS
            or col in _LIST_COLS
        ):
            continue
        df[col] = df[col].astype("string")

    if df.crs is None:
        df = df.set_crs("EPSG:4326")

    return df