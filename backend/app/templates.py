"""Agent templates: a ready agent (spec, tools, test cases) created in one click.

A template is a JSON file in app/templates/. Tool URLs may contain {{SETTING}} markers that the user fills in when
creating the agent (e.g. where an API runs). The first template comes from the ai-sre-agent project: its incident
triage agent, its four HTTP tools and 20 of its recorded incidents (regenerate with that repo's
scripts/export_agentforge_template.py and copy the file here).

Template test cases are created approved: they are curated ground truth (the incidents' known root causes), not
model-drafted guesses.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent / "templates"
MARKER = re.compile(r"\{\{([A-Z_]+)\}\}")


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    out = {}
    for p in sorted(HERE.glob("*.json")):
        t = json.loads(p.read_text())
        out[t["id"]] = t
    return out


def summary(t: dict) -> dict:
    return {"id": t["id"], "name": t["name"], "description": t["description"], "source": t.get("source"),
            "settings": t.get("settings", []), "tools": [x["name"] for x in t["spec"].get("tools", [])],
            "n_cases": len(t.get("cases", [])), "scorer": t.get("scorer", "judge"),
            "agent": t.get("agent", {"name": t["name"], "description": ""})}


def fill(t: dict, settings: dict[str, str]) -> dict:
    """The template's spec with every {{SETTING}} replaced (raises ValueError for a missing or unsafe value)."""
    values = {}
    for s in t.get("settings", []):
        v = str(settings.get(s["key"]) or s.get("default") or "").strip().rstrip("/")
        if not re.match(r"^https?://[^\s/{}]+(/[^\s{}]*)?$", v):
            raise ValueError(f"{s['label']}: enter an http(s) address, e.g. {s.get('default', 'https://api.example.com')}")
        values[s["key"]] = v

    def sub(text: str) -> str:
        return MARKER.sub(lambda m: values[m.group(1)] if m.group(1) in values else m.group(0), text)

    spec = json.loads(json.dumps(t["spec"]))
    for tool in spec.get("tools", []):
        tool["url"] = sub(tool["url"])
        left = MARKER.findall(tool["url"])
        if left:
            raise ValueError(f"template setting(s) not provided: {left}")
    return spec
