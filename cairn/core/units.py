"""Unit systems.

Everything inside the engine is stored in SI (metres, square metres, cubic
metres, kilograms).  Conversion to the customer's units happens only at the
edges: the UI and the reports.
"""
from __future__ import annotations

from dataclasses import dataclass

M_PER_FT = 0.3048                     # international foot
M_PER_US_SURVEY_FT = 1200.0 / 3937.0  # US survey foot
M2_PER_FT2 = M_PER_FT ** 2
M2_PER_ACRE = 4046.8564224
M3_PER_YD3 = 0.764554857984
M3_PER_FT3 = M_PER_FT ** 3
KG_PER_SHORT_TON = 907.18474
KG_PER_TONNE = 1000.0


@dataclass(frozen=True)
class UnitSystem:
    key: str
    label: str
    length: str
    area: str
    volume: str
    mass: str
    density: str
    m_per_length: float
    m2_per_area: float
    m3_per_volume: float
    kg_per_mass: float

    # ---- conversions from SI ------------------------------------------------
    def length_from_m(self, v: float) -> float:
        return v / self.m_per_length

    def length_to_m(self, v: float) -> float:
        return v * self.m_per_length

    def area_from_m2(self, v: float) -> float:
        return v / self.m2_per_area

    def volume_from_m3(self, v: float) -> float:
        return v / self.m3_per_volume

    def mass_from_kg(self, v: float) -> float:
        return v / self.kg_per_mass

    def density_from_kgm3(self, v: float) -> float:
        """kg/m3 -> (mass unit / volume unit)."""
        return v * self.m3_per_volume / self.kg_per_mass

    def density_to_kgm3(self, v: float) -> float:
        return v * self.kg_per_mass / self.m3_per_volume

    # ---- formatting -----------------------------------------------------------
    def fmt_length(self, m: float, nd: int = 2) -> str:
        return f"{self.length_from_m(m):,.{nd}f} {self.length}"

    def fmt_area(self, m2: float, nd: int = 0) -> str:
        return f"{self.area_from_m2(m2):,.{nd}f} {self.area}"

    def fmt_volume(self, m3: float, nd: int = 0) -> str:
        return f"{self.volume_from_m3(m3):,.{nd}f} {self.volume}"

    def fmt_mass(self, kg: float, nd: int = 0) -> str:
        return f"{self.mass_from_kg(kg):,.{nd}f} {self.mass}"

    def fmt_density(self, kgm3: float, nd: int = 2) -> str:
        return f"{self.density_from_kgm3(kgm3):,.{nd}f} {self.density}"

    def fmt_acres(self, m2: float) -> str:
        if self.key == "us":
            return f"{m2 / M2_PER_ACRE:,.2f} ac"
        return f"{m2 / 10000.0:,.2f} ha"


US = UnitSystem(
    key="us", label="US customary (ft, yd³, tons)",
    length="ft", area="ft²", volume="yd³", mass="tons", density="tons/yd³",
    m_per_length=M_PER_FT, m2_per_area=M2_PER_FT2, m3_per_volume=M3_PER_YD3,
    kg_per_mass=KG_PER_SHORT_TON,
)

METRIC = UnitSystem(
    key="metric", label="Metric (m, m³, tonnes)",
    length="m", area="m²", volume="m³", mass="t", density="t/m³",
    m_per_length=1.0, m2_per_area=1.0, m3_per_volume=1.0, kg_per_mass=KG_PER_TONNE,
)

SYSTEMS = {US.key: US, METRIC.key: METRIC}


def get(key: str) -> UnitSystem:
    return SYSTEMS.get(key, US)


def nice_step(span: float, target_steps: int = 5) -> float:
    """A 1/2/5 x 10^n step that divides span into roughly target_steps."""
    import math
    if span <= 0:
        return 1.0
    raw = span / target_steps
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag
