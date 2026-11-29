"""Code module: generate, normalise, validate structure codes.

Ported from fixtures/build_fixtures.py reference implementation.
Both console (TS) and API (Python) must pass fixtures/codes/vectors.json.
"""
import random
import uuid
from typing import Optional, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.models import Structure, StructureStatus, RetiredCode, DuplicateCandidate


# Crockford base32 alphabet (no I, L, O, U)
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
N = len(ALPHABET)
VAL = {c: i for i, c in enumerate(ALPHABET)}

PHONETIC = {
    **dict(zip("0123456789", ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"])),
    "A": "Alfa", "B": "Bravo", "C": "Charlie", "D": "Delta", "E": "Echo", "F": "Foxtrot", "G": "Golf",
    "H": "Hotel", "J": "Juliett", "K": "Kilo", "M": "Mike", "N": "November", "P": "Papa", "Q": "Quebec",
    "R": "Romeo", "S": "Sierra", "T": "Tango", "V": "Victor", "W": "Whiskey", "X": "X-ray", "Y": "Yankee",
    "Z": "Zulu",
}


def check_char(payload: str) -> str:
    """Luhn mod 32 over prefix+body (6 chars)."""
    factor, total = 2, 0
    for ch in reversed(payload):
        addend = factor * VAL[ch]
        factor = 1 if factor == 2 else 2
        total += addend // N + addend % N
    return ALPHABET[(N - total % N) % N]


def is_valid_compact(compact: str) -> bool:
    """Verify Luhn mod 32 check character."""
    factor, total = 1, 0
    for ch in reversed(compact):
        addend = factor * VAL[ch]
        factor = 1 if factor == 2 else 2
        total += addend // N + addend % N
    return total % N == 0


def normalize_code(raw: str) -> Tuple[Optional[str], Optional[int], Optional[str]]:
    """
    Normalize a code input.
    Returns (canonical_code, unit_or_None, error_or_None).
    """
    code_part, _, unit_part = raw.partition("/")
    s = "".join(ch for ch in code_part.upper() if ch not in " -\t")
    s = s.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(s) != 7 or any(ch not in VAL for ch in s):
        return None, None, "CODE_FORMAT_INVALID"
    unit = None
    if unit_part.strip():
        u = unit_part.strip()
        if not u.isdigit() or not 1 <= int(u) <= 999:
            return None, None, "CODE_FORMAT_INVALID"
        unit = int(u)
    if not is_valid_compact(s):
        return None, None, "CODE_CHECKSUM_INVALID"
    return f"{s[:2]}-{s[2:6]}-{s[6]}", unit, None


def spoken_form(code: str, unit: Optional[int] = None) -> str:
    """Generate spoken form of code."""
    groups = code.split("-")
    out = ", ".join(" ".join(PHONETIC[c] for c in g) for g in groups)
    if unit is not None:
        out += ", unit " + " ".join(PHONETIC[c] for c in str(unit))
    return out


def generate_code(prefix: str, rng: Optional[random.Random] = None) -> str:
    """Generate a random code with valid check character."""
    if rng is None:
        rng = random.SystemRandom()
    body = "".join(rng.choice(ALPHABET) for _ in range(4))
    return f"{prefix}-{body}-{check_char(prefix + body)}"


async def issue_code(
    db: AsyncSession,
    prefix: str,
    structure_id: uuid.UUID,
    rng: Optional[random.Random] = None,
    max_attempts: int = 10,
) -> str:
    """
    Issue a unique code for a structure.
    Retries on collision with issued or retired codes (ID-08).
    """
    if rng is None:
        rng = random.SystemRandom()

    for attempt in range(max_attempts):
        code = generate_code(prefix, rng)

        # Check if code already exists in structures table
        existing = await db.execute(select(Structure).where(Structure.code == code))
        if existing.scalar_one_or_none():
            continue

        # Check retired codes table
        retired = await db.execute(select(RetiredCode).where(RetiredCode.code == code))
        if retired.scalar_one_or_none():
            continue

        # Code is unique - assign it
        return code

    raise RuntimeError(f"Failed to generate unique code after {max_attempts} attempts")


async def retire_code(
    db: AsyncSession,
    code: str,
    reason: str,
    replacement_code: Optional[str] = None,
    structure_id: Optional[uuid.UUID] = None,
) -> RetiredCode:
    """Retire a code with reason and optional replacement."""
    retired = RetiredCode(
        code=code,
        structure_id=structure_id,
        reason=reason,
        replacement_code=replacement_code,
    )
    db.add(retired)
    await db.flush()
    return retired


def code_card_data(code: str, unit: Optional[int] = None) -> dict:
    """Generate data for code card display/printing."""
    normalized, unit_from_code, error = normalize_code(code)
    if error:
        raise ValueError(f"Invalid code: {error}")

    final_unit = unit or unit_from_code
    return {
        "code": normalized,
        "spoken": spoken_form(normalized, final_unit),
        "qrData": f"doorstep://code/{normalized}" + (f"/{final_unit}" if final_unit else ""),
        "unit": final_unit,
    }


# Duplicate detection signals
DUPLICATE_PROXIMITY_THRESHOLD_M = 5.0  # meters
DUPLICATE_FOOTPRINT_OVERLAP_THRESHOLD = 0.3  # IoU ratio


async def detect_duplicates(
    db: AsyncSession,
    new_structure: Structure,
) -> list[dict]:
    """
    Detect duplicate signals for a newly synced structure.
    Returns list of signals (proximity, footprint_overlap, same_candidate).
    """
    signals = []

    # Get confirmed structures in same zone
    result = await db.execute(
        select(Structure).where(
            Structure.zone_id == new_structure.zone_id,
            Structure.status == StructureStatus.confirmed,
        )
    )
    confirmed = result.scalars().all()

    for existing in confirmed:
        # Proximity check (centroid distance)
        new_centroid = new_structure.centroid
        existing_centroid = existing.centroid

        # Simple haversine distance calculation
        distance = haversine_distance(
            new_centroid["coordinates"][1], new_centroid["coordinates"][0],
            existing_centroid["coordinates"][1], existing_centroid["coordinates"][0],
        )

        if distance <= DUPLICATE_PROXIMITY_THRESHOLD_M:
            signals.append({
                "kind": "proximity",
                "value": round(distance, 1),
                "unit": "m",
                "structureId": str(existing.id),
            })

        # Footprint overlap check (simplified - using bbox intersection)
        overlap = footprint_overlap_ratio(new_structure.footprint, existing.footprint)
        if overlap >= DUPLICATE_FOOTPRINT_OVERLAP_THRESHOLD:
            signals.append({
                "kind": "footprint_overlap",
                "value": round(overlap, 2),
                "unit": "ratio",
                "structureId": str(existing.id),
            })

    # Check if same bootstrap candidate was chosen by another mapper
    if new_structure.source == "bootstrap":
        # This would be handled by the candidate selection logic
        pass

    return signals


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate distance in meters between two lat/lon points."""
    from math import radians, sin, cos, sqrt, atan2

    R = 6371000  # Earth radius in meters
    phi1, phi2 = radians(lat1), radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)

    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    return 2 * R * atan2(sqrt(a), sqrt(1 - a))


def footprint_overlap_ratio(footprint1: dict, footprint2: dict) -> float:
    """Calculate IoU ratio of two polygon footprints (simplified using bbox)."""
    # Simplified: use bounding box intersection over union
    def get_bbox(geom):
        coords = geom["coordinates"][0]
        lons = [c[0] for c in coords]
        lats = [c[1] for c in coords]
        return min(lons), min(lats), max(lons), max(lats)

    minx1, miny1, maxx1, maxy1 = get_bbox(footprint1)
    minx2, miny2, maxx2, maxy2 = get_bbox(footprint2)

    # Intersection
    ix_min = max(minx1, minx2)
    iy_min = max(miny1, miny2)
    ix_max = min(maxx1, maxx2)
    iy_max = min(maxy1, maxy2)

    if ix_max <= ix_min or iy_max <= iy_min:
        return 0.0

    intersection = (ix_max - ix_min) * (iy_max - iy_min)
    area1 = (maxx1 - minx1) * (maxy1 - miny1)
    area2 = (maxx2 - minx2) * (maxy2 - miny2)
    union = area1 + area2 - intersection

    return intersection / union if union > 0 else 0.0


async def create_duplicate_candidate(
    db: AsyncSession,
    structure_a_id: uuid.UUID,
    structure_b_id: uuid.UUID,
    signals: list[dict],
) -> Optional[uuid.UUID]:
    """Create a duplicate candidate record if not already exists."""
    # Check if already exists (either order)
    existing = await db.execute(
        select(DuplicateCandidate).where(
            ((DuplicateCandidate.structure_a_id == structure_a_id) &
             (DuplicateCandidate.structure_b_id == structure_b_id)) |
            ((DuplicateCandidate.structure_a_id == structure_b_id) &
             (DuplicateCandidate.structure_b_id == structure_a_id))
        )
    )
    if existing.scalar_one_or_none():
        return None

    # Ensure structure_a_id < structure_b_id for consistency
    a_id, b_id = sorted([structure_a_id, structure_b_id])

    candidate = DuplicateCandidate(
        structure_a_id=a_id,
        structure_b_id=b_id,
        signals=signals,
    )
    db.add(candidate)
    await db.flush()
    return candidate.id