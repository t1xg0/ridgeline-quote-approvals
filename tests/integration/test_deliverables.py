import json
import shutil
import subprocess

from app.core.config import ROOT


def test_isolated_cli_entry_point_works_outside_repository(tmp_path):
    # Validate packaging independently of the developer virtualenv's editable path hooks.
    executable = shutil.which("uv")
    assert executable is not None, "Install uv as documented in README.md"
    result = subprocess.run(
        [
            executable,
            "run",
            "--project",
            str(ROOT),
            "--locked",
            "--isolated",
            "--no-dev",
            "ridgeline",
            "--help",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "--as-of" in result.stdout


def test_checked_in_output_matches_processed_samples(processed):
    assert json.loads((ROOT / "outputs/routing_results.json").read_text()) == processed


def test_readme_has_required_heading_order():
    headings = [
        line for line in (ROOT / "README.md").read_text().splitlines() if line.startswith("#")
    ]
    assert headings == [
        "# Ridgeline Quote Approvals",
        "## Repository",
        "## How to Run",
        "## Approach",
        "## Reliability",
        "## Production",
    ]
