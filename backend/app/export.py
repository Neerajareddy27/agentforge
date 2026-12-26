"""'Export as code': render a standalone, runnable project from an agent version. Deterministic: templates plus
copies of the platform's own runtime modules, so an exported agent runs exactly the code the platform tests."""

import io
import json
import re
import zipfile
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .spec import AgentSpec, providers

HERE = Path(__file__).parent
RUNTIME_MODULES = ["spec.py", "knowledge.py", "http_tools.py", "faults.py", "telemetry.py", "runtime.py"]  # faults: inert unless a robustness test turns one on
REQUIREMENTS = """langgraph>=0.2
openai>=1.60
httpx>=0.27
pydantic>=2.6
fastapi>=0.110
uvicorn[standard]>=0.29
python-dotenv>=1.0
"""

_env = Environment(loader=FileSystemLoader(HERE / "export_templates"), undefined=StrictUndefined,
                   keep_trailing_newline=True)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "agent"


def build_zip(name: str, description: str, version: int, spec: AgentSpec, chunks: list[dict],
              cases: list[dict]) -> tuple[str, bytes]:
    slug = slugify(name)
    key_env = providers().get(spec.model.provider, {}).get("key_env", "LLM_API_KEY")
    ctx = dict(name=name, description=description, version=version, spec=spec, kind=spec.kind, slug=slug,
               key_env=key_env, n_chunks=len(chunks) if spec.knowledge.enabled else 0,
               documents=sorted({c["document"] for c in chunks}), n_cases=len(cases),
               example_question=(cases[0]["input"] if cases else "Hello!").replace('"', "'"))
    root = f"{slug}/"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def put(path: str, text: str) -> None:
            z.writestr(root + path, text)

        put("README.md", _env.get_template("README.md.j2").render(**ctx))
        put("app.py", _env.get_template("app.py.j2").render(**ctx))
        put("Dockerfile", _env.get_template("Dockerfile.j2").render(**ctx))
        put("requirements.txt", REQUIREMENTS + ("fastembed>=0.4\n" if spec.knowledge.enabled and chunks else ""))
        put(".env.example", f"{key_env}=\n# optional: client-side requests/minute cap for free tiers\nAGENTFORGE_LLM_RPM=\n")
        put(".gitignore", ".env\n.venv/\n__pycache__/\n")
        put("agent/__init__.py", _env.get_template("agent_init.py.j2").render(**ctx))
        put("agent/__main__.py", _env.get_template("agent_main.py.j2").render(**ctx))
        for mod in RUNTIME_MODULES:
            put(f"agent/{mod}", (HERE / mod).read_text())
        put("agent/spec.json", json.dumps(spec.model_dump(), indent=2))
        if spec.knowledge.enabled and chunks:
            put("agent/knowledge.json", json.dumps(
                [{"text": c["text"], "document": c["document"], "idx": c["idx"]} for c in chunks], indent=1))
        put("tests/cases.jsonl", "".join(json.dumps({"input": c["input"], "expected": c["expected"]}) + "\n" for c in cases))
        put("tests/run_eval.py", _env.get_template("run_eval.py.j2").render(**ctx))
    return f"{slug}-v{version}.zip", buf.getvalue()
