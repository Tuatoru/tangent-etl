# converters/s-57/layers/_s57_codes.py
import numpy as np
import pandas as pd

# --- Shared Visual & Status Attributes ---

COLOUR_MAP = {
    "1": "White",
    "2": "Black",
    "3": "Red",
    "4": "Green",
    "5": "Blue",
    "6": "Yellow",
    "7": "Grey",
    "8": "Brown",
    "9": "Amber",
    "10": "Violet",
    "11": "Orange",
    "12": "Magenta",
    "13": "Pink",
}

COLOUR_ABBR = {
    "1": "W",
    "3": "R",
    "4": "G",
    "5": "Bu",
    "6": "Y",
    "9": "Am",
    "11": "Or",
}

COLPAT_MAP = {
    "1": "Horizontal stripes",
    "2": "Vertical stripes",
    "3": "Diagonal stripes",
    "4": "Squared",
    "5": "Stripes (direction unknown)",
    "6": "Border stripe",
}

NATCON_MAP = {
    "1": "Masonry",
    "2": "Concreted",
    "3": "Loose boulders",
    "4": "Hard surfaced",
    "5": "Unsurfaced",
    "6": "Wooden",
    "7": "Metal",
    "8": "Glass reinforced plastic (GRP)",
    "9": "Painted",
}

CONDTN_MAP = {
    "1": "Under construction",
    "2": "Ruined",
    "3": "Under reclamation",
    "4": "Wingless",
    "5": "Planned construction",
}

STATUS_MAP = {
    "1": "Permanent",
    "2": "Occasional",
    "3": "Recommended",
    "4": "Not in use",
    "5": "Periodic/intermittent",
    "6": "Reserved",
    "7": "Temporary",
    "8": "Private",
    "9": "Mandatory",
    "11": "Extinguished",
    "12": "Illuminated",
    "13": "Historic",
    "14": "Public",
    "15": "Synchronized",
    "16": "Watched",
    "17": "Un-watched",
    "18": "Existence doubtful",
}

MARSYS_MAP = {
    "1": "IALA A",
    "2": "IALA B",
    "9": "No system",
    "10": "Other system",
    "11": "CEVNI",
}

# --- Beacon, Buoy & Daymark Attributes ---

BCNSHP_MAP = {
    "1": "Stake, pole, perch, post",
    "2": "Withy",
    "3": "Beacon tower",
    "4": "Lattice beacon",
    "5": "Pile beacon",
    "6": "Cairn",
    "7": "Buoyant beacon",
}

BOYSHP_MAP = {
    "1": "Conical (nun, ogival)",
    "2": "Can (cylindrical)",
    "3": "Spherical",
    "4": "Pillar",
    "5": "Spar (spindle)",
    "6": "Barrel (tun)",
    "7": "Super-buoy",
    "8": "Ice buoy",
}

TOPSHP_MAP = {
    "1": "Cone, point up",
    "2": "Cone, point down",
    "3": "Sphere",
    "4": "2 spheres",
    "5": "Cylinder (can)",
    "6": "Board",
    "7": "X-shape (St. Andrew's cross)",
    "8": "Upright cross (St. George's cross)",
    "9": "Cube, point up",
    "10": "2 cones, point to point",
    "11": "2 cones, base to base",
    "12": "Rhombus (diamond)",
    "13": "2 cones (points upward)",
    "14": "2 cones (points downward)",
    "15": "Besom, point up",
    "16": "Besom, point down",
    "17": "Flag",
    "18": "Sphere over rhombus",
    "19": "Square",
    "20": "Rectangle, horizontal",
    "21": "Rectangle, vertical",
    "22": "Trapezium, up",
    "23": "Trapezium, down",
    "24": "Triangle, point up",
    "25": "Triangle, point down",
    "26": "Circle",
    "27": "Two upright crosses",
    "28": "T-shape",
    "29": "Triangle pointing up over a circle",
    "30": "Upright cross over a circle",
    "31": "Rhombus over a circle",
    "32": "Circle over a triangle pointing up",
    "33": "Other shape",
}

CATLAM_MAP = {
    "1": "Port-hand lateral mark",
    "2": "Starboard-hand lateral mark",
    "3": "Preferred channel to starboard lateral mark",
    "4": "Preferred channel to port lateral mark",
}

CATCAM_MAP = {
    "1": "North cardinal mark",
    "2": "East cardinal mark",
    "3": "South cardinal mark",
    "4": "West cardinal mark",
}

CATSPM_MAP = {
    "1": "Firing danger area mark",
    "2": "Target mark",
    "3": "Marker ship mark",
    "4": "Degaussing range mark",
    "5": "Barge mark",
    "6": "Cable mark",
    "7": "Spoil ground mark",
    "8": "Outfall mark",
    "9": "ODAS (Ocean Data Acquisition System)",
    "10": "Recording mark",
    "11": "Seaplane anchorage mark",
    "12": "Recreation zone mark",
    "13": "Private mark",
    "14": "Mooring mark",
    "15": "LANBY (Large Automatic Navigational Buoy)",
    "16": "Leading mark",
    "17": "Measured distance mark",
    "18": "Notice mark",
    "19": "TSS mark (Traffic Separation Scheme)",
    "20": "Anchoring prohibited mark",
    "21": "Berthing prohibited mark",
    "22": "Overtaking prohibited mark",
    "23": "Two-way traffic prohibited mark",
    "24": "Reduced wake mark",
    "25": "Speed limit mark",
    "26": "Stop mark",
    "27": "General warning mark",
    "28": "Sound ship's siren mark",
    "29": "Restricted vertical clearance mark",
    "30": "Maximum vessel's draught mark",
    "31": "Restricted horizontal clearance mark",
    "32": "Strong current warning mark",
    "33": "Berthing permitted mark",
    "34": "Overhead power cable mark",
    "35": "Channel edge gradient mark",
    "36": "Telephone mark",
    "37": "Ferry crossing mark",
    "39": "Pipeline mark",
    "40": "Anchorage mark",
    "41": "Clearing mark",
    "42": "Control mark",
    "43": "Diving mark",
    "44": "Refuge beacon",
    "45": "Foul ground mark",
    "46": "Yachting mark",
    "47": "Heliport mark",
    "48": "GPS mark",
    "49": "Seaplane landing mark",
    "50": "Entry prohibited mark",
    "51": "Work in progress mark",
    "52": "Mark with unknown purpose",
    "53": "Wellhead mark",
    "54": "Channel separation mark",
    "55": "Marine farm mark",
    "56": "Artificial reef mark",
}

# --- Light Attributes ---

LITCHR_MAP = {
    "1": "Fixed",
    "2": "Flashing",
    "3": "Long-flashing",
    "4": "Quick-flashing",
    "5": "Very quick-flashing",
    "6": "Ultra quick-flashing",
    "7": "Isophased",
    "8": "Occulting",
    "9": "Interrupted quick-flashing",
    "10": "Interrupted very quick-flashing",
    "11": "Interrupted ultra quick-flashing",
    "12": "Morse",
    "13": "Fixed/flash",
    "14": "Flash/long-flash",
    "15": "Occulting/flash",
    "16": "Fixed/long-flash",
    "17": "Occulting alternating",
    "18": "Long-flash alternating",
    "19": "Flash alternating",
    "20": "Group alternating",
    "25": "Quick-flash plus long-flash",
    "26": "Very quick-flash plus long-flash",
    "27": "Ultra quick-flash plus long-flash",
    "28": "Alternating",
    "29": "Fixed and alternating flashing",
}

LITCHR_ABBR = {
    "1": "F",
    "2": "Fl",
    "3": "LFl",
    "4": "Q",
    "5": "VQ",
    "6": "UQ",
    "7": "Iso",
    "8": "Oc",
    "9": "IQ",
    "10": "IVQ",
    "11": "IUQ",
    "12": "Mo",
    "13": "FFl",
    "14": "FlLFl",
    "15": "OcFl",
    "16": "FLFl",
    "28": "Al",
}

CATLIT_MAP = {
    "1": "Directional function",
    "2": "Rear/upper light",
    "3": "Front/lower light",
    "4": "Leading light",
    "5": "Aero light",
    "6": "Air obstruction light",
    "7": "Fog detector light",
    "8": "Flood light",
    "9": "Strip light",
    "10": "Subsidiary light",
    "11": "Spotlight",
    "12": "Front",
    "13": "Rear",
    "14": "Lower",
    "15": "Upper",
    "16": "Moire effect",
    "17": "Emergency",
    "18": "Bearing light",
    "19": "Horizontally disposed",
    "20": "Vertically disposed",
}

EXCLIT_MAP = {
    "1": "Light shown without change of character",
    "2": "Daytime light",
    "3": "Fog light",
    "4": "Night light",
}

