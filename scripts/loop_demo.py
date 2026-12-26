"""The whole build → watch → improve loop across AgentForge and EvalForge, against running servers, with a real model.

    python scripts/loop_demo.py --agentforge http://localhost:8200 --evalforge http://localhost:8123

1. Build:   create a returns-policy agent (v1, answers from its document) and turn on live monitoring. The policy's
            window is 45 days on purpose: without the document, models guess the common 30.
2. Watch:   send real chats; EvalForge receives them as traces and a monitor scores each one.
3. Regress: save v2 with the knowledge base switched off by mistake; chat again. EvalForge compares the versions on
            real traffic.
4. Review:  a reviewer marks v2's wrong answers in EvalForge, with the correct answer. (This script plays the
            reviewer and says so: it fails answers missing "45 days". In real use a person does this.)
5. Improve: AgentForge imports the reviewed failures as draft test cases; they are approved, v2 is tested against
            them (fails), v3 turns knowledge back on and is tested (passes).

Needs: AgentForge with EVALFORGE_URL pointing at the EvalForge server and a model key. A run makes about 60 model
calls (fine on a free tier). Signs up a throwaway user unless AF_EMAIL/AF_PASSWORD are set. Prints every number.
"""

import argparse
import os
import secrets
import sys
import time

import httpx

POLICY = """# Returns policy
Items can be returned within 45 days of delivery for a full refund. A receipt or order number is required.
Sale items are final sale and cannot be returned. Refunds go to the original payment method within 5 business days.
"""
QUESTIONS = ["How long do I have to return a jacket?", "What's your refund window?", "Can I return shoes after three weeks?",
             "How many days do I have to send something back?", "Is there a deadline for returns?",
             "I bought a gift two weeks ago, can it still be returned?", "When does my return period end?",
             "How long is the return window for electronics?"]
CORRECT = "Within 45 days of delivery, with a receipt or order number."
INSTRUCTIONS = "You answer customer questions about the store's returns policy. Use the policy document; be brief."


