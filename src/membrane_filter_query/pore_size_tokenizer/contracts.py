"""Data contracts for pore-size tokenization and UTF-8 byte-offset alignment."""

from __future__ import annotations

from dataclasses import dataclass, field


class PoreNormalizationError(ValueError):
    """Raised when a query cannot be safely tokenized or violates encoding invariants."""


@dataclass(frozen=True)
class MicronSpan:
    """Single extracted token with exact raw UTF-8 byte and character offsets."""

    kind: str  # PORE_UM | DIAMETER_MM | POLYMER | SOLVENT | FILTER_DEVICE | MESH
    normalized_value: str
    numeric_value: float | None
    raw_surface: str
    raw_char_start: int
    raw_char_end: int
    raw_byte_start: int
    raw_byte_end: int

    def to_dict(self) -> dict[str, object]:
        """Serialize span to a JSON-compatible dictionary."""
        return {
            "kind": self.kind,
            "normalized_value": self.normalized_value,
            "numeric_value": self.numeric_value,
            "raw_surface": self.raw_surface,
            "raw_char_start": self.raw_char_start,
            "raw_char_end": self.raw_char_end,
            "raw_byte_start": self.raw_byte_start,
            "raw_byte_end": self.raw_byte_end,
        }


@dataclass(frozen=True)
class PoreIntent:
    """Mixed pore-size intent: tandem (串联预滤+终级) vs spec comparison (比规格备选).

    主副孔径由原文出现次序与意图模式决定, 与词法"先扫微米再扫目数/纳米"的扫描顺序解耦:
    - TANDEM: 主孔径=最细终级(除菌边界锚点), 副孔径=上游预滤级, 不得颠倒;
    - COMPARE: 主孔径=原文首个提及, 其余仅为备选规格, 不得升级为串联必买。
    """

    mode: str = "SINGLE"  # SINGLE | TANDEM | COMPARE
    primary_pore_um: float | None = None
    prefilter_pore_um_values: tuple[float, ...] = field(default_factory=tuple)
    alternate_pore_um_values: tuple[float, ...] = field(default_factory=tuple)
    tandem_cues: tuple[str, ...] = field(default_factory=tuple)
    compare_cues: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize pore intent classification."""
        return {
            "mode": self.mode,
            "primary_pore_um": self.primary_pore_um,
            "prefilter_pore_um_values": list(self.prefilter_pore_um_values),
            "alternate_pore_um_values": list(self.alternate_pore_um_values),
            "tandem_cues": list(self.tandem_cues),
            "compare_cues": list(self.compare_cues),
        }


@dataclass(frozen=True)
class RawTextNormalizationInfo:
    """Diagnostic metadata describing fullwidth, Greek, and superscript folding."""

    raw_text: str
    normalized_text: str
    raw_utf8_bytes: int
    had_fullwidth: bool
    had_greek_micro: bool
    had_superscript: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize normalization metadata."""
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "raw_utf8_bytes": self.raw_utf8_bytes,
            "had_fullwidth": self.had_fullwidth,
            "had_greek_micro": self.had_greek_micro,
            "had_superscript": self.had_superscript,
        }


@dataclass(frozen=True)
class PoreTokenResult:
    """Complete structured output from the pore-size and chemical lexer."""

    raw_query: str
    normalized_query: str
    norm_info: RawTextNormalizationInfo
    spans: tuple[MicronSpan, ...] = field(default_factory=tuple)
    pore_um_values: tuple[float, ...] = field(default_factory=tuple)
    diameter_mm_values: tuple[float, ...] = field(default_factory=tuple)
    polymers: tuple[str, ...] = field(default_factory=tuple)
    hydrophilicity_hint: str | None = None
    solvent_terms: tuple[str, ...] = field(default_factory=tuple)
    sterile_requested: bool = False
    is_empty_or_whitespace: bool = False
    membrane_signal_score: float = 0.0
    pore_intent: PoreIntent = field(default_factory=PoreIntent)

    def primary_pore_um(self) -> float | None:
        """Return the decisive primary pore: intent-aware, never scan-order inverted."""
        if self.pore_intent.primary_pore_um is not None:
            return self.pore_intent.primary_pore_um
        return self.pore_um_values[0] if self.pore_um_values else None

    def primary_diameter_mm(self) -> float | None:
        """Return the primary filter housing/disc diameter in millimeters, if present."""
        return self.diameter_mm_values[0] if self.diameter_mm_values else None

    def to_dict(self) -> dict[str, object]:
        """Serialize token result for downstream services and API responses."""
        return {
            "raw_query": self.raw_query,
            "normalized_query": self.normalized_query,
            "norm_info": self.norm_info.to_dict(),
            "spans": [s.to_dict() for s in self.spans],
            "pore_um_values": list(self.pore_um_values),
            "diameter_mm_values": list(self.diameter_mm_values),
            "polymers": list(self.polymers),
            "hydrophilicity_hint": self.hydrophilicity_hint,
            "solvent_terms": list(self.solvent_terms),
            "sterile_requested": self.sterile_requested,
            "is_empty_or_whitespace": self.is_empty_or_whitespace,
            "membrane_signal_score": round(self.membrane_signal_score, 4),
            "pore_intent": self.pore_intent.to_dict(),
        }