LITVIS_MAP = {
    "1": "High intensity",
    "2": "Low intensity",
    "3": "Faint",
    "4": "Intensified",
    "5": "Unintensified",
    "6": "Visibility deliberately restricted",
    "7": "Obscured",
    "8": "Partially obscured",
    "9": "Visible in line of range",
}


CATBRG_MAP = {
    "1": "Fixed bridge",
    "2": "Opening bridge",
    "3": "Swing bridge",
    "4": "Lifting bridge",
    "5": "Bascule bridge",
    "6": "Pontoon bridge",
    "7": "Drawbridge",
    "8": "Transporter bridge",
    "9": "Footbridge",
    "10": "Viaduct",
    "11": "Aqueduct",
    "12": "Suspension bridge",
}

# Add to converters/s-57/layers/_s57_codes.py

# --- Submerged Hazard Attributes (WRECKS, OBSTRN, UWTROC) ---

WATLEV_MAP = {
    "1": "Partly submerged at high water",
    "2": "Always dry",
    "3": "Always under water/submerged",
    "4": "Covers and uncovers",
    "5": "Awash",
    "6": "Subject to inundation or flooding",
    "7": "Floating",
}

CATWRK_MAP = {
    "1": "Non-dangerous wreck",
    "2": "Dangerous wreck",
    "3": "Distributed remains of wreck",
    "4": "Wreck showing mast/masts",
    "5": "Wreck showing any portion of hull or superstructure",
}

CATOBS_MAP = {
    "1": "Snag/stump",
    "2": "Wellhead",
    "3": "Diffuser",
    "4": "Crib",
    "5": "Fish haven",
    "6": "Foul area",
    "7": "Foul ground",
    "8": "Ice boom",
    "9": "Ground tackle",
    "10": "Boom",
}

QUASOU_MAP = {
    "1": "Depth known",
    "2": "Depth or least depth unknown",
    "3": "Doubtful sounding",
    "4": "Unreliable sounding",
    "5": "No bottom found at value shown",
    "6": "Least depth known",
    "7": "Least depth unknown, safe clearance at value shown",
    "8": "Value reported (not surveyed)",
    "9": "Value reported (not confirmed)",
    "10": "Maintained depth",
    "11": "Not regularly maintained",
}

TECSOU_MAP = {
    "1": "Found by echo-sounder",
    "2": "Found by side scan sonar",
    "3": "Found by multi-beam",
    "4": "Found by diver",
    "5": "Found by lead-line",
    "6": "Swept by wire-drag",
    "7": "Found by laser",
    "8": "Swept by vertical acoustic system",
    "9": "Found by electromagnetic sensor",
    "10": "Photogrammetry",
    "11": "Satellite imagery",
    "12": "Found by levelling",
    "13": "Swept by side-scan sonar",
    "14": "Computer generated",
}

# Sound signals
CATFOG_MAP = {
    "1": "Explosive",
    "2": "Diaphone",
    "3": "Siren",
    "4": "Nautophone",
    "5": "Reed",
    "6": "Tyfon",
    "7": "Bell",
    "8": "Whistle",
    "9": "Gong",
    "10": "Horn",
}


EXPSOU_MAP = {
    "1": "Within the range of depth of the surrounding depth area",
    "2": "Shoaler than the range of depth of the surrounding depth area",
    "3": "Deeper than the range of depth of the surrounding depth area",
}


# --- Shared Token & Translation Helpers ---

def extract_tokens(val) -> list[str]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return []
    if isinstance(val, (list, tuple, set, np.ndarray)):
        return [str(x).strip() for x in val if pd.notna(x) and str(x).strip()]
    s = str(val).strip()
    if ":" in s and s.startswith("(") and s.endswith(")"):
        s = s.split(":", 1)[-1][:-1]
    return [t.strip() for t in s.split(",") if t.strip()]


def translate_codes(series: pd.Series, mapping: dict[str, str]) -> pd.Series:
    return series.apply(
        lambda v: ", ".join(mapping.get(t, t) for t in extract_tokens(v)) or None
    )


def translate_color_list(series: pd.Series) -> pd.Series:
    return series.apply(
        lambda v: [COLOUR_MAP.get(t, t) for t in extract_tokens(v)]
    )


def get_col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name] if name in df.columns else pd.Series([None] * len(df), index=df.index)