def step(n, text):
    print(f"\n[{n}] {text}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agentforge", default="http://localhost:8200")
    ap.add_argument("--evalforge", default="http://localhost:8123")
    ap.add_argument("--provider", default="groq")
    ap.add_argument("--model", default="openai/gpt-oss-120b")
    a = ap.parse_args()
    af = httpx.Client(base_url=a.agentforge, timeout=180)
    ef = httpx.Client(base_url=a.evalforge, timeout=60)

    email, password = os.getenv("AF_EMAIL"), os.getenv("AF_PASSWORD")
    if email and password:
        tok = af.post("/api/auth/login", json={"email": email, "password": password}).raise_for_status().json()["token"]
    else:
        tok = af.post("/api/auth/signup", json={"email": f"loop-{secrets.token_hex(4)}@example.test",
                                                "password": secrets.token_urlsafe(16)}).raise_for_status().json()["token"]
    af.headers["Authorization"] = f"Bearer {tok}"
    spec = {"instructions": INSTRUCTIONS, "model": {"provider": a.provider, "model": a.model},
            "knowledge": {"enabled": True, "top_k": 2}}

    step(1, "Build: agent v1 answers from its policy document; live monitoring on")
    agent = af.post("/api/agents", json={"name": f"Returns helper {secrets.token_hex(2)}", "spec": spec}).raise_for_status().json()
    aid = agent["id"]
    af.post(f"/api/agents/{aid}/documents", files={"file": ("policy.md", POLICY, "text/markdown")}).raise_for_status()
    t = af.put(f"/api/agents/{aid}/tracing", json={"enabled": True})
    if t.status_code != 200:
        sys.exit(f"cannot turn on live monitoring: {t.text} (is EVALFORGE_URL set on the AgentForge server?)")
    inst = t.json()["instance"]  # this installation's id: EvalForge keeps installations' agent #N apart
    name = f"states the 45-day window ({agent['name']})"
    m = ef.post("/api/monitors", json={"name": name, "scorer": "contains", "params": {"text": "45 days"},
                                       "span_name": "agentforge.chat",  # this agent only: the check is about its policy
                                       "attr": {"agentforge.instance": inst, "agentforge.agent.id": str(aid)}}
                ).raise_for_status().json()
    print(f"    agent #{aid}, EvalForge monitor #{m['id']} ({name})")

    def chat_all(version_label):
        for q in QUESTIONS:
            r = af.post(f"/api/agents/{aid}/chat", json={"message": q})
            ans = r.json().get("answer", r.text) if r.status_code == 200 else f"HTTP {r.status_code}: {r.text[:120]}"
            print(f"    {version_label} · {q[:48]:<48} → {ans.strip().splitlines()[0][:70] if ans.strip() else '(empty)'}")

    step(2, "Watch: real chats on v1")
    chat_all("v1")

    step(3, "Regress: v2 switches the knowledge base off by mistake; real chats on v2")
    af.post(f"/api/agents/{aid}/versions", json={"spec": {**spec, "knowledge": {"enabled": False}},
                                                 "note": "simplify setup"}).raise_for_status()
    chat_all("v2")
    time.sleep(8)  # traces are exported in batches
    g = ef.get(f"/api/monitors/{m['id']}/groups", params={"by": "agentforge.agent.version"}).raise_for_status().json()
    for x in g["groups"]:
        print(f"    EvalForge: v{x['value']} passed {x['passed']}/{x['n']} real chats ({x['pass_rate']:.0%})")
    if g["comparison"]:
        c = g["comparison"]
        print(f"    EvalForge verdict: v{c['latest']} vs v{c['previous']}: {c['verdict']} (Fisher exact p = {c['p_value']:.4f})")

    step(4, "Review: failures of this agent go to a review queue; the script plays the reviewer")
    q = ef.post("/api/review-queues", json={"name": f"review {agent['name']} {secrets.token_hex(2)}", "source_type": "monitor",
                                            "source_id": m["id"], "mode": "failures", "size": 50,
                                            "attr": {"agentforge.instance": inst, "agentforge.agent.id": str(aid)}})
    if q.status_code == 422:
        print("    nothing failed: no review needed (the model answered everything right without its documents)")
        return
    q = q.raise_for_status().json()
    items = ef.get(f"/api/review-queues/{q['id']}/items").raise_for_status().json()
    for it in items:
        ef.post(f"/api/review-items/{it['id']}/label", json={
            "label": "fail", "reviewer": "loop_demo.py (simulated reviewer)",
            "note": "does not state the 45-day window", "correct_answer": CORRECT}).raise_for_status()
    print(f"    {len(items)} answers marked wrong, each with the correct answer")

    step(5, "Improve: import into AgentForge as drafts, approve, test v2, fix as v3, test again")
    pending = af.get(f"/api/agents/{aid}/cases/from-evalforge").raise_for_status().json()
    imp = af.post(f"/api/agents/{aid}/cases/from-evalforge").raise_for_status().json()
    print(f"    AgentForge saw {pending['pending']} reviewed failures; imported {imp['imported']} as drafts "
          f"({imp['skipped_duplicates']} near-duplicate{'' if imp['skipped_duplicates'] == 1 else 's'} skipped)")
    for c in af.get(f"/api/agents/{aid}/cases").raise_for_status().json():
        af.patch(f"/api/agents/{aid}/cases/{c['id']}", json={"approved": True, "expected": "45 days"})

    def test(version):
        r = af.post(f"/api/agents/{aid}/evals", json={"scorer": "contains", "version": version}).raise_for_status().json()
        for _ in range(120):
            run = af.get(f"/api/agents/{aid}/evals/{r['id']}").json()
            if run["status"] in ("done", "failed"):
                break
            time.sleep(3)
        rate = f"{run['pass_rate']:.0%}" if run["pass_rate"] is not None else "—"
        sm = run.get("summary") or {}
        errored = sm.get("errored_runs") or 0
        print(f"    v{run['version']} test run #{run['id']}: {run['status']}, pass rate {rate} on "
              f"{sm.get('n_scored_cases', run['n_cases'])} scored cases"
              + (f" ({errored} not scored: rate limits or timeouts, excluded)" if errored else "")
              + (f" ({run['error']})" if run["error"] else ""))
        return run

    test(2)
    af.post(f"/api/agents/{aid}/versions", json={"spec": spec, "note": "knowledge base back on"}).raise_for_status()
    test(3)
    print(f"\nDone. AgentForge agent #{aid}; EvalForge monitor #{m['id']}, review queue #{q['id']}.")


if __name__ == "__main__":
    main()
