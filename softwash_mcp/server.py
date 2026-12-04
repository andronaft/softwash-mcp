"""SoftWash Pro MCP: soft wash mix math (sodium hypochlorite dilution) as a read-only MCP server (Python MCP SDK 2.x).

    pip install -r requirements.txt && python server.py      # http://127.0.0.1:8000/mcp
    python server.py --stdio                                 # for Claude Desktop, Cursor and other local clients
The Dre Dev MCP host imports this package next to the other apps' servers and mounts build_app() at /softwash.

Pure arithmetic on the user's numbers: nothing is stored, nothing is logged with the inputs, nothing is sent anywhere.
"""
import os
import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import core as c
from .links import AppLinks, WEBSITE_URL, app_links

MAX_VOLUME = 1e5  # gal or L: far above any tank or IBC, low enough that no call can strain the server
MAX_AREA = 1e6  # ft² or m²
MAX_SURFACES = 20
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _ro(title: str) -> ToolAnnotations:
    """READ_ONLY with the tool's title: directories (Claude's) read annotations.title."""
    return READ_ONLY.model_copy(update={"title": title})
Kind = Literal["house", "roof", "concrete", "fence", "deck"]
Units = Literal["us", "metric"]

server = MCPServer(
    name="softwash",
    title="SoftWash Pro: soft wash SH mix calculator",
    version="0.1.0",
    website_url=WEBSITE_URL,
    instructions=(
        "Soft wash and pressure washing chemical math from the SoftWash Pro app: how much sodium hypochlorite (SH, "
        "liquid chlorine or bleach), water and surfactant go in a tank for a target % at the surface, what a downstream "
        "injector ratio (1:10, 13:1) puts on the wall, how much an SH drum has weakened in storage, and the mix for a "
        "whole job of house, roof, concrete, fence and deck. Ask for the SH strength on the jug if the user has not "
        "said it (the tools assume 12.5 %), and for gallons or litres. Give the amounts with units, the warnings and the "
        "safety note. Strengths per surface are trade starting points, not a standard: the label of the cleaner, the "
        "roof maker's bulletin and a test spot come first; never mix SH with acids or ammonia."
    ),
)


def _vol_in(v: float, units: str) -> float:
    return v / c.L_PER_GAL if units == "metric" else v


def _vol_out(gal: float, units: str) -> float:
    return round(gal * c.L_PER_GAL if units == "metric" else gal, 2)


def _dose_in(v: float, units: str) -> float:
    return v / c.ML_PER_L_PER_OZ_PER_GAL if units == "metric" else v


def _oz_out(oz: float, units: str) -> float:
    return round(oz * c.ML_PER_OZ) if units == "metric" else round(oz, 1)


def _pct(x: float) -> float:
    return round(x, 3)


def _labels(units: str) -> dict[str, str]:
    m = units == "metric"
    return {"volume": "L" if m else "US gal", "surfactant": "mL" if m else "US fl oz",
            "surfactant_dose": "mL per L of mix" if m else "fl oz per gal of mix", "area": "m²" if m else "ft²"}


def _surface_warnings(kind: str | None, pct: float) -> list[str]:
    w = []
    if kind == "roof" or (kind is None and pct >= 3):
        w.append(c.ROOF_WARNING)
    if kind == "roof" and pct > 3:
        w.append("Above 3 % on a roof: stronger than the top of ARMA's published range (1:1 household bleach).")
    if kind in ("fence", "deck") and pct > 1:
        w.append("Above 1 % on wood. " + c.WOOD_WARNING)
    elif kind in ("fence", "deck"):
        w.append(c.WOOD_WARNING)
    return w


class UnitLabels(BaseModel):
    volume: str
    surfactant: str
    surfactant_dose: str
    area: str


class TankMix(BaseModel):
    units: UnitLabels
    tank_volume: float
    target_percent: float = Field(description="Sodium hypochlorite at the surface, %")
    sh_percent: float = Field(description="Strength of the SH on hand, % (trade percent)")
    sh_to_add: float = Field(description="SH to pour in, in units.volume")
    water_to_add: float = Field(description="Water to add, in units.volume")
    surfactant_to_add: float = Field(description="Surfactant, in units.surfactant")
    tank_percent_after: float = Field(description="Strength of the tank once mixed, %")
    ratio: str = Field(description="The same mix written as water : SH by volume")
    too_strong: bool = Field(description="The target is stronger than the SH can reach")
    leftover_used: bool
    warnings: list[str]
    surface_note: str | None = None
    safety: str
    method: str
    more: AppLinks


