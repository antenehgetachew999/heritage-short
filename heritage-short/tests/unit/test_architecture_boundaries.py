import ast
from pathlib import Path

APPLICATION_DIR = Path("src/heritage_short/application")


def test_application_layer_does_not_import_adapters() -> None:
    violations: list[str] = []

    for py_file in APPLICATION_DIR.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("heritage_short.adapters"):
                    violations.append(f"{py_file}:{node.lineno} imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("heritage_short.adapters"):
                        violations.append(f"{py_file}:{node.lineno} imports {alias.name}")

    assert not violations, "\n".join(violations)
