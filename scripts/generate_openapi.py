from pathlib import Path

import yaml

from app.main import app

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = PROJECT_ROOT / "docs" / "openapi.yaml"


def render_openapi() -> bytes:
    return yaml.safe_dump(app.openapi(), sort_keys=False, allow_unicode=True).encode("utf-8")


def main() -> None:
    OPENAPI_PATH.write_bytes(render_openapi())
    print(f"Generated {OPENAPI_PATH.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
