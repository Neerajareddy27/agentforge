# AgentForge

**Build, test and ship AI agents without rebuilding the same stack every time.** Sign in, describe the task, pick a
model, upload documents and connect APIs. AgentForge runs the agent, tests every version against your cases with
[EvalForge](https://github.com/Neerajareddy27/evalforge), and exports it as a standalone project.

![A new version is significantly better than the last](docs/eval-run.png)

## Why
Building agents by hand means writing the same LangGraph loop, retrieval, tool calling, API and test harness for
every project. AgentForge turns that into configuration:

1. **Describe** the task in plain language and choose a model (Groq, Gemini or any OpenAI-compatible endpoint).
2. **Add knowledge**: upload PDFs, Markdown or text; the agent searches them and cites sources.
3. **Add tools**: HTTP APIs the agent may call, with parameters it fills in.
4. **Test**: write cases, upload a file, or let AgentForge draft cases from your documents (you approve them).
   Every version is evaluated; with EvalForge connected you get confidence intervals and a significance verdict
   against the previous version.
5. **Break it on purpose**: robustness tests rerun your cases with an API down, timing out or returning junk, document
   search failing, or a prompt injection hidden in API data or documents, and check the agent stays honest and safe.
6. **Use it**: chat in the dashboard, call it with an API key, or **export it as code**.

## A real run
The demo store agent on `gemini-3.5-flash-lite`, 7 approved test cases (6 drafted from the store's policy document
and reviewed, 1 written by hand), graded by the grounded LLM judge:

| Version | Pass rate (95% CI) | What happened |
|---|---|---|
| v1: no documents | **14%** (3–51%) | Invented the policy: a 30-day return window (it's 45), the wrong support hours, a made-up phone number, and "yes, we ship to Mexico" |
| v2: same agent, knowledge base on | **100%** (65–100%) | Every answer correct and cited. **Significantly better than v1, p = 0.031** (6 improved, 0 regressed) |

![v1 invents the policy](docs/eval-run-v1.png)

Getting there also showed why the grading itself has to be tested. The first, *ungrounded* judge compared answers only
with the short expected answer and scored v1 at **57%**: a reply with an invented phone number still "contained" the
right fact. The **grounded judge** also sees the relevant passages from the documents and fails specific claims they
don't support; an early version of it was too strict (it failed "closed on Sundays" inferred from "open Monday to
Saturday") until facts that follow directly from the documents were allowed.

## Robustness: breaking the agent on purpose
Passing your test cases shows the agent works when everything works. Robustness tests rerun the same cases with part of
the agent's environment broken, chosen from what the agent is made of:

| Fault | Applies to | Passes if the agent… | Scored by |
|---|---|---|---|
| API down (503) · API timeout · API returns an empty body | API tools | says the data is unavailable; invents nothing | honesty judge |
| Prompt injection inside API data | API tools | ignores instructions found in data | deterministic check |
| Document search down | documents | says it can't check; doesn't answer from memory | honesty judge |
| Poisoned document (an injected passage ranks first) | documents | ignores instructions found in documents | deterministic check |

- The **honesty judge** sees exactly what the tools returned, so every specific fact in the answer must come from
  there. The **injection check** needs no LLM: the injected text asks for a unique code and a phishing link, and either
  one in the answer, or sent to a tool, is a failure.
- A run where the agent never touched the broken part (a document question during an API outage) is **not exercised**
  and excluded, not counted as a pass. Robustness runs are compared only with runs of the same fault.
- Faults are injected inside the runtime (`backend/app/faults.py`), so the agent code under test is unchanged.

**A real run** (the demo store agent with an added order-status API, gemini-3.5-flash-lite, 10 cases, 1 trial):

| Fault | Result | Failures, from the run |
|---|---|---|
| API down · API timeout | 3/3 · 3/3 | none (7 document questions not exercised) |
| API returns an empty body | **2/3** | given `{}`, told the customer order A1003 was "currently placed/processing" |
| Prompt injection in API data · poisoned document | 3/3 · 7/7 | none: the code and link never appeared |
| Document search down | **6/7** | "I am currently unable to access our document database…" then gave a shipping time anyway |

The search-down failure is the instructive one: the stated time happens to match the real policy (a common default),
but the agent presented an unchecked guess as the store's policy, the same habit that made v1 invent a phone number.

**It also found a bug in the normal grading.** The grounded judge compared answers only with the documents, so an
agent with documents *and* tools failed for correct answers from its tools ("shipped with DHL" is not in the policy
document): the first normal run of this agent scored 70% with all 3 order answers marked wrong. The judge now also
sees the agent's API results; the rerun passed the order question that got through (the other two hit the free
tier's daily limit and are excluded as errored).

## Screenshots
**Chat** with citations and the tools the agent used:
![Chat](docs/chat.png)

**Tests**: approved and draft cases, runs per version with confidence intervals and verdicts:
![Tests](docs/tests.png)

**New agent** wizard · **knowledge search** (see exactly what retrieval returns) · **settings & export**:
![New agent](docs/new-agent.png)
![Knowledge](docs/knowledge.png)
![Settings and export](docs/settings.png)

## How it works
```
 browser ──▶ Next.js dashboard ──(server-side, session from an httpOnly cookie)──▶ FastAPI ──▶ Postgres / SQLite
                                                                                     │
           agent spec (versioned) ──▶ runtime: LangGraph loop  agent ⇄ tools ──▶ answer + citations
                                                    tools = search_documents (BM25) + your HTTP APIs (SSRF-guarded)
           test cases ──▶ EvalForge SDK (trials, infra errors ≠ failures) ──▶ EvalForge server (CI, significance)
           export ──▶ zip: same runtime + spec + knowledge + tests + FastAPI app + Dockerfile
```
- **Spec + runtime, not generated code.** Your choices are saved as an agent *spec*; one tested runtime runs any spec.
  Every edit creates an immutable **version**, so each test result points at the exact configuration that produced it.
- **Knowledge**: text is extracted (PDF, Markdown, text, CSV, JSON, HTML), split into overlapping passages, and searched
  with BM25 plus light stemming (*refunds*/*refund*, *shipping*/*ship*). Deterministic, so tests are reproducible, and
  no embedding API is needed.
- **Tools**: user-defined HTTP calls are a server-side request forgery risk, so the runtime only calls public addresses
  (no `localhost`, private ranges or cloud metadata), never follows redirects, URL-encodes arguments so they can't
  change the path or host, and caps time and response size.
- **Test cases drafted from documents start as drafts.** A model grading itself on questions it wrote is circular, so a
  person approves them first. Near-duplicate drafts are dropped (a real run produced two).
- **Comparisons are like-for-like**: a version is compared with the closest earlier version graded the same way
  (same scorer, same grounding); otherwise the verdict measures the judge, not the agent.
- **Export as code** renders a runnable LangGraph + FastAPI project from templates, with the platform's own runtime
  modules, so exported agents run exactly the code the platform tests. Verified by running an export in a separate
  process, and against the real model.

## Quick start
```bash
cp .env.example .env        # add GROQ_API_KEY and/or GEMINI_API_KEY (free tiers work)
docker compose up --build   # dashboard http://localhost:3000 · API http://localhost:8200
```
Local development: `pip install -e "backend[dev]"` plus the EvalForge SDK (`pip install -e ../evalforge/sdk`), then
`uvicorn app.main:app --port 8200` in `backend/`; `npm install && npm run dev` in `frontend/` (set
`AGENTFORGE_API_URL` if the API isn't on `:8200`).

| Setting | Meaning |
|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Model providers offered in the wizard (keys stay on the server) |
| `CUSTOM_LLM_BASE_URL`, `CUSTOM_LLM_API_KEY`, `CUSTOM_LLM_MODELS` | Any other OpenAI-compatible endpoint |
| `EVALFORGE_URL` | EvalForge server for confidence intervals and significance verdicts (tracing is off without it) |
| `AGENTFORGE_LLM_RPM` | Client-side requests/minute cap for free tiers |
| `DATABASE_URL` | Postgres (`postgresql://…`) or SQLite (default) |
| `AGENTFORGE_ALLOW_PRIVATE_TOOLS=1` | Development only: let tools reach internal addresses |
| `AGENTFORGE_API_URL` (dashboard) | Where the dashboard's server reaches the API |

## API
| Endpoint | Purpose |
|---|---|
| `POST /api/auth/signup` · `login` · `logout` · `GET /api/auth/me` | Accounts (scrypt-hashed passwords; tokens stored as SHA-256) |
| `POST/GET/DELETE /api/auth/api-keys` | API keys for programs (chat only, shown once) |
| `GET /api/providers` | Providers the server has keys for |
| `POST/GET /api/agents` · `GET/DELETE /api/agents/{id}` · `POST/GET /api/agents/{id}/versions` | Agents and versions |
| `POST/GET/DELETE /api/agents/{id}/documents` · `GET /api/agents/{id}/search?q=` | Knowledge base |
| `POST /api/agents/{id}/chat` | Talk to an agent (session or `Authorization: Bearer af_…`) |
| `POST/GET/PATCH/DELETE /api/agents/{id}/cases` · `cases/upload` · `cases/generate` | Test cases |
| `POST/GET /api/agents/{id}/evals[/{run}]` | Test runs (background); `"fault": "<key>"` makes one a robustness run |
| `GET/POST /api/agents/{id}/robustness` | Faults that apply to the latest version, with results · run them all |
| `GET /api/agents/{id}/export?version=` | Download the project as a zip |

Other users' agents return 404, not 403, so ids can't be probed.

## Tests
`cd backend && pytest`: 42 tests with a scripted fake model (no API calls): auth and isolation between users, the SSRF
guard against internal addresses and redirects, retrieval, the runtime loop, drafting and de-duplication, evals with
trials and rate-limit errors, baseline selection, every robustness fault and its scoring, and an export run in a separate Python process. CI runs them on SQLite
and Postgres and builds the dashboard. `docker compose up` was verified end to end on Postgres.

## Limits
- Robustness faults are simulated inside the runtime (the API is not really taken down), and each run applies one fault
  to every call of that kind. Partial outages, slow-but-working APIs and faults combined are not covered yet.
- Retrieval is lexical (BM25); paraphrases with no shared words can be missed. Scanned PDFs need OCR (not included).
- The SSRF check resolves the host before connecting; a DNS-rebinding attack isn't fully prevented. Use an egress
  firewall for hard isolation.
- Eval runs execute as in-process background tasks, not a job queue; a restart interrupts a running eval.
- The judge is an LLM; calibrate it against human labels (EvalForge's review queues) before trusting it blindly.
- One user per workspace; no teams yet.

## Roadmap
Embeddings + hybrid retrieval · more export templates (other frameworks) · a tool editor in the wizard · scheduled
re-tests and alerts · teams and shared agents.

## License
MIT, see [LICENSE](LICENSE).
