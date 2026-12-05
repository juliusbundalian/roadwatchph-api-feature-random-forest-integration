import json
from dataclasses import FrozenInstanceError

import pytest

from app.domain import RepairMethod, RoadSurface, SeverityLevel
from app.services.repair_rules import (
    NeedsSurfaceReview,
    RepairRuleConfigurationError,
    RuleDecision,
    evaluate_rules,
    load_rules,
)


EXPECTED_RULES = {
    (RoadSurface.ASPHALT, SeverityLevel.LOW): (
        RepairMethod.COLD_MIX_PATCHING,
        (RepairMethod.COLD_MIX_PATCHING, RepairMethod.HOT_MIX_PATCHING),
    ),
    (RoadSurface.ASPHALT, SeverityLevel.MEDIUM): (
        RepairMethod.HOT_MIX_PATCHING,
        (RepairMethod.HOT_MIX_PATCHING, RepairMethod.COLD_MIX_PATCHING),
    ),
    (RoadSurface.ASPHALT, SeverityLevel.HIGH): (
        RepairMethod.HOT_MIX_PATCHING,
        (RepairMethod.HOT_MIX_PATCHING, RepairMethod.COLD_MIX_PATCHING),
    ),
    (RoadSurface.CONCRETE, SeverityLevel.LOW): (
        RepairMethod.SCALING_REPAIR,
        (RepairMethod.SCALING_REPAIR,),
    ),
    (RoadSurface.CONCRETE, SeverityLevel.MEDIUM): (
        RepairMethod.HOT_MIX_PATCHING,
        (RepairMethod.HOT_MIX_PATCHING, RepairMethod.PAVEMENT_REBLOCKING),
    ),
    (RoadSurface.CONCRETE, SeverityLevel.HIGH): (
        RepairMethod.PAVEMENT_REBLOCKING,
        (RepairMethod.PAVEMENT_REBLOCKING,),
    ),
}


@pytest.mark.parametrize(("surface", "severity"), EXPECTED_RULES)
def test_complete_rule_matrix_returns_deterministic_enum_tuples(surface, severity):
    preferred, eligible = EXPECTED_RULES[(surface, severity)]

    result = evaluate_rules(surface, severity)

    assert result.version == "dpwh-bootstrap-rules-v1"
    assert result.preferred is preferred
    assert result.eligible == eligible
    assert isinstance(result.eligible, tuple)
    assert all(isinstance(method, RepairMethod) for method in result.eligible)
    assert isinstance(result.explanations, tuple)
    assert result.explanations


def test_rule_decision_is_frozen():
    result = evaluate_rules(RoadSurface.ASPHALT, SeverityLevel.MEDIUM)

    with pytest.raises(FrozenInstanceError):
        result.preferred = RepairMethod.COLD_MIX_PATCHING


def test_unknown_surface_requires_review():
    with pytest.raises(NeedsSurfaceReview, match="^road surface must be reviewed$"):
        evaluate_rules(RoadSurface.UNKNOWN, SeverityLevel.MEDIUM)


def test_default_configuration_path_does_not_depend_on_working_directory(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)

    result = evaluate_rules(RoadSurface.CONCRETE, SeverityLevel.HIGH)

    assert result.preferred is RepairMethod.PAVEMENT_REBLOCKING


def _write_config(tmp_path, payload):
    path = tmp_path / "repair_rules.yaml"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _valid_config():
    rules = {}
    for surface in (RoadSurface.ASPHALT, RoadSurface.CONCRETE):
        rules[surface.value] = {}
        for severity in SeverityLevel:
            rules[surface.value][severity.value] = {
                "eligible": [RepairMethod.HOT_MIX_PATCHING.value],
                "preferred": RepairMethod.HOT_MIX_PATCHING.value,
                "explanations": ["test rule"],
            }
    return {"version": "test-v1", "rules": rules}


def test_loader_rejects_an_incomplete_surface_severity_matrix(tmp_path):
    config = _valid_config()
    del config["rules"][RoadSurface.CONCRETE.value][SeverityLevel.HIGH.value]

    with pytest.raises(
        RepairRuleConfigurationError,
        match="missing rule for concrete/high",
    ):
        load_rules(_write_config(tmp_path, config))


def test_loader_rejects_unknown_repair_methods(tmp_path):
    config = _valid_config()
    config["rules"][RoadSurface.ASPHALT.value][SeverityLevel.LOW.value][
        "eligible"
    ] = ["imaginary_method"]

    with pytest.raises(
        RepairRuleConfigurationError,
        match="invalid repair method 'imaginary_method' for asphalt/low",
    ):
        load_rules(_write_config(tmp_path, config))


def test_loader_rejects_a_preferred_method_outside_eligible_methods(tmp_path):
    config = _valid_config()
    rule = config["rules"][RoadSurface.CONCRETE.value][SeverityLevel.MEDIUM.value]
    rule["preferred"] = RepairMethod.PAVEMENT_REBLOCKING.value

    with pytest.raises(
        RepairRuleConfigurationError,
        match="preferred method must be eligible for concrete/medium",
    ):
        load_rules(_write_config(tmp_path, config))


def test_loader_reports_invalid_configuration_syntax(tmp_path):
    path = tmp_path / "repair_rules.yaml"
    path.write_text("not valid configuration", encoding="utf-8")

    with pytest.raises(
        RepairRuleConfigurationError,
        match="could not parse repair rule configuration",
    ):
        load_rules(path)


def test_loader_returns_rule_decisions(tmp_path):
    rules = load_rules(_write_config(tmp_path, _valid_config()))

    decision = rules[(RoadSurface.ASPHALT, SeverityLevel.HIGH)]
    assert isinstance(decision, RuleDecision)
    assert decision.version == "test-v1"
