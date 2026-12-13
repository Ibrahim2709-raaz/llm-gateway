from pathlib import Path

from scripts.generate_openapi import OPENAPI_PATH, render_openapi


def test_generated_openapi_is_current() -> None:
    assert OPENAPI_PATH == Path(__file__).resolve().parents[1] / "docs" / "openapi.yaml"
    assert OPENAPI_PATH.read_bytes() == render_openapi()
