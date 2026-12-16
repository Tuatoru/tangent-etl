import re
import pandas as pd

LL_DESCRIPTION_TYPE_MAP = {
    # Buoys
    "LB": "Buoy",
    "ULB": "Buoy",
    "LLB": "Buoy",
    "LNB": "Buoy",
    "BBL": "Buoy",
    "LTMA": "Buoy",
    # Lights
    "LT": "Light",
    "DLT": "Light",
    "ART": "Light",
    # Ranges
    "RNG": "Range",
    "RF": "Range",
    "RR": "Range",
    "RFDB": "Range",
    "RRDB": "Range",
    # Daybeacons
    "DBN": "Daybeacon",
    # Sound & Electronic / Virtual Signals
    "FOG": "FogSignal",
    "FS": "FogSignal",
    "SSIG": "FogSignal",
    "RACN": "RadarBeacon",
    "RACON": "RadarBeacon",
    "VAIS": "VirtualAIS",
}

LL_COLOR_MAP = {
    "W": "White",
    "R": "Red",
    "G": "Green",
    "Y": "Yellow",
    "B": "Black",
    "BK": "Black",
    "BU": "Blue",
    "O": "Orange",
    "OR": "Orange",
    "AM": "Amber",
    "GY": "Grey",
    "GRAY": "Grey",
    "GREY": "Grey",
    "BN": "Brown",
}

LL_AID_SUBTYPE_MAP = {
    "FL": "FloatingBuoy",
    "FX": "FixedBeacon",
}

LL_SOUND_MAP = {
    "BELL": "Bell",
    "HORN": "Horn",
    "WHIS": "Whistle",
    "GONG": "Gong",
    "SIREN": "Siren",
    "DIA": "Diaphone",
}

LL_STRUCTURE_MAP = {
    # Skeleton Towers, Tubular Towers, AGA & Texas Towers
    "ST": "Skeleton tower",
    "ST-W": "Skeleton tower (white)",
    "ST-R": "Skeleton tower (red)",
    "ST-G": "Skeleton tower (green)",
    "ST-S": "Skeleton tower (steel/silver)",
    "TRIANGLETOW-ST": "Triangular steel skeleton tower",
    "TRIANGLETOW-WD": "Triangular wood skeleton tower",
    "AGA TWR": "AGA tower",
    "TEXAS TWR": "Texas tower",
    "TBT-G": "Tubular tower (galvanized)",
    "TBT-F": "Tubular tower (fiberglass)",
    "TWR": "Tower",
    "TOWER": "Tower",
    # Lighthouses & Buildings
    "LT HOUSE": "Lighthouse",
    "LT HOUSE RE": "Lighthouse (red)",
    "LT HOUSE CG": "Lighthouse (Coast Guard)",
    "SCREWPILE": "Screw-pile lighthouse",
    "BUILDING": "Building",
    # Single Piles & Monopiles
    "PILE": "Pile",
    "SL": "Single pile",
    "SP": "Single pile",
    "SPS": "Single pile steel",
    "SPS-C": "Single pile steel (concrete-filled)",
    "SPW": "Single pile wood",
    "SPC": "Single pile concrete",
    "SPO": "Single pile (other)",
    "CTPS": "Cylindrical tapered pile steel",
    "MONOPOLE": "Monopile",
    "MONO-ICERES": "Monopile (ice-resistant)",
    "MONO-NONICERES": "Monopile (non-ice-resistant)",
    "ICERES": "Ice-resistant structure",
    # Multiple Piles (numbered variants like MPS5, MPW3, MPW4 handled in parse_ll_structure)
    "MPS": "Multiple pile steel",
    "MPW": "Multiple pile wood",
    "MPW-S": "Multiple pile wood (sheathed)",
    "MPC": "Multiple pile concrete",
    "MPO": "Multiple pile (other)",
    # Beacons, Spindles, Poles & Natural Marks
    "BUOYANT BEACON": "Buoyant beacon",
    "SPINDLE": "Spindle",
    "NAVAID POLE": "Navaid pole",
    "POLE": "Pole",
    "PVC-PT": "PVC post",
    "RSS": "Rigid steel structure",
    "DOLPHIN": "Dolphin",
    "CAISSON": "Caisson",
    "CRIB": "Crib",
    "BRIDGE": "Bridge",
    "PIPE": "Pipe",
    "MAST": "Mast",
    "TREE": "Tree",
    # Buoy Hulls
    "CYLINDRICAL": "Can (cylindrical)",
    "CAN": "Can (cylindrical)",
    "CONICAL": "Conical (nun)",
    "NUN": "Conical (nun)",
    "SPHERICAL": "Spherical buoy",
    "PILLAR": "Pillar buoy",
    "SPAR": "Spar buoy",
    "ICE": "Ice buoy",
    # Legacy USCG ATONIS / Dayboard Codes
    "TR": "Triangular red dayboard",
    "SG": "Square green dayboard",
    "JRIRS": "Junction red dayboard structure",
    "OTHER": "Other",
}

_COLOR_TOKEN_RE = re.compile(r"GRAY|GREY|BU|GY|AM|BK|OR|BN|W|R|G|Y|B|O")
_MULTI_PILE_RE = re.compile(r"^(MPS|MPW|MPC|MPO)(\d+)$")


def parse_ll_colors(val) -> list[str]:
    if val is None or pd.isna(val):
        return []
    raw = str(val).strip().upper()
    if raw in ("", "N/A"):
        return []
    tokens = _COLOR_TOKEN_RE.findall(raw)
    return [LL_COLOR_MAP[t] for t in tokens] if tokens else [raw]


def parse_ll_structure(val) -> str | None:
    if val is None or pd.isna(val):
        return None
    raw = str(val).strip().upper()
    if raw in ("", "N/A"):
        return None
    if raw in LL_STRUCTURE_MAP:
        return LL_STRUCTURE_MAP[raw]
    m = _MULTI_PILE_RE.match(raw)
    if m:
        base, count = m.groups()
        return f"{LL_STRUCTURE_MAP[base]} ({count}-pile)"
    return raw
