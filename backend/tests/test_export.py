import io
import json
import subprocess
import sys
import zipfile

from conftest import SPEC, signup

from test_api import POLICY

TOOL = {"name": "order_status", "description": "Look up an order by id", "url": "https://api.example.com/orders/{order_id}",
        "params": [{"name": "order_id", "description": "the order number"}]}


def test_exported_project_runs_on_its_own(client, tmp_path):
    h = signup(client)
    spec = {**SPEC, "tools": [TOOL]}
    aid = client.post("/api/agents", headers=h, json={"name": "Northwind Support", "description": "policy bot", "spec": spec}).json()["id"]
    client.post(f"/api/agents/{aid}/documents", headers=h, files={"file": ("policy.md", POLICY, "text/markdown")})
    client.post(f"/api/agents/{aid}/cases", headers=h, json={"input": "Refund window?", "expected": "30 days"})
    r = client.get(f"/api/agents/{aid}/export", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'filename="northwind-support-v1.zip"' in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for f in ["README.md", "app.py", "Dockerfile", "requirements.txt", ".env.example", "agent/__init__.py", "agent/runtime.py",
              "agent/spec.json", "agent/knowledge.json", "tests/cases.jsonl", "tests/run_eval.py"]:
        assert f"northwind-support/{f}" in names, f
    readme = z.read("northwind-support/README.md").decode()
    assert "GROQ_API_KEY" in readme and "`order_status`" in readme and 'python -m agent "Refund window?"' in readme
    z.extractall(tmp_path)
    proj = tmp_path / "northwind-support"

    # run the exported agent in a separate interpreter, with only the project on the path
    script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from agent import load_agent
from agent.runtime import ScriptedLLM, tool_call
llm = ScriptedLLM([tool_call("search_documents", query="refund"), {"role": "assistant", "content": "30 days [policy.md]"}])
out = load_agent(llm=llm).run("What is the refund window?")
names = [t["function"]["name"] for t in llm.calls[0][1]]
print(json.dumps({"answer": out["answer"], "cites": [c["document"] for c in out["citations"]], "tools": names}))
"""
    res = subprocess.run([sys.executable, "-c", script, str(proj)], capture_output=True, text=True, timeout=120,
                         cwd=tmp_path, env={"PATH": "/usr/bin:/bin", "GROQ_API_KEY": "x"})
    assert res.returncode == 0, res.stderr[-2000:]
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out == {"answer": "30 days [policy.md]", "cites": ["policy.md"], "tools": ["search_documents", "order_status"]}
    # the generated FastAPI app and eval script at least compile
    for f in ["app.py", "tests/run_eval.py"]:
        compile((proj / f).read_text(), f, "exec")


def test_export_permissions_and_versions(client):
    ana, bob = signup(client), signup(client, "bob@example.com")
    aid = client.post("/api/agents", headers=ana, json={"name": "x", "spec": SPEC}).json()["id"]
    assert client.get(f"/api/agents/{aid}/export", headers=bob).status_code == 404
    assert client.get(f"/api/agents/{aid}/export?version=5", headers=ana).status_code == 404
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/agents/{aid}/export", headers=ana).content))
    assert not any(n.endswith("knowledge.json") for n in z.namelist())  # no documents uploaded
    spec = json.loads(z.read("x/agent/spec.json"))
    assert spec["model"]["model"] == "openai/gpt-oss-120b"
