import ast
from pathlib import Path

DOMAIN_DIR = Path("src/heritage_short/domain")
PORTS_DIR = Path("src/heritage_short/ports")
APP_PORTS_DIR = Path("src/heritage_short/application/ports")
APPLICATION_DIR = Path("src/heritage_short/application")
WORKFLOW_DIR = Path("src/heritage_short/workflow")
BOOTSTRAP_DIR = Path("src/heritage_short/bootstrap")

FORBIDDEN_EXTERNAL_SDKS = (
    "typer",
    "fastapi",
    "mcp",
    "torch",
    "transformers",
    "kokoro",
    "openai",
    "anthropic",
    "imageio_ffmpeg",
)


def _check_forbidden_imports(root: Path, forbidden_prefixes: tuple[str, ...]) -> list[str]:
    violations: list[str] = []
    for py_file in sorted(root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith(forbidden_prefixes):
                    violations.append(f"{py_file}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden_prefixes):
                        violations.append(f"{py_file}:{node.lineno} imports {alias.name}")
    return violations


def test_domain_layer_isolation() -> None:
    violations = _check_forbidden_imports(
        DOMAIN_DIR,
        (
            "heritage_short.application",
            "heritage_short.workflow",
            "heritage_short.adapters",
            "heritage_short.infrastructure",
            "heritage_short.interfaces",
            "heritage_short.bootstrap",
            *FORBIDDEN_EXTERNAL_SDKS,
        ),
    )
    assert not violations, "\n".join(violations)


def test_ports_remain_provider_neutral() -> None:
    forbidden = (
        "heritage_short.adapters",
        "heritage_short.workflow",
        "heritage_short.infrastructure",
        "heritage_short.interfaces",
        "heritage_short.bootstrap",
        *FORBIDDEN_EXTERNAL_SDKS,
    )
    violations = _check_forbidden_imports(PORTS_DIR, forbidden) + _check_forbidden_imports(
        APP_PORTS_DIR, forbidden
    )
    assert not violations, "\n".join(violations)


def test_application_layer_does_not_import_outer_layers_or_sdks() -> None:
    violations = _check_forbidden_imports(
        APPLICATION_DIR,
        (
            "heritage_short.adapters",
            "heritage_short.workflow",
            "heritage_short.infrastructure",
            "heritage_short.interfaces",
            "heritage_short.bootstrap",
            *FORBIDDEN_EXTERNAL_SDKS,
        ),
    )
    assert not violations, "\n".join(violations)


def test_workflow_layer_does_not_import_adapters_interfaces_infra_or_sdks() -> None:
    violations = _check_forbidden_imports(
        WORKFLOW_DIR,
        (
            "heritage_short.adapters",
            "heritage_short.infrastructure",
            "heritage_short.interfaces",
            "heritage_short.bootstrap",
            *FORBIDDEN_EXTERNAL_SDKS,
        ),
    )
    assert not violations, "\n".join(violations)


def test_bootstrap_does_not_import_inbound_interfaces() -> None:
    violations = _check_forbidden_imports(BOOTSTRAP_DIR, ("heritage_short.interfaces",))
    assert not violations, "\n".join(violations)
