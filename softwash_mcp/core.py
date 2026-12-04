"""Soft wash math, ported from the SoftWash Pro app (softwash-calc-app, lib/feature/chem.dart, ratio.dart, drum.dart,
job.dart and units.dart at origin/main 16bc334).

All math runs in US units, as in the app: US gallons, US fl oz, ft², ft. Strengths are the % on the jug, sold as trade
percent (grams of available chlorine per 100 mL), for which mixing by volume is exact (C1·V1 = C2·V2). Pure functions,
no I/O.
"""
import math
import re
from dataclasses import dataclass, field

OZ_PER_GALLON = 128.0
L_PER_GAL = 3.785411784  # US gallon → L
M2_PER_FT2 = 0.09290304  # ft² → m²
ML_PER_OZ = 29.5735295625  # US fl oz → mL
ML_PER_L_PER_OZ_PER_GAL = ML_PER_OZ / L_PER_GAL  # 1 oz/gal = 7.8125 mL/L exactly
M_PER_FT = 0.3048

# ---- Dilution (Chem) ----


def sh_gallons(total_gal: float, target_pct: float, sh_pct: float) -> float:
    """C1·V1 = C2·V2: gallons of SH at sh_pct that make total_gal of mix at target_pct. A target above the jug's own
    strength can't be mixed; it returns the whole tank of SH."""
    if total_gal <= 0 or target_pct <= 0 or sh_pct <= 0:
        return 0.0
    return total_gal * min(target_pct, sh_pct) / sh_pct


def strength(sh_gal: float, sh_pct: float, total_gal: float) -> float:
    """Strength of a tank holding sh_gal of SH at sh_pct in total_gal of mix."""
    if total_gal <= 0 or sh_gal <= 0 or sh_pct <= 0:
        return 0.0
    return sh_pct * min(sh_gal, total_gal) / total_gal


@dataclass
class Batch:
    total_gal: float
    sh_gal: float
    surfactant_oz: float
    water_gal: float
    too_strong: bool


def batch(total_gal: float, target_pct: float, sh_pct: float, surfactant_oz_per_gal: float = 0) -> Batch:
    """A full tank recipe: SH, surfactant and water that add up to total_gal."""
    sh = sh_gallons(total_gal, target_pct, sh_pct)
    surf_oz = max(0.0, total_gal * surfactant_oz_per_gal)
    water = total_gal - sh - surf_oz / OZ_PER_GALLON
    return Batch(total_gal=max(0.0, total_gal), sh_gal=sh, surfactant_oz=surf_oz, water_gal=max(0.0, water),
                 too_strong=target_pct > sh_pct > 0)


@dataclass
class TopUp:
    sh_gal: float
    water_gal: float
    surfactant_oz: float
    result_pct: float
    already_stronger: bool = False
    too_weak: bool = False

    @property
    def is_nothing(self) -> bool:
        return self.sh_gal == 0 and self.water_gal == 0 and self.surfactant_oz == 0


def top_up(have_gal: float, have_pct: float, total_gal: float, target_pct: float, sh_pct: float,
           surfactant_oz_per_gal: float = 0) -> TopUp:
    """Topping up a tank that still holds have_gal at have_pct to total_gal at target_pct: SH and water to add, and
    surfactant for the new part only. SH = (total × target − leftover × its %) ÷ SH strength; water fills the rest."""
    room = total_gal - max(0.0, have_gal)
    if total_gal <= 0 or target_pct <= 0 or sh_pct <= 0 or room <= 0:
        return TopUp(0, 0, 0, 0)
    in_tank = max(0.0, have_gal) * max(0.0, have_pct)
    sh = (total_gal * target_pct - in_tank) / sh_pct
    surf_oz = max(0.0, room * surfactant_oz_per_gal)
    if sh < 0:  # stronger than the target already: water alone is the best it gets
        return TopUp(0, max(0.0, room - surf_oz / OZ_PER_GALLON), surf_oz, in_tank / total_gal, already_stronger=True)
    water = room - sh - surf_oz / OZ_PER_GALLON
    if water < -1e-9:  # even the room filled with straight SH won't reach the target
        return TopUp(room, 0, 0, (in_tank + room * sh_pct) / total_gal, too_weak=True)
    return TopUp(sh, max(0.0, water), surf_oz, target_pct)


# ---- Downstream injector / proportioner ----


def surface_strength(bucket_pct: float, water_parts: float) -> float:
    """1 part chemical to water_parts of water: the surface gets bucket % ÷ (1 + water parts)."""
    if bucket_pct <= 0 or water_parts < 0:
        return 0.0
    return bucket_pct / (1 + water_parts)


def bucket_strength_for(target_pct: float, water_parts: float) -> float:
    if target_pct <= 0 or water_parts < 0:
        return 0.0
    return target_pct * (1 + water_parts)


def max_water_parts(target_pct: float, sh_pct: float) -> float:
    """The leanest draw (most water parts) that still reaches target_pct from straight SH."""
    if target_pct <= 0 or sh_pct <= 0:
        return 0.0
    return max(0.0, sh_pct / target_pct - 1)


def measured_water_parts(water_gal: float, chemical_gal: float) -> float:
    """Bucket test: machine output (gpm × minutes) ÷ chemical pulled from the bucket."""
    if water_gal <= 0 or chemical_gal <= 0:
        return 0.0
    return water_gal / chemical_gal


def mix_gallons(sqft: float, sqft_per_gal: float) -> float:
    return 0.0 if sqft <= 0 or sqft_per_gal <= 0 else sqft / sqft_per_gal


def pitch_factor(rise: float) -> float:
    """Slope factor for a roof pitch of rise inches per 12 of run: √(1 + (rise/12)²)."""
    return math.sqrt(1 + (max(0.0, rise) / 12) ** 2)


# ---- Ratio text (RatioText) ----

_NUM = r"(\d+(?:[.,]\d+)?)"
_SURF = re.compile(
    _NUM + r"\s*(fl\.?\s*oz|oz|ounces?|ml)\.?"
    r"(?:\s+(?:of\s+)?(?!(?:per|a|each|every)\b)[a-z\-]+)?"
    r"(?:\s*(?:per|/|a|each|every)\s*(gal\w*|g\b|tank|batch|bucket|drum|l\b|liters?|litres?))?",
    re.ASCII,
)
_RATIO = re.compile(_NUM + r"\s*(?::|/|\bto\b)\s*" + _NUM, re.ASCII)
_PCT = re.compile(_NUM + r"\s*%", re.ASCII)
_DS = re.compile(r"\b(downstream|ds|injector|inject\w*|proportioner|x-?jet|chem\s*injector)\b", re.ASCII)
_THOUSANDS = re.compile(r"^[1-9]\d{0,2},\d{3}$", re.ASCII)


def _n(s: str) -> float:
    """"2,5" is 2.5; "1,000" (a comma before exactly three digits) is a thousand."""
    return float(s.replace(",", "") if _THOUSANDS.match(s) else s.replace(",", "."))


@dataclass
class RatioText:
    text: str
    water_parts: float | None = None
    downstream: bool = False
    surf_oz: float | None = None
    surf_per_tank: bool = False
    pct: float | None = None

    @property
    def is_empty(self) -> bool:
        return self.water_parts is None and self.pct is None


def parse_ratio(text: str) -> RatioText:
    """Reads a mix as washers write it ("13:1 downstream", "4:1 + 2 oz surf", "50/50 roof", "3%"). The bigger number
    of a ratio is water; a surfactant amount without "per tank" is per gallon of mix. The patterns are fixed: the input
    is only ever matched, never compiled."""
    s = text.lower()
    surf_oz, per_tank = None, False
    m = _SURF.search(s)
    if m:
        amount = _n(m[1])
        ml = m[2] == "ml"
        per = m[3] or ""
        per_litre = per == "l" or per.startswith("lit")
        per_tank = per in ("tank", "batch", "bucket", "drum")
        surf_oz = (amount / 7.8125 if per_litre else amount / ML_PER_OZ) if ml else amount
        s = s[:m.start()] + " " + s[m.end():]
    pm = _PCT.search(s)
    pct = None if pm is None else _n(pm[1])
    if pm:
        s = s[:pm.start()] + " " + s[pm.end():]
    parts = None
    r = _RATIO.search(s)
    if r:
        a, b = _n(r[1]), _n(r[2])
        if a > 0 and b > 0:
            parts = a / b if a > b else b / a
    return RatioText(
        text=text.strip(), water_parts=parts, downstream=bool(_DS.search(s)),
        surf_oz=surf_oz if surf_oz is not None and surf_oz > 0 else None, surf_per_tank=per_tank,
        pct=pct if pct is not None and 0 < pct <= 15 else None,
    )


def ratio_parts_for(pct: float, sh_pct: float) -> float:
    """Water parts that give pct at the surface from SH at sh_pct; 0 when it needs straight SH or more."""
    return 0.0 if pct <= 0 or sh_pct <= pct else sh_pct / pct - 1


# ---- SH strength in storage (Decay) ----

REF_PCT = 12.5
HALF_LIFE_AT_25 = 180.0  # days, PHTA tech note: 12.5 % at 77 °F / 25 °C
HALF_LIFE_AT_35 = 48.0  # days, at 95 °F / 35 °C
PER_10C = HALF_LIFE_AT_25 / HALF_LIFE_AT_35  # 3.75, inside the Chlorine Institute's 3 to 4
MIN_TEMP_C = 5.0
MAX_TEMP_C = 54.0
RANGE_C = 5.0


def decay_rate(temp_c: float) -> float:
    """Second-order rate constant k (per % per day) at temp_c, clamped to the 5–54 °C the sources cover."""
    t = min(max(temp_c, MIN_TEMP_C), MAX_TEMP_C) if math.isfinite(temp_c) else 25.0
    return PER_10C ** ((t - 25) / 10) / (REF_PCT * HALF_LIFE_AT_25)


