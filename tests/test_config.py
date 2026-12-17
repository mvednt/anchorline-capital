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
