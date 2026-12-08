"""The generator plays the observed system and must not depend on DQ-RCA (ADR-0016)."""

import ast
from pathlib import Path

GENERATOR = Path(__file__).resolve().parents[3] / "src" / "dq_rca" / "generator"


def _imports(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_generator_imports_nothing_from_the_dq_rca_core() -> None:
    offending = {
        f"{path.name}: {module}"
        for path in GENERATOR.glob("*.py")
        for module in _imports(path)
        if module.startswith("dq_rca") and not module.startswith("dq_rca.generator")
    }
    assert not offending