@server.tool(title="Mix a soft wash tank (SH, water, surfactant)", annotations=_ro("Mix a soft wash tank (SH, water, surfactant)"))
def mix_soft_wash_tank(
    tank_volume: float = Field(gt=0, le=MAX_VOLUME, allow_inf_nan=False,
                               description="Mix to make: US gallons, or litres with units=metric"),
    target_percent: float | None = Field(None, gt=0, le=15, allow_inf_nan=False,
                                         description="SH % wanted at the surface; leave out to use the surface's "
                                                     "starting strength"),
    surface: Kind | None = Field(None, description="What gets washed; gives the starting strength when "
                                                   "target_percent is not given (house 1 %, roof 3 %, concrete 1 %, "
                                                   "fence and deck 0.5 %)"),
    sh_percent: float = Field(12.5, gt=0, le=20, allow_inf_nan=False,
                              description="Strength on the jug: 12.5 % or 10 % pool/soft wash SH, 6 % or 8.25 % bleach"),
    surfactant_per_volume: float = Field(1, ge=0, le=50, allow_inf_nan=False,
                                         description="Surfactant dose from its label: fl oz per gallon (mL per litre "
                                                     "with units=metric); about 1 oz/gal is common"),
    leftover_volume: float | None = Field(None, ge=0, le=MAX_VOLUME, allow_inf_nan=False,
                                          description="Mix already in the tank, to top it up instead of mixing fresh"),
    leftover_percent: float | None = Field(None, ge=0, le=20, allow_inf_nan=False,
                                           description="Strength of the leftover mix, %"),
    units: Units = Field("us", description="us = gallons and fl oz, metric = litres and mL"),
) -> TankMix:
    """Soft wash tank mix calculator: how much sodium hypochlorite (SH, liquid chlorine, 12.5 % or bleach), water and
    surfactant to put in a tank or sprayer for a target % at the surface, by C1·V1 = C2·V2 (SH = tank × target % ÷ SH
    %). Also tops up a tank that still holds yesterday's leftover mix (SH = (tank × target − leftover × its %) ÷ SH %,
    surfactant only for the new part). Gallons or litres; house, roof, concrete, fence and deck starting strengths."""
    if target_percent is None:
        if surface is None:
            raise ToolError("Give target_percent, or a surface (house, roof, concrete, fence, deck) for its starting "
                            "strength.")
        target_percent = c.SURFACES[surface].target_pct
    tank = _vol_in(tank_volume, units)
    dose = _dose_in(surfactant_per_volume, units)
    warnings: list[str] = []
    leftover_used = bool(leftover_volume)
    if leftover_used:
        if leftover_percent is None:
            raise ToolError("leftover_volume needs leftover_percent: the strength of what is in the tank.")
        have = _vol_in(leftover_volume, units)
        if have >= tank:
            raise ToolError("The leftover already fills the tank: tank_volume must be bigger than leftover_volume.")
        t = c.top_up(have, leftover_percent, tank, target_percent, sh_percent, dose)
        sh, water, surf, after = t.sh_gal, t.water_gal, t.surfactant_oz, t.result_pct
        too_strong = t.too_weak
        if t.already_stronger:
            warnings.append(f"The leftover is already stronger than {target_percent:g} %: add water only; the tank "
                            f"ends at {after:.2f} %.")
        if t.too_weak:
            warnings.append(f"Even filling the room with straight SH won't reach {target_percent:g} %: the tank ends "
                            f"at {after:.2f} %.")
    else:
        b = c.batch(tank, target_percent, sh_percent, dose)
        sh, water, surf, too_strong = b.sh_gal, b.water_gal, b.surfactant_oz, b.too_strong
        after = c.strength(sh, sh_percent, tank)
        if too_strong:
            warnings.append(f"{target_percent:g} % is stronger than your {sh_percent:g} % SH: even straight SH only "
                            f"reaches {sh_percent:g} %.")
    if surf / c.OZ_PER_GALLON > tank - sh + 1e-9 and not too_strong:
        warnings.append("The surfactant dose leaves no room for water: check the dose on its label.")
    warnings += _surface_warnings(surface, target_percent)
    parts = c.ratio_parts_for(target_percent, sh_percent)
    return TankMix(
        units=UnitLabels(**_labels(units)),
        tank_volume=tank_volume, target_percent=target_percent, sh_percent=sh_percent,
        sh_to_add=_vol_out(sh, units), water_to_add=_vol_out(water, units), surfactant_to_add=_oz_out(surf, units),
        tank_percent_after=_pct(after),
        ratio=f"{parts:.2f} : 1 (water : SH)" if parts > 0 else "straight SH",
        too_strong=too_strong, leftover_used=leftover_used, warnings=warnings,
        surface_note=c.SURFACE_NOTES.get(surface) if surface else None,
        safety=c.SAFETY + " " + c.NEVER_MIX,
        method="C1·V1 = C2·V2 by volume: SH = tank × target % ÷ SH %; surfactant = tank × dose; water fills the rest. "
               "Exact for SH sold in trade percent (g per 100 mL); a jug labelled in % by weight is up to ~1.2× "
               "stronger per litre, so a test-kit reading is the best SH % to use.",
        more=app_links("mix_tank"),
    )


class Downstream(BaseModel):
    units: UnitLabels
    sh_percent: float
    injector_water_parts: float = Field(description="Draw of the injector: 1 part chemical to this many parts water")
    measured_from_bucket_test: bool
    surface_percent_straight_sh: float = Field(description="% at the surface with straight SH in the bucket")
    target_percent: float | None
    bucket_percent_needed: float | None = Field(None, description="Bucket strength that gives the target")
    too_lean: bool = Field(description="Even straight SH through this draw is weaker than the target")
    leanest_draw_for_target: str | None = Field(None, description="Most water parts that still reach the target")
    bucket_volume: float | None = None
    bucket_sh: float | None = Field(None, description="SH to pour in the bucket, in units.volume")
    bucket_water: float | None = Field(None, description="Water in the bucket, in units.volume")
    ratio_text: dict[str, float | bool | str | None] | None = Field(
        None, description="A ratio as written by someone else, read with your SH: % on the wall if sprayed as is, "
                          "and if it meant the bucket mix and then went through your injector")
    warnings: list[str]
    safety: str
    method: str
    more: AppLinks


@server.tool(title="Downstream injector ratio to % at the surface", annotations=_ro("Downstream injector ratio to % at the surface"))
def convert_downstream_ratio(
    injector_water_parts: float | None = Field(None, ge=0, le=100, allow_inf_nan=False,
                                               description="Injector or proportioner draw, 1 part chemical to N "
                                                           "parts water (1:10 → 10). Default 10, or the bucket "
                                                           "test's result when given"),
    target_percent: float | None = Field(None, gt=0, le=15, allow_inf_nan=False,
                                         description="% wanted at the surface: gives the bucket strength and recipe"),
    sh_percent: float = Field(12.5, gt=0, le=20, allow_inf_nan=False, description="Strength of the SH on hand, %"),
    bucket_volume: float | None = Field(None, gt=0, le=MAX_VOLUME, allow_inf_nan=False,
                                        description="Bucket or drum the injector draws from (gal, or L with "
                                                    "units=metric), for the bucket recipe; default 5 gal / 20 L"),
    bucket_test_water: float | None = Field(None, gt=0, le=MAX_VOLUME, allow_inf_nan=False,
                                            description="Bucket test: water the machine put out (gpm × minutes)"),
    bucket_test_chemical: float | None = Field(None, gt=0, le=MAX_VOLUME, allow_inf_nan=False,
                                               description="Bucket test: chemical the injector pulled in that time"),
    ratio_text: str | None = Field(None, max_length=100,
                                   description="A mix as written in a group or on a supplier sheet: '13:1 "
                                               "downstream', '4:1 + 2 oz surf', '50/50 roof', '3%'"),
    units: Units = "us",
) -> Downstream:
    """Downstream injection (DS) and chemical proportioner calculator for soft washing with a pressure washer: what %
    of sodium hypochlorite reaches the surface through a 1:10 (or 1:3, 1:5, 1:8…) draw, surface % = bucket % ÷ (1 +
    water parts); the bucket strength and bucket recipe for a target % (bucket % = target × (1 + water parts)); the
    leanest ratio that still reaches it; the real ratio from a bucket test (water out ÷ chemical pulled); and how to
    read a ratio someone wrote ("13:1 downstream", "4:1 + 2 oz surf": the bigger number is water)."""
    warnings: list[str] = []
    measured = False
    if (bucket_test_water is None) != (bucket_test_chemical is None):
        raise ToolError("A bucket test needs both bucket_test_water and bucket_test_chemical.")
    if bucket_test_water is not None:
        parts_measured = c.measured_water_parts(bucket_test_water, bucket_test_chemical)
        if injector_water_parts is None:
            injector_water_parts, measured = parts_measured, True
        else:
            warnings.append(f"The bucket test reads 1:{parts_measured:.1f}, not the 1:{injector_water_parts:g} given; "
                            "the given draw was used.")
    if injector_water_parts is None:
        injector_water_parts = 10.0
        warnings.append("No draw given: assumed 1:10. Injectors are sold by nominal ratio, but the real draw depends "
                        "on machine gpm, hose length and injector size: a bucket test tells it.")
    straight = c.surface_strength(sh_percent, injector_water_parts)
    need = leanest = sh_b = water_b = vol = None
    too_lean = False
    if target_percent is not None:
        need = c.bucket_strength_for(target_percent, injector_water_parts)
        too_lean = need > sh_percent + 1e-9
        leanest = f"1:{c.max_water_parts(target_percent, sh_percent):.1f}"
        vol = bucket_volume if bucket_volume is not None else (20.0 if units == "metric" else 5.0)
        if too_lean:
            warnings.append(f"{target_percent:g} % needs a {need:.1f} % bucket, stronger than your {sh_percent:g} % "
                            f"SH: straight SH gives {straight:.2f} %. Use a draw of {leanest} or richer.")
        else:
            b = c.batch(_vol_in(vol, units), need, sh_percent)
            sh_b, water_b = _vol_out(b.sh_gal, units), _vol_out(b.water_gal, units)
    parsed = None
    if ratio_text is not None and ratio_text.strip():
        r = c.parse_ratio(ratio_text)
        if r.is_empty:
            warnings.append("No ratio or % found in ratio_text.")
        on_wall = c.surface_strength(sh_percent, r.water_parts) if r.water_parts is not None else None
        through = (c.surface_strength(on_wall, injector_water_parts) if on_wall is not None else None)
        parsed = {
            "read_as": (f"{r.water_parts:g} parts water to 1 part SH" if r.water_parts is not None else None),
            "percent_written": r.pct,
            "downstream_mentioned": r.downstream,
            "surfactant_oz": None if r.surf_oz is None else round(r.surf_oz, 2),
            "surfactant_per": None if r.surf_oz is None else ("tank" if r.surf_per_tank else "gallon of mix"),
            "percent_on_wall_if_sprayed_as_is": None if on_wall is None else _pct(on_wall),
            "percent_on_wall_if_bucket_then_your_injector": None if through is None else _pct(through),
        }
    return Downstream(
        units=UnitLabels(**_labels(units)), sh_percent=sh_percent, injector_water_parts=round(injector_water_parts, 3),
        measured_from_bucket_test=measured, surface_percent_straight_sh=_pct(straight),
        target_percent=target_percent, bucket_percent_needed=None if need is None else _pct(need), too_lean=too_lean,
        leanest_draw_for_target=leanest, bucket_volume=vol, bucket_sh=sh_b, bucket_water=water_b,
        ratio_text=parsed, warnings=warnings, safety=c.SAFETY + " " + c.NEVER_MIX,
        method="A draw of 1 part chemical to N parts water dilutes the bucket N + 1 times: surface % = bucket % ÷ "
               "(1 + N). Some sellers write the same draw as 10:1. Bucket test: water parts = water out ÷ chemical "
               "pulled.",
        more=app_links("downstream"),
    )


