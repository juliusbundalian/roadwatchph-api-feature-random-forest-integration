import pytest

from app.services.ml_model import PotholeMLService


@pytest.mark.parametrize(
    ("depth_cm", "expected"),
    [
        (2.99, "minor"),
        (3.0, "moderate"),
        (7.99, "moderate"),
        (8.0, "severe"),
    ],
)
def test_get_severity_class_preserves_legacy_boundary_outputs(depth_cm, expected):
    service = PotholeMLService.__new__(PotholeMLService)

    assert service.get_severity_class(depth_cm) == expected
