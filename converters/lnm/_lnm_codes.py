import html
import re
import pandas as pd

try:
    from ..lightlist._ll_codes import LL_DESCRIPTION_TYPE_MAP, parse_ll_colors
except ImportError:
    from converters.lightlist._ll_codes import LL_DESCRIPTION_TYPE_MAP, parse_ll_colors

LNM_AID_TYPE_MAP = {
    "FD": "Federal",
    "PA": "Private",
    "PR": "Private",
    "CA": "Coast Guard / Cooperative",
}

USCG_DISTRICT_MAP = {
    1: "District 1 (New England)",
    2: "District 2 (Western Rivers)",
    5: "District 5 (Mid-Atlantic)",
    7: "District 7 (Southeast)",
    8: "District 8 (Gulf Coast & Western Rivers)",
    9: "District 9 (Great Lakes)",
    11: "District 11 (California)",
    13: "District 13 (Pacific Northwest)",
    14: "District 14 (Hawaii & Pacific)",
    17: "District 17 (Alaska)",
}

ATONIS_STATUS_MAP = {
    "STRUCT DEST": "Structure Destroyed",
    "STRUCT DMGD": "Structure Damaged",
    "STRUCT MISSING": "Structure Missing",
    "DBD DEST": "Dayboard Destroyed",
    "DBD DMGD": "Dayboard Damaged",
    "LT EXT": "Light Extinguished",
    "LT IMCH": "Light Improper Characteristic",
    "REDUCED INT": "Reduced Light Intensity",
    "NIGHT LT BURNING DAY": "Night Light Burning by Day",
    "DAYMK MISSING": "Daymark Missing",
    "DAYMK DMGD": "Daymark Damaged",
    "DAYMK IMCH": "Daymark Improper Characteristic",
    "OFF STA": "Off Station",
    "OFF STATION": "Off Station",
    "MISSING": "Missing",
    "ADRIFT": "Adrift",
    "SINKING": "Sinking",
    "BUOY DMGD": "Buoy Damaged",
    "RAC INOP": "RACON Inoperative",
    "SS INOP": "Sound Signal Inoperative",
    "MSLD SIG": "Misleading Signal",
    "HAZ NAV": "Hazard to Navigation",
    "TRLB": "Temp Lighted Buoy",
    "TRUB": "Temp Unlighted Buoy",
    "TRLT": "Temp Light",
    "TRSAIS": "Temp Synthetic AIS",
    "VEGETATION": "Obscured by Vegetation",
    "STATUS UNREPORTED": "Status Unreported",
    "TRLB": "Temp Lighted Buoy",
    "TRUB": "Temp Unlighted Buoy",
    "TRLT": "Temp Light",
    "TRDBN": "Temp Daybeacon",
    "TRSAIS": "Temp Synthetic AIS",

}

_EFFECTIVE_WINDOW_RE = re.compile(
    r"\bFrom:\s*(\d{4}-\d{2}-\d{2})(?:\s*[;,]?\s*To:\s*(\d{4}-\d{2}-\d{2}))?",
    re.IGNORECASE,
)

_LIGHT_SIGNAL_RE = re.compile(
    r"\b(?:"
    r"(?:LFl|FFl|OcFl|Fl|FL|Iso|ISO|Oc|OC|VQ|UQ|IVQ|IUQ|IQ|Mo|MO|Al|AL|Q|F)"
    r"(?:\s*\([0-9A-Za-z+]+\))?"
    r"\s+(?:W|R|G|Y|Bu|BU|Am|AM|Or|OR)(?:/(?:W|R|G|Y|Bu|BU|Am|AM|Or|OR))?"
    r"(?:\s+\d+(?:\.\d+)?\s*[sS])?"
    r"|"
    r"(?:LFl|FFl|OcFl|Fl|FL|Iso|ISO|Oc|OC|VQ|UQ|IVQ|IUQ|IQ|Mo|MO|Al|AL)"
    r"(?:\s*\([0-9A-Za-z+]+\))?"
    r"\s*\d+(?:\.\d+)?\s*[sS]"
    r")\b"
)

_SOUND_SIGNAL_RE = re.compile(
    r"\b(?:"
    r"Marine\s+Radio\s+Activated\s+Sound\s+Signal(?:\s*\(MRASS\))?"
    r"|MRASS\s+Sound\s+Signal"
    r"|MRASS"
    r"|Sound\s+Signal"
    r"|Fog\s+Signal"
    r")\b(?:\s*\([^)]+\))?",
    re.IGNORECASE,
)

_VHF_CLAUSE_RE = re.compile(
    r"\bVHF(?:-FM)?\s*(?:Marine\s+)?(?:Channels?|Ch\.?|CH|Chan\.?)?\s*[-:]?\s*([0-9A-Za-z]{1,4}(?:\s*(?:,|and|&|/)\s*[0-9A-Za-z]{1,4})*)",
    re.IGNORECASE,
)

_MULTILINE_LOCATION_RE = re.compile(
    r"\bLocation:[ \t]*(?:\r?\n[ \t]*(?!\b(?:From|To|Aid\s+Name|LLNR|Action)\s*:))?[^\r\n;]*",
    re.IGNORECASE,
)

_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:"
    r"ATON\s*/\s*ATON\s+Changes\b|"
    r"General\s*/\s*Miscellaneous\b|"
    r"General\s*/\s*MISC\b|"
    r"From:\s*\d{4}-\d{2}-\d{2}(?:\s+To:\s*\d{4}-\d{2}-\d{2})?|"
    r"From:\s*.*?(?=\b(?:To|Location|Aid\s+Name|LLNR|Action)\s*:|$)|"
    r"Location:\s*.*?(?=\b(?:From|To|Aid\s+Name|LLNR|Action)\s*:|$)|"
    r"Aid\s+Name:\s*.*?(?=\b(?:From|To|Location|LLNR|Action)\s*:|$)|"
    r"LLNR:\s*(?:Not\s+Provided|\d+(?:\.\d+)?(?:\s*\([^)]+\))?)"
    r")\s*",
    re.IGNORECASE,
)


def _clean_str(val) -> str | None:
    if val is None or pd.isna(val):
        return None
    s = str(val).strip()
    return s if s and s.upper() != "N/A" else None


def parse_lnm_aid_category(val) -> str | None:
    raw = _clean_str(val)
    if not raw:
        return None
    return LL_DESCRIPTION_TYPE_MAP.get(raw.upper(), raw)


def parse_aid_authority(val) -> str | None:
    raw = _clean_str(val)
    if not raw:
        return None
    return LNM_AID_TYPE_MAP.get(raw.upper(), raw)


def _parse_atu_int(val) -> int | None:
    raw = _clean_str(val)
    if not raw:
        return None
    upper = raw.upper()
    if upper.startswith("D") and upper[1:].isdigit():
        num = int(upper[1:])
        return num if num > 0 else None
    try:
        num = int(float(raw))
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def parse_district_code(val) -> str | None:
    num = _parse_atu_int(val)
    return f"D{num:02d}" if num is not None else None


def parse_district_name(val) -> str | None:
    num = _parse_atu_int(val)
    if num is None:
        return None
    return USCG_DISTRICT_MAP.get(num, f"District {num}")


def translate_atonis_status(raw: str | None) -> str | None:
    cleaned = _clean_str(raw)
    if not cleaned:
        return None
    parts: list[str] = []
    for token in cleaned.split("/"):
        t = token.strip()
        if not t:
            continue
        mapped = ATONIS_STATUS_MAP.get(t.upper())
        parts.append(mapped if mapped else t.title())
    return " / ".join(parts) if parts else None


def parse_effective_window(desc: str | None) -> str | None:
    if not desc:
        return None
    m = _EFFECTIVE_WINDOW_RE.search(desc)
    if not m:
        return None
    start, end = m.groups()
    return f"{start} to {end}" if end else f"From {start}"


def parse_signal_summary(desc: str | None) -> str | None:
    if not desc:
        return None
    matches: list[tuple[int, str]] = []
    for pattern in (_LIGHT_SIGNAL_RE, _SOUND_SIGNAL_RE):
        for m in pattern.finditer(desc):
            token = re.sub(r"\s+", " ", m.group(0)).strip()
            matches.append((m.start(), token))

    if not matches:
        return None

    matches.sort(key=lambda item: item[0])
    lower_tokens = [tok.casefold() for _, tok in matches]

    unique: list[str] = []
    seen: set[str] = set()
    for idx, (_, token) in enumerate(matches):
        low = lower_tokens[idx]
        if low in seen:
            continue
        if any(j != idx and low != other and low in other for j, other in enumerate(lower_tokens)):
            continue
        seen.add(low)
        unique.append(token)
    return "; ".join(unique)


def parse_vhf_channels(desc: str | None) -> str | None:
    if not desc:
        return None
    channels: list[str] = []
    seen: set[str] = set()
    for m in _VHF_CLAUSE_RE.finditer(desc):
        for tok in re.split(r"\s*(?:,|and|&|/)\s*", m.group(1)):
            ch = tok.strip().upper()
            if ch and any(c.isdigit() for c in ch) and ch not in seen:
                seen.add(ch)
                channels.append(ch)
    return f"Ch {', '.join(channels)}" if channels else None


def parse_summary_clean(desc: str | None) -> str | None:
    if not desc:
        return None
    normalized = html.unescape(html.unescape(re.sub(r"<br\s*/?>", "\n", desc, flags=re.IGNORECASE)))
    normalized = _MULTILINE_LOCATION_RE.sub("", normalized)
    segments = re.split(r"\r?\n|;", normalized)

    cleaned_segments: list[str] = []
    for seg in segments:
        s = seg.strip()
        while s:
            updated = _BOILERPLATE_PREFIX_RE.sub("", s).strip(" \t:,-")
            if updated == s:
                break
            s = updated
        if s:
            s = re.sub(r"\s+", " ", s).strip()
            if s:
                cleaned_segments.append(s)

    if not cleaned_segments:
        return None
    return "; ".join(cleaned_segments)
