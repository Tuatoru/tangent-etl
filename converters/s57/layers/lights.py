# converters/s-57/layers/lights.py
import geopandas as gpd
import pandas as pd
from ._s57_codes import (
    CATLIT_MAP,
    COLOUR_ABBR,
    EXCLIT_MAP,
    LITCHR_ABBR,
    LITCHR_MAP,
    LITVIS_MAP,
    MARSYS_MAP,
    STATUS_MAP,
    extract_tokens,
    get_col,
    translate_codes,
    translate_color_list,
)


def _period_from_sigseq(sigseq) -> float | None:
    if sigseq is None or (isinstance(sigseq, float) and pd.isna(sigseq)):
        return None
    parts = [p.strip().strip("()") for p in str(sigseq).split("+") if p.strip()]
    if not parts:
        return None
    try:
        total = sum(float(p) for p in parts)
        return round(total, 2) if total > 0 else None
    except ValueError:
        return None


def _build_light_notation(row: pd.Series) -> str | None:
    litchr_tokens = extract_tokens(row.get("LITCHR"))
    if not litchr_tokens:
        return None
    char_abbr = LITCHR_ABBR.get(litchr_tokens[0])
    if not char_abbr:
        return None

    parts = [char_abbr]

    siggrp_raw = row.get("SIGGRP")
    if pd.notna(siggrp_raw):
        grp = str(siggrp_raw).strip()
        if grp and grp not in {"(1)", "1"}:
            parts.append(grp if grp.startswith("(") else f"({grp})")

    col_abbr = "".join(
        COLOUR_ABBR.get(c, "") for c in extract_tokens(row.get("COLOUR"))
    )
    if col_abbr:
        parts.append(col_abbr)

    sigper = row.get("SIGPER")
    period = (
        float(sigper)
        if pd.notna(sigper)
        else _period_from_sigseq(row.get("SIGSEQ"))
    )
    if period:
        parts.append(f"{period:g}s")

    return " ".join(parts)


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Translates S-57 numeric codes and signal notation on LIGHTS into plain text columns."""
    df = gdf.copy()
    df["light_characteristic"] = translate_codes(get_col(df, "LITCHR"), LITCHR_MAP)
    df["light_notation"] = df.apply(_build_light_notation, axis=1)
    df["light_category"] = translate_codes(get_col(df, "CATLIT"), CATLIT_MAP)
    df["light_colors"] = translate_color_list(get_col(df, "COLOUR"))
    df["light_exhibition"] = translate_codes(get_col(df, "EXCLIT"), EXCLIT_MAP)
    df["light_visibility"] = translate_codes(get_col(df, "LITVIS"), LITVIS_MAP)
    df["marking_system"] = translate_codes(get_col(df, "MARSYS"), MARSYS_MAP)
    df["light_status"] = translate_codes(get_col(df, "STATUS"), STATUS_MAP)
    return df
