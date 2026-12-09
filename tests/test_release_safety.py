import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if ".venv" not in p.parts]
    return out.splitlines()


def test_repository_contains_no_case_data_or_answers() -> None:
    """Downloaded data stays local (gitignored); answers never ship with the starter."""
    tracked = _tracked()
    assert "case-set.json" not in tracked
    assert not [p for p in tracked if p.startswith(("inputs/", "outputs/", "mock-data/"))
                and not p.endswith(".gitkeep")]
    forbidden = {"oracles", "reference-outputs", "private-partitions.json", "mcp-access.json",
                 "expected.json"}
    assert not any(Path(p).name in forbidden or p.startswith("instructor/") for p in tracked)


def test_example_environment_has_no_real_key() -> None:
    content = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "sk-team-replace_me" in content
    assert content.count("sk-team-") == 1