class DrumEstimate(BaseModel):
    estimate_percent: float = Field(description="Estimated SH strength today, % (one decimal)")
    low_percent: float = Field(description="The same sum 5 °C (9 °F) warmer")
    high_percent: float = Field(description="The same sum 5 °C (9 °F) cooler")
    start_percent: float
    days: float
    storage_temp_c: float
    half_life_days: float = Field(description="Days for this SH to halve at this temperature")
    reorder_below_percent: float
    days_until_below: float = Field(description="Days from the start until it is weaker than reorder_below_percent")
    warnings: list[str]
    method: str
    sources: list[str]
    more: AppLinks


@server.tool(title="How strong is my SH after storage", annotations=_ro("How strong is my SH after storage"))
def estimate_sh_strength_in_storage(
    days: float = Field(ge=0, le=3650, allow_inf_nan=False, description="Days since it was bought or last tested"),
    start_percent: float = Field(12.5, gt=0, le=20, allow_inf_nan=False,
                                 description="Strength on the label, or your last test-kit reading, %"),
    storage_temperature: float = Field(25, ge=-50, le=150, allow_inf_nan=False,
                                       description="Average storage temperature"),
    temperature_unit: Literal["C", "F"] = "C",
    reorder_below_percent: float | None = Field(None, gt=0, le=20, allow_inf_nan=False,
                                                description="Weakest SH you want to work with; default half the start"),
) -> DrumEstimate:
    """Sodium hypochlorite (liquid chlorine, soft wash SH, bleach) shelf life and strength loss calculator: estimates
    today's strength of a drum or jug from its label %, age and storage temperature, its half-life, and when it falls
    below a strength. Second-order decay % = start ÷ (1 + k · start · days), anchored on the PHTA figures (12.5 % halves
    in about 180 days at 77 °F / 25 °C and 48 days at 95 °F / 35 °C), 3.75× faster per 10 °C (Chlorine Institute: 3 to 4).
    An estimate, not a measurement: test with a kit."""
    t_c = (storage_temperature - 32) * 5 / 9 if temperature_unit == "F" else storage_temperature
    warnings: list[str] = []
    if t_c < c.MIN_TEMP_C or t_c > c.MAX_TEMP_C:
        warnings.append(f"{t_c:.0f} °C is outside the 5–54 °C the sources cover: the nearest end is used.")
    below = reorder_below_percent if reorder_below_percent is not None else start_percent / 2
    est = c.strength_after(start_percent, days, t_c)
    if est < start_percent * 0.8:
        warnings.append(f"Mix with the measured or estimated strength ({c.round_estimate(est):g} %), not the label's "
                        f"{start_percent:g} %: the label would under-dose the tank.")
    warnings.append("Sunlight, metal contamination, a loose cap and product purity speed the loss up and are not in "
                    "the sum. Check with a test kit (e.g. Hach CN-HR: 1 mL sample, 0.5 % per drop).")
    return DrumEstimate(
        estimate_percent=c.round_estimate(est),
        low_percent=c.round_estimate(c.strength_after(start_percent, days, t_c + c.RANGE_C)),
        high_percent=c.round_estimate(c.strength_after(start_percent, days, t_c - c.RANGE_C)),
        start_percent=start_percent, days=days, storage_temp_c=round(t_c, 1),
        half_life_days=round(c.half_life_days(start_percent, t_c), 1),
        reorder_below_percent=below,
        days_until_below=round(c.days_until(start_percent, below, t_c), 1),
        warnings=warnings,
        method="d%/dt = −k·%², so % = start ÷ (1 + k·start·days); k at 25 °C = 1 ÷ (12.5 × 180), × 3.75 per +10 °C, "
               "temperature clamped to 5–54 °C. Stronger SH fades faster. The range is the same sum ±5 °C, not a "
               "confidence interval.",
        sources=["PHTA Recreational Water Quality Committee, 'Sodium Hypochlorite, AKA Liquid Chlorine' (Aqua, May "
                 "2020): 12.5 % halves in ~180 days at 25 °C, 48 days at 35 °C",
                 "The Chlorine Institute, Pamphlet 96 (via Lavo TDS): rate × 3 to 4 per 10 °C",
                 "Alliance Chemical, 'Does Bleach Expire?' (2026): decomposition is second-order in hypochlorite"],
        more=app_links("drum"),
    )


