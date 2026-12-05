"""Structure check for .github/dependabot.yml (release hygiene, V6C slice A).

Offline and read-only: it parses the file and checks that every update entry points at a directory that really
holds the manifest its ecosystem needs. It does not talk to GitHub and cannot prove Dependabot accepts the file
(GitHub validates it when it is pushed -- see the Dependabot tab then).
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG = REPO_ROOT / ".github" / "dependabot.yml"

# ecosystem -> files that must exist in the configured directory
REQUIRED_FILES = {
    "pip": ["requirements.txt"],
    "npm": ["package.json", "package-lock.json"],
    "docker": ["Dockerfile"],
    "github-actions": [],  # checked separately: needs at least one workflow file
}
EXPECTED = {("pip", "/backend"), ("npm", "/frontend-react"), ("docker", "/backend"), ("github-actions", "/")}
MAX_OPEN_PRS = 3


@pytest.fixture(scope="module")
def updates():
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert data["version"] == 2
    return data["updates"]


def test_expected_ecosystems_and_directories_exactly(updates):
    assert {(u["package-ecosystem"], u["directory"]) for u in updates} == EXPECTED


def test_no_duplicate_ecosystem_directory_pairs(updates):
    pairs = [(u["package-ecosystem"], u["directory"]) for u in updates]
    assert len(pairs) == len(set(pairs))


def test_every_directory_holds_the_manifest_its_ecosystem_needs(updates):
    for u in updates:
        base = REPO_ROOT / u["directory"].lstrip("/")
        assert base.is_dir(), f"{u['directory']} does not exist"
        for name in REQUIRED_FILES[u["package-ecosystem"]]:
            assert (base / name).is_file(), f"{u['directory']}/{name} missing for {u['package-ecosystem']}"
        if u["package-ecosystem"] == "github-actions":
            assert list((REPO_ROOT / ".github" / "workflows").glob("*.yml")), "no workflow file to update"


def test_weekly_and_low_pr_limit(updates):
    for u in updates:
        assert u["schedule"]["interval"] == "weekly"
        assert 1 <= u["open-pull-requests-limit"] <= MAX_OPEN_PRS


def test_python_and_npm_updates_are_grouped(updates):
    for u in updates:
        if u["package-ecosystem"] in ("pip", "npm"):
            assert u.get("groups"), f"{u['package-ecosystem']} updates must be grouped"


def test_playwright_stays_a_manual_pin(updates):
    pip = next(u for u in updates if u["package-ecosystem"] == "pip")
    assert {"dependency-name": "playwright"} in pip["ignore"]
    requirements = (REPO_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
    assert "playwright==" in requirements, "the exact Playwright pin this ignore rule protects is gone"


def test_docker_digest_pin_is_the_same_on_every_from_line():
    dockerfile = (REPO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    froms = [line for line in dockerfile.splitlines() if line.startswith("FROM ")]
    digests = {line.split("@", 1)[1].split()[0] for line in froms if "@sha256:" in line}
    assert len(froms) >= 2 and len(digests) == 1, "every FROM line must carry the same digest"
