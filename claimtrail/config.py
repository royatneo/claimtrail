"""Configuration. Everything personal lives in ~/.claimtrail/config.toml, never in the repo."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

HOME_DIR = Path(os.environ.get("CLAIMTRAIL_HOME", Path.home() / ".claimtrail")).expanduser()
CONFIG_PATH = HOME_DIR / "config.toml"

EXAMPLE = '''# claimtrail settings. This file stays on your machine.

# Which agent reads receipts and maps form fields: "auto", "claude" or "codex".
# Both use the login you already have in that CLI (claude /login, codex login).
agent = "auto"
# Optional model override passed to the CLI, e.g. "sonnet" or "gpt-5".
model = ""

# Your company's claim form (Microsoft Forms or Google Forms link).
form_url = ""

# Where the ledger and receipt images are kept (default: inside ~/.claimtrail).
# data_dir = "~/.claimtrail/data"
# media_dir = "~/.claimtrail/receipts"
# Also write a Markdown copy of the ledger (handy for Obsidian).
markdown_view = false

[claimant]
name = ""
employee_code = ""
email = ""
manager = ""
department = ""

[policy]
# Currency your salary is paid in.
local_currency = "INR"
# Tools you may claim without extra approval (lower case). Empty list = no check.
approved_tools = []
# Monthly spend bands in USD: [limit, label]. The last limit can be a huge number.
# Example: bands = [[100, "no extra approval"], [500, "manager approval"], [1e12, "exception approval"]]
bands = [[1e12, "no limit set"]]
# Claim by this day of the month after paying.
claim_day = 25
# Payout expected by this day of the month after claiming.
pay_day = 10
'''


@dataclass
class Policy:
    local_currency: str = "INR"
    approved_tools: list[str] = field(default_factory=list)
    bands: list[list] = field(default_factory=lambda: [[1e12, "no limit set"]])
    claim_day: int = 25
    pay_day: int = 10


@dataclass
class Config:
    agent: str = "auto"
    model: str = ""
    form_url: str = ""
    data_dir: Path = HOME_DIR / "data"
    media_dir: Path = HOME_DIR / "receipts"
    markdown_view: bool = False
    claimant: dict = field(default_factory=dict)
    policy: Policy = field(default_factory=Policy)

    @property
    def browser_profile(self) -> Path:
        return HOME_DIR / "browser"


def ensure_config() -> Path:
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(EXAMPLE)
    return CONFIG_PATH


def load() -> Config:
    ensure_config()
    raw = tomllib.loads(CONFIG_PATH.read_text())
    pol = raw.get("policy", {})
    return Config(
        agent=raw.get("agent", "auto"),
        model=raw.get("model", ""),
        form_url=raw.get("form_url", ""),
        data_dir=Path(raw.get("data_dir", str(HOME_DIR / "data"))).expanduser(),
        media_dir=Path(raw.get("media_dir", str(HOME_DIR / "receipts"))).expanduser(),
        markdown_view=bool(raw.get("markdown_view", False)),
        claimant=raw.get("claimant", {}),
        policy=Policy(
            local_currency=pol.get("local_currency", "INR"),
            approved_tools=[t.lower() for t in pol.get("approved_tools", [])],
            bands=pol.get("bands", [[1e12, "no limit set"]]),
            claim_day=int(pol.get("claim_day", 25)),
            pay_day=int(pol.get("pay_day", 10)),
        ),
    )