class SurfaceIn(BaseModel):
    surface: Kind
    area: float = Field(gt=0, le=MAX_AREA, allow_inf_nan=False,
                        description="Area to wash, ft² (m² with units=metric); for a roof with roof_pitch, the footprint")
    label: str | None = Field(None, max_length=40, description="Name shown in the plan, e.g. 'Driveway'")
    target_percent: float | None = Field(None, gt=0, le=15, allow_inf_nan=False,
                                         description="Your own strength; default the surface's starting strength")
    coverage: float | None = Field(None, gt=0, le=10000, allow_inf_nan=False,
                                   description="ft² per gallon (m² per L with units=metric) of applied mix; default "
                                               "house/roof 50, concrete 100, fence/deck 75 ft²/gal")
    roof_pitch: float | None = Field(None, ge=0, le=36, allow_inf_nan=False,
                                     description="Roof rise in inches per 12 of run (6 for 6/12): area becomes the "
                                                 "footprint × √(1 + (rise/12)²)")


class SurfaceOut(BaseModel):
    label: str
    surface: str
    area: float = Field(description="Area washed, in units.area (pitch included)")
    target_percent: float
    mix: float = Field(description="Applied mix, in units.volume")
    sh: float = Field(description="SH in that mix, in units.volume")
    surfactant: float
    note: str


class PlanStep(BaseModel):
    label: str
    mix: float
    percent: float
    add_sh_before: float = Field(description="Straight SH to add to what is left before this surface, units.volume")
    add_surfactant_before: float


class JobPlan(BaseModel):
    units: UnitLabels
    sh_percent: float
    surfaces: list[SurfaceOut]
    total_mix: float
    total_sh: float
    total_surfactant: float
    one_tank_first_mix: dict[str, float] = Field(
        description="Mixed once: the first tank (volume, percent, sh, water, surfactant), weakest strength first")
    one_tank_steps: list[PlanStep]
    warnings: list[str]
    safety: str
    method: str
    more: AppLinks


@server.tool(title="Soft wash job plan: mix per surface", annotations=_ro("Soft wash job plan: mix per surface"))
def plan_soft_wash_job(
    surfaces: list[SurfaceIn] = Field(min_length=1, max_length=MAX_SURFACES,
                                      description="House walls, roof, concrete, fence and deck to wash"),
    sh_percent: float = Field(12.5, gt=0, le=20, allow_inf_nan=False, description="Strength of the SH on hand, %"),
    surfactant_per_volume: float = Field(1, ge=0, le=50, allow_inf_nan=False,
                                         description="fl oz per gallon of mix (mL per L with units=metric)"),
    units: Units = "us",
) -> JobPlan:
    """Soft wash job chemical planner: the recommended sodium hypochlorite % per surface (house siding 1 %, roof 3 %,
    concrete 1 %, fence and deck 0.5 % as trade starting points, roof from ARMA and Owens Corning's bleach rules), the
    gallons of mix (area ÷ coverage, roof area × pitch factor), SH and surfactant each surface takes, and a one-tank plan
    for the day: mix the weakest strength first and add straight SH to what is left before each stronger surface,
    s = T·(p − p′) ÷ (S − p′), so nothing is left over."""
    warnings: list[str] = []
    dose = _dose_in(surfactant_per_volume, units)
    area_f = c.M2_PER_FT2 if units == "metric" else 1.0
    cov_f = c.M2_PER_FT2 / c.L_PER_GAL if units == "metric" else 1.0
    outs, needs = [], []
    total_mix = total_sh = total_surf = 0.0
    for i, s in enumerate(surfaces):
        d = c.SURFACES[s.surface]
        pct = s.target_percent if s.target_percent is not None else d.target_pct
        sqft = s.area / area_f
        if s.roof_pitch is not None:
            if s.surface != "roof":
                raise ToolError("roof_pitch is only for a roof surface.")
            sqft *= c.pitch_factor(s.roof_pitch)
        cov = s.coverage / cov_f if s.coverage is not None else d.coverage_sqft_per_gal
        mix = c.mix_gallons(sqft, cov)
        sh = c.sh_gallons(mix, pct, sh_percent)
        surf = mix * dose
        label = s.label.strip() if s.label and s.label.strip() else f"{s.surface} {i + 1}"
        total_mix, total_sh, total_surf = total_mix + mix, total_sh + sh, total_surf + surf
        needs.append((label, mix, pct))
        for w in _surface_warnings(s.surface, pct):
            if w not in warnings:
                warnings.append(w)
        if pct > sh_percent:
            warnings.append(f"{label}: {pct:g} % is stronger than your {sh_percent:g} % SH.")
        outs.append(SurfaceOut(label=label, surface=s.surface, area=round(sqft * area_f, 1), target_percent=pct,
                               mix=_vol_out(mix, units), sh=_vol_out(sh, units), surfactant=_oz_out(surf, units),
                               note=c.SURFACE_NOTES[s.surface]))
    plan = c.day_plan(needs, sh_percent, dose)
    if any(s.coverage is None for s in surfaces):
        warnings.append("Coverage is a starting point (no published rate exists): set it from your own jobs. It "
                        "changes how much mix you take, never the strength.")
    return JobPlan(
        units=UnitLabels(**_labels(units)), sh_percent=sh_percent, surfaces=outs,
        total_mix=_vol_out(total_mix, units), total_sh=_vol_out(total_sh, units),
        total_surfactant=_oz_out(total_surf, units),
        one_tank_first_mix={"volume": _vol_out(plan.first.total_gal, units), "percent": _pct(plan.first_pct),
                            "sh": _vol_out(plan.first.sh_gal, units), "water": _vol_out(plan.first.water_gal, units),
                            "surfactant": _oz_out(plan.first.surfactant_oz, units)},
        one_tank_steps=[PlanStep(label=st.label, mix=_vol_out(st.mix_gal, units), percent=st.pct,
                                 add_sh_before=_vol_out(st.add_sh_gal, units),
                                 add_surfactant_before=_oz_out(st.add_surf_oz, units)) for st in plan.steps],
        warnings=warnings, safety=c.SAFETY + " " + c.NEVER_MIX,
        method="Mix = area ÷ coverage; roof area = footprint × √(1 + (rise/12)²); SH = mix × % ÷ SH %. One tank: "
               "weakest first, then s = T·(p − p′) ÷ (S − p′) of straight SH into what is left; the day's SH equals "
               "the separate tanks'.",
        more=app_links("job_plan"),
    )


# Plain-text routes next to /mcp: the OpenAI domain check and a health check for the proxy and uptime monitors.
from starlette.requests import Request
from starlette.responses import PlainTextResponse


@server.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(request: Request) -> PlainTextResponse:
    token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token, status_code=200 if token else 404)


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def build_app():
    """PUBLIC_HOST (e.g. mcp.zhukovskyi.space) is the Host the proxy passes; other hosts are refused (DNS rebinding
    protection). Without it only localhost works."""
    from mcp.server.transport_security import TransportSecuritySettings

    port = os.environ.get("PORT", "8000")
    hosts = ["127.0.0.1", f"127.0.0.1:{port}", "localhost", f"localhost:{port}"]
    origins = ["https://chatgpt.com", "https://chat.openai.com", "https://platform.openai.com", "https://claude.ai"]
    origins += [o.strip() for o in os.environ.get("EXTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    public = os.environ.get("PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
        origins.append(f"https://{public}")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                     host=os.environ.get("HOST", "127.0.0.1"),
                                     streamable_http_path=os.environ.get("MCP_PATH", "/mcp"))
    return NoStreamOnGet(app)  # .app is the inner Starlette app; the multi-server host starts its lifespan


class NoStreamOnGet:
    """Stateless JSON server: GET on the MCP path answers 405 at once instead of holding an event stream open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"].rstrip("/").endswith("/mcp"):
            await PlainTextResponse("MCP endpoint: send JSON-RPC with POST.", status_code=405,
                                    headers={"Allow": "POST"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main():
    if "--stdio" in sys.argv:
        server.run("stdio")
    else:
        import uvicorn

        uvicorn.run(build_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=True)
