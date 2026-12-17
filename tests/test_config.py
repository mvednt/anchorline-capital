"""Configuration invariants.

.env.example is the only instruction anyone gets for setting this up, and it
is the kind of file that drifts silently: a setting gets renamed, the example
keeps the old name, and the next person to deploy spends an hour on a variable
the code stopped reading months ago. It had in fact drifted -- three Gmail
OAuth variables that no longer existed, an ANTHROPIC_API_KEY that was never a
setting at all, and no mention of the two keys the decision engine reads.
"""

from __future__ import annotations

import pathlib
import re

from anchorline.config import PAPER_TRADING_HOST, Settings

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Endpoints and model names: real settings, but tuning knobs rather than
# things a person has to supply, and listing them would bury the ones they do.
TUNEABLE = {
    "openrouter_base_url", "llm_model", "llm_timeout_seconds",
    "gemini_base_url", "gemini_model",
}


def _documented() -> set[str]:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    return {m.group(1).lower() for m in re.finditer(r"^([A-Z][A-Z0-9_]*)=", text, re.M)}


def test_every_setting_a_person_must_supply_is_documented():
    missing = set(Settings.model_fields) - TUNEABLE - _documented()
    assert not missing, f".env.example does not mention: {sorted(missing)}"


def test_env_example_invents_nothing():
    """The other direction, which is how the stale OAuth variables survived."""
    extra = _documented() - set(Settings.model_fields)
    assert not extra, f".env.example documents settings that do not exist: {sorted(extra)}"


def test_the_example_points_at_the_paper_endpoint():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert PAPER_TRADING_HOST in text
    assert "api.alpaca.markets/v2" not in text.replace(f"{PAPER_TRADING_HOST}/v2", "")


def test_execution_is_off_in_the_example():
    """Copying the example must not produce a config that places orders."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^EXECUTION_ENABLED=false$", text, re.M)


def test_the_workflows_set_every_secret_the_settings_need():
    """A setting the pipeline forgets to pass is a silent default in production.

    This is the failure the reusable workflow exists to prevent, so it is worth
    asserting rather than trusting.
    """
    pipeline = (ROOT / ".github/workflows/_pipeline.yml").read_text(encoding="utf-8")
    env_block = pipeline.split("steps:")[0]
    passed = {m.group(1).lower() for m in re.finditer(r"^      ([A-Z][A-Z0-9_]*):", env_block, re.M)}

    # The trading URL is deliberately absent: config.py refuses any host but
    # the paper endpoint, and leaving it unset means no secret can move it.
    expected = set(Settings.model_fields) - TUNEABLE - {
        "alpaca_trading_base_url", "alpaca_data_base_url",
    }
    assert not expected - passed, f"the pipeline never sets: {sorted(expected - passed)}"


# ---------------------------------------------------------------------------
# Workflow files
# ---------------------------------------------------------------------------

def _workflows() -> list[pathlib.Path]:
    return sorted((ROOT / ".github/workflows").glob("*.yml"))


def test_no_empty_expressions_in_the_workflows():
    """GitHub reads ${{ }} inside a `run:` block even in a shell comment.

    This is not hypothetical. A comment in _pipeline.yml explaining that the
    step avoided interpolation contained a literal empty pair, and GitHub
    rejected the whole file with "An expression was expected" -- the comment
    about the technique broke the thing it described. Neither YAML parsing nor
    the official workflow schema catches it, because both see a valid string.
    """
    problems = []
    for f in _workflows():
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"\$\{\{(.*?)\}\}", line):
                if not m.group(1).strip():
                    problems.append(f"{f.name}:{n}")
            if line.count("${{") != line.count("}}"):
                problems.append(f"{f.name}:{n} (unbalanced)")
    assert not problems, f"empty or unbalanced expressions at: {problems}"


def test_every_workflow_is_parseable_yaml():
    import yaml

    for f in _workflows():
        assert yaml.safe_load(f.read_text(encoding="utf-8")), f"{f.name} is empty"


def test_the_scheduled_workflows_can_be_run_by_hand():
    """R1 says unattended, but a pilot nobody can rehearse is a pilot nobody
    can fix at 19:00 on the evening it matters."""
    import yaml

    for f in _workflows():
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        triggers = d.get("on", d.get(True)) or {}
        if "schedule" in triggers:
            assert "workflow_dispatch" in triggers, f"{f.name} cannot be run by hand"