def half_life_days(start_pct: float, temp_c: float) -> float:
    return math.inf if start_pct <= 0 else 1 / (decay_rate(temp_c) * start_pct)


def strength_after(start_pct: float, days: float, temp_c: float) -> float:
    """% = start ÷ (1 + k · start · days)."""
    if start_pct <= 0:
        return 0.0
    return start_pct / (1 + decay_rate(temp_c) * start_pct * max(0.0, days))


def days_until(start_pct: float, below_pct: float, temp_c: float) -> float:
    if start_pct <= 0 or below_pct <= 0 or start_pct <= below_pct:
        return 0.0
    return (1 / below_pct - 1 / start_pct) / decay_rate(temp_c)


def round_estimate(pct: float) -> float:
    """One decimal, the most an estimate deserves; never 0, which would mix nothing."""
    return max(0.1, round(pct * 10) / 10)


# ---- Surfaces (job.dart SurfaceDefaults.shipped) and the day plan (DayPlan) ----


@dataclass(frozen=True)
class Surface:
    target_pct: float  # sodium hypochlorite at the surface, %
    coverage_sqft_per_gal: float  # ft² one gallon of applied mix covers (a starting point, see SOURCES)


SURFACES = {
    "house": Surface(1.0, 50),
    "roof": Surface(3.0, 50),
    "concrete": Surface(1.0, 100),
    "fence": Surface(0.5, 75),
    "deck": Surface(0.5, 75),
}

ROOF_WARNING = ("Shingle makers and ARMA say: low pressure only, no pressure washing: it strips granules. Check the "
                "roof maker's cleaning bulletin if the roof is under warranty.")
WOOD_WARNING = "Strong SH can fuzz and bleach wood. Test a hidden spot first and rinse well."
NEVER_MIX = ("Never mix SH with acids (rust or brick cleaners, vinegar) or ammonia. Bleach and acid release chlorine "
             "gas; bleach and ammonia release chloramine. Rinse tanks, hoses and pumps between chemicals.")
SAFETY = ("Math only, not a safety guarantee. Follow your chemical's label and SDS, test a small area first, protect "
          "plants, and never mix SH with acids or ammonia.")

SURFACE_NOTES = {
    "house": "Trade practice: about 0.7–1 % on siding (J. Racenstein recommends 1 % on most siding). A starting point.",
    "roof": "Owens Corning: 1:1 household bleach and water (about 3 %); ARMA: 1 gal bleach in 5 gal water (1 %) up to "
            "1:1 (3 %). 3 % is the top of the published range; J. Racenstein says no more than 3 % on roofs.",
    "concrete": "Trade practice: about 1 % for flatwork. A starting point.",
    "fence": "Trade practice: about 0.5 % on wood, the gentle side. The Forest Products Committee's mildew wash "
             "(1 part bleach to 3 water) is about 1.3–1.5 %; the app warns above 1 %.",
    "deck": "Trade practice: about 0.5 % on wood, the gentle side. The Forest Products Committee's mildew wash "
            "(1 part bleach to 3 water) is about 1.3–1.5 %; the app warns above 1 %.",
}


@dataclass
class DayStep:
    label: str
    mix_gal: float
    pct: float
    add_sh_gal: float = 0
    add_surf_oz: float = 0


@dataclass
class DayPlan:
    first: Batch
    first_pct: float
    steps: list = field(default_factory=list)
    too_strong: bool = False

    @property
    def total_sh_gal(self) -> float:
        return self.first.sh_gal + sum(s.add_sh_gal for s in self.steps)


def day_plan(needs: list[tuple[str, float, float]], sh_pct: float, surfactant_oz_per_gal: float = 0) -> DayPlan:
    """The day mixed once: the first tank at the weakest strength, big enough that after each surface, adding straight
    SH to what is left brings it to the next one. Working back from the last: s = T·(p − p') ÷ (S − p')."""
    lst = [n for n in needs if n[1] > 0 and n[2] > 0]
    lst = [lst[i] for i in sorted(range(len(lst)), key=lambda i: (lst[i][2], i))]  # stable, weakest first
    if not lst or sh_pct <= 0:
        return DayPlan(first=Batch(0, 0, 0, 0, False), first_pct=0, steps=[])
    too_strong = lst[-1][2] > sh_pct
    add = [0.0] * len(lst)
    need = lst[-1][1]
    for i in range(len(lst) - 1, 0, -1):
        p, before = min(lst[i][2], sh_pct), lst[i - 1][2]
        s = 0.0 if sh_pct - before <= 0 else need * max(0.0, p - before) / (sh_pct - before)
        add[i] = s
        need = lst[i - 1][1] + (need - s)
    first_pct = min(lst[0][2], sh_pct)
    return DayPlan(
        first=batch(need, first_pct, sh_pct, surfactant_oz_per_gal), first_pct=first_pct,
        steps=[DayStep(l[0], l[1], l[2], add[i], add[i] * surfactant_oz_per_gal) for i, l in enumerate(lst)],
        too_strong=too_strong,
    )
