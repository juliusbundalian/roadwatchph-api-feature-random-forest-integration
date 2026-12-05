"""Versioned repair-method eligibility rules.

The configuration uses JSON syntax, which is valid YAML 1.2, so loading does not
add a runtime dependency to the API.  Rules are parsed and validated when this
module is imported; an invalid deployment therefore fails before serving work.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from app.domain import RepairMethod, RoadSurface, SeverityLevel


DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "ml" / "repair_rules.yaml"
_RULE_SURFACES = (RoadSurface.ASPHALT, RoadSurface.CONCRETE)


class NeedsSurfaceReview(ValueError):
    """Raised when eligibility cannot be determined without surface review."""


class RepairRuleConfigurationError(RuntimeError):
    """Raised when the versioned eligibility configuration is invalid."""


@dataclass(frozen=True)
class RuleDecision:
    version: str
    eligible: tuple[RepairMethod, ...]
    preferred: RepairMethod
    explanations: tuple[str, ...]


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise RepairRuleConfigurationError(f"{label} must be a mapping")
    return value


def _parse_method(value: Any, surface: RoadSurface, severity: SeverityLevel) -> RepairMethod:
    try:
        return RepairMethod(value)
    except (TypeError, ValueError) as exc:
        raise RepairRuleConfigurationError(
            f"invalid repair method {value!r} for {surface.value}/{severity.value}"
        ) from exc


def _validate_rule(
    raw_rule: Any,
    *,
    version: str,
    surface: RoadSurface,
    severity: SeverityLevel,
) -> RuleDecision:
    label = f"rule for {surface.value}/{severity.value}"
    rule = _require_mapping(raw_rule, label)

    raw_eligible = rule.get("eligible")
    if not isinstance(raw_eligible, list) or not raw_eligible:
        raise RepairRuleConfigurationError(f"eligible methods must be a non-empty list for {surface.value}/{severity.value}")
    eligible = tuple(
        _parse_method(method, surface, severity) for method in raw_eligible
    )
    if len(set(eligible)) != len(eligible):
        raise RepairRuleConfigurationError(
            f"eligible methods must be unique for {surface.value}/{severity.value}"
        )

    preferred = _parse_method(rule.get("preferred"), surface, severity)
    if preferred not in eligible:
        raise RepairRuleConfigurationError(
            f"preferred method must be eligible for {surface.value}/{severity.value}"
        )

    raw_explanations = rule.get("explanations")
    if (
        not isinstance(raw_explanations, list)
        or not raw_explanations
        or any(not isinstance(item, str) or not item.strip() for item in raw_explanations)
    ):
        raise RepairRuleConfigurationError(
            f"explanations must be a non-empty list of strings for {surface.value}/{severity.value}"
        )

    return RuleDecision(
        version=version,
        eligible=eligible,
        preferred=preferred,
        explanations=tuple(raw_explanations),
    )


def load_rules(
    path: Path = DEFAULT_RULES_PATH,
) -> dict[tuple[RoadSurface, SeverityLevel], RuleDecision]:
    """Load and fully validate a repair eligibility rule matrix."""

    try:
        raw_config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RepairRuleConfigurationError(
            f"could not parse repair rule configuration at {path}: {exc}"
        ) from exc

    config = _require_mapping(raw_config, "repair rule configuration")
    version = config.get("version")
    if not isinstance(version, str) or not version.strip():
        raise RepairRuleConfigurationError("repair rule version must be a non-empty string")
    raw_rules = _require_mapping(config.get("rules"), "repair rules")

    expected_surfaces = {surface.value for surface in _RULE_SURFACES}
    unexpected_surfaces = set(raw_rules) - expected_surfaces
    if unexpected_surfaces:
        raise RepairRuleConfigurationError(
            f"unexpected road surface rules: {sorted(unexpected_surfaces)}"
        )

    decisions: dict[tuple[RoadSurface, SeverityLevel], RuleDecision] = {}
    expected_severities = {severity.value for severity in SeverityLevel}
    for surface in _RULE_SURFACES:
        if surface.value not in raw_rules:
            raise RepairRuleConfigurationError(f"missing rules for {surface.value}")
        surface_rules = _require_mapping(
            raw_rules[surface.value], f"rules for {surface.value}"
        )
        unexpected_severities = set(surface_rules) - expected_severities
        if unexpected_severities:
            raise RepairRuleConfigurationError(
                f"unexpected severity rules for {surface.value}: {sorted(unexpected_severities)}"
            )
        for severity in SeverityLevel:
            if severity.value not in surface_rules:
                raise RepairRuleConfigurationError(
                    f"missing rule for {surface.value}/{severity.value}"
                )
            decisions[(surface, severity)] = _validate_rule(
                surface_rules[severity.value],
                version=version,
                surface=surface,
                severity=severity,
            )

    return decisions


_RULES = load_rules()


def evaluate_rules(surface: RoadSurface, severity: SeverityLevel) -> RuleDecision:
    """Return the deterministic repair eligibility decision for a pothole."""

    if surface is RoadSurface.UNKNOWN:
        raise NeedsSurfaceReview("road surface must be reviewed")
    try:
        return _RULES[(surface, severity)]
    except KeyError as exc:
        raise ValueError(f"unsupported surface/severity: {surface!r}/{severity!r}") from exc
