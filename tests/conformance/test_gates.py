"""The conformance suite is the gate; no LLM anywhere in it."""

from pathlib import Path

from conformance._gates import imports_of

ROOT = Path(__file__).resolve().parents[2]

DOMAIN_LAYERS = ("ai", "application", "infrastructure", "interfaces")
CONFORMANCE_FORBIDDEN = ("ai", "interfaces", "httpx", "openai")


def test_domain_imports_no_outer_layers() -> None:
    imports = imports_of([str(ROOT / "src/domain")])
    offenders = {
        relpath: names & set(DOMAIN_LAYERS)
        for relpath, names in imports.items()
        if names & set(DOMAIN_LAYERS)
    }
    assert not offenders, offenders


def test_conformance_imports_no_llm() -> None:
    imports = imports_of([str(ROOT / "tests/conformance")])
    offenders = {
        relpath: names & set(CONFORMANCE_FORBIDDEN)
        for relpath, names in imports.items()
        if names & set(CONFORMANCE_FORBIDDEN)
    }
    assert not offenders, offenders


def test_gate_catches_a_seeded_violation(tmp_path: Path) -> None:
    module = tmp_path / "leaky.py"
    module.write_text("import ai.models\n", encoding="utf-8")
    imports = imports_of([str(tmp_path)])
    assert imports["leaky.py"] == {"ai"}
