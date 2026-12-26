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
3. **Add tools**: HTTP APIs the agent may call, with parameters it fills in. A form editor checks the definition as you
   type and has a **Test this call** button that makes one real request through the same safety checks the agent uses
   and shows exactly what the agent would read (JSON editing is still there for power users).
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

## The whole loop with EvalForge: build → watch → improve
`scripts/loop_demo.py` runs it against live AgentForge and EvalForge servers with a real model. One run with
`openai/gpt-oss-120b` on Groq's free tier (about 60 model calls):

| Step | What happened |
|---|---|
| Build | Returns-policy agent v1 answers from its document (a **45**-day window); live monitoring on |
| Watch | 8 real chats → EvalForge monitor "states the 45-day window": **8/8** |
| Regress | v2 switches the knowledge base off by mistake. Without the document the model guesses the usual 30 days: **0/8**. EvalForge, per version on real traffic: **v2 is worse, p = 0.0002** (Fisher exact) |
| Review | 8 wrong answers marked in EvalForge with the correct answer (the script plays the reviewer and says so) |
| Improve | AgentForge imports **7** as draft cases (1 near-duplicate skipped); approved; **v2 0/7**; v3 (knowledge back on) **4/4 scored**. The other 3 hit Groq's free-tier daily request limit (100/day): recorded as *errored* and excluded, not counted as failures. With 4 paired cases the change is "not significant" (p = 0.125); the exact test needs at least 6 cases that change |

The first run of this script found two real problems that unit tests had missed: test runs failed whenever EvalForge
was connected (fixed), and the model writes "45 days" with a narrow no-break space, so plain text matching scored
correct answers as wrong. Matching now normalises Unicode spacing and dashes, in AgentForge and EvalForge.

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
                                                    tools = search_documents (BM25 + embeddings) + your HTTP APIs (SSRF-guarded)
           test cases ──▶ EvalForge SDK (trials, infra errors ≠ failures) ──▶ EvalForge server (CI, significance)
           live chats (opt-in) ──▶ OpenTelemetry OTLP ──▶ EvalForge monitors ──▶ failed reviews back as draft test cases
           export ──▶ zip: same runtime + spec + knowledge + tests + FastAPI app + Dockerfile
```
- **Spec + runtime, not generated code.** Your choices are saved as an agent *spec*; one tested runtime runs any spec.
  Every edit creates an immutable **version**, so each test result points at the exact configuration that produced it.
- **Knowledge**: text is extracted (PDF, Markdown, text, CSV, JSON, HTML) and split into overlapping passages. Search is
  **hybrid**: BM25 with light stemming finds exact words, names and codes; a small local embedding model
  ([bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) via fastembed, 65 MB, CPU) finds passages that
  mean the same thing in other words. The two rankings are merged with reciprocal rank fusion. No embedding API, no key
  and no quota; vectors are stored when a document is uploaded (older documents are backfilled once). Without the model
  (or with `AGENTFORGE_EMBEDDINGS=0`) search falls back to BM25 alone. See [Better search](#better-search-measured).
- **Tools**: user-defined HTTP calls are a server-side request forgery risk, so the runtime only calls public addresses
  (no `localhost`, private ranges or cloud metadata), never follows redirects, URL-encodes arguments so they can't
  change the path or host, and caps time and response size.
- **Test cases drafted from documents start as drafts.** A model grading itself on questions it wrote is circular, so a
  person approves them first. Near-duplicate drafts are dropped (a real run produced two).
- **Templates.** "Start from a template" creates a ready agent: spec, tools and approved test cases. The first one is
  **Incident triage (SRE)** from [ai-sre-agent](https://github.com/Neerajareddy27/ai-sre-agent): its prompt, four HTTP
  tools over that project's incident API (logs, metrics, deploys, health) and 20 recorded incidents with known root
  causes, graded exactly (`Root cause: <category>`). The robustness faults apply to it like any agent (metrics API down,
  an injection in log lines). Checked with the real model on Groq: 2 of 3 incidents right through the template's tools,
  every model call and token count visible in EvalForge.
- **Live monitoring over OpenTelemetry.** Turn it on per agent and each real chat becomes a trace: the question and
  answer, the agent's id, name and version, one span per model call (GenAI conventions: model, token usage) and one per
  tool call (arguments, result). It's standard OTLP, so EvalForge or any OpenTelemetry backend can receive it. Off by
  default (chats can hold personal data); test runs are never sent as live traffic. Export is batched in the background,
  so a slow collector never slows a chat. Checked against a real EvalForge server: the chat arrived as one trace with the
  same trace id the chat response returned.
- **Bad answers from real chats come back as test cases.** In EvalForge, monitors flag suspicious live answers and a
  person reviews them; an answer marked wrong, with the correct answer, appears on the agent's Tests page and imports
  as a **draft** case (question, correct answer, what the agent said, which version said it). AgentForge pulls them
  from `EVALFORGE_URL`, so EvalForge holds no AgentForge credentials. Each reviewed answer is offered once, and
  near-duplicates of existing cases are skipped. Checked end to end: three answers marked wrong in EvalForge became
  draft cases; v2 failed them, a fixed v3 passed.
- **Test runs survive restarts.** Queueing a run saves it and a queue entry in one transaction. A worker claims the
  entry with a lease (an atomic update, so with several workers exactly one gets it) and renews the lease while it runs.
  If the server is killed mid-run, the lease runs out and the run is picked up again and run from the start; after
  three interruptions it is marked failed instead of looping. Checked by killing the server with `SIGKILL` mid-run: after
  the restart the run finished with every case scored. The API process runs one worker; set `AGENTFORGE_WORKER=0` and
  run `python -m app.worker` to run workers separately.
- **Scheduled re-tests catch drift.** An agent nobody edited can still get worse: the provider updates the model behind
  the same name, an API changes its responses, a document is replaced. A schedule re-tests the latest version every 6
  or 12 hours, daily or weekly (robustness faults optional), and raises an alert when a re-test scores lower than the
  last run graded the same way by a set number of points, ends below a minimum, can't run, or mostly can't be scored.
  With few cases a drop can be chance, so each alert states how likely that is (a one-sided two-proportion test).
  Alerts show in the dashboard and go to an optional webhook (JSON with a `text` field), sent through the same address
  guard as tools. Checked end to end with a local webhook: a model change that broke 3 of 8 answers raised "fell from
  100% to 63% (p = 0.03)… below your minimum of 80%" and the webhook received it with a link to the run.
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
| `AGENTFORGE_OTLP_ENDPOINT` | Where live-chat traces go (default: `EVALFORGE_URL` + `/v1/traces`) |
| `AGENTFORGE_INSTANCE_ID` | Name for this installation in traces (default: a random id stored in the database), so two AgentForge installations' "agent #1" never mix in EvalForge |
| `EVALFORGE_UI_URL` | EvalForge dashboard address, for "open trace" links next to chat answers |
| `AGENTFORGE_WORKER=0` | Don't run test runs in the API process (run `python -m app.worker` instead) |
| `AGENTFORGE_PUBLIC_URL` | Dashboard address, so webhook alerts link to the run |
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
| `GET /api/templates` · `POST /api/templates/{id}` | Agent templates · create an agent from one (model + settings) |
| `GET/PUT /api/agents/{id}/tracing` | Live monitoring on/off for one agent (needs a trace endpoint on the server) |
| `GET/POST /api/agents/{id}/cases/from-evalforge` | Reviewed failures waiting in EvalForge · import them as draft cases |
| `GET/PUT /api/agents/{id}/schedule` · `POST …/schedule/test-alert` | Scheduled re-tests and alert rules · send a test alert to the webhook |
| `GET /api/agents/{id}/alerts` · `POST …/alerts/seen` | Alerts from scheduled re-tests · mark them read |
| `GET /api/agents/{id}/export?version=` | Download the project as a zip |
| `POST /api/tools/test` | Try a tool definition once before saving it (same SSRF guard, timeout and size cap as the agent) |

Other users' agents return 404, not 403, so ids can't be probed.

## Better search, measured
`python -m bench.retrieval_bench` (in `backend/`) runs a fixed benchmark: an 8-document help center for a fictional
notes app (16 passages) and 36 labelled questions. 14 reuse the documents' wording, 18 ask the same kind of thing in
other words (*"Is there a cheaper price for people in college?"* for a passage about student discounts), and 4 have
no answer. A question counts as found when a returned passage contains its answer. No LLM is involved, so the result
is exact and repeatable.

| Search | Reworded: found first | Reworded: in top 4 | Reworded: MRR | Same wording: top 4 | No-answer questions: returned nothing |
|---|---|---|---|---|---|
| Keywords (BM25), before | 12 / 18 | 14 / 18 | 0.71 | 14 / 14 | 3 / 4 |
| Meaning only (embeddings) | 11 / 18 | 17 / 18 | 0.76 | 14 / 14 | 4 / 4 |
| **Hybrid (now)** | **12 / 18** | **17 / 18** | **0.80** | **14 / 14** | 3 / 4 |

Hybrid finds 3 more reworded questions than keywords alone and loses nothing on exact wording. Meaning-only search
alone is not better: it ranks the right passage first less often and misses *"Who can I phone if I'm a company
customer?"*, which BM25 finds through *phone* and *customer*. No cut-off separates related from unrelated
perfectly: the best unrelated match scores 0.546 (a pasta recipe) and the weakest real one 0.540. The cut-off of 0.55
keeps unrelated questions out of meaning search and leaves that last case to BM25. It was tuned on this set, which is
small and written for this purpose, so treat the numbers as a sanity check rather than a general result. The model's recommended query prefix made results slightly worse here and is not used.

## Tests
`cd backend && pytest`: 79 tests with a scripted fake model and a fake embedding model (no API calls, no download):
auth and isolation between users, the SSRF guard against internal addresses and redirects, hybrid retrieval (vectors
stored, backfilled, recomputed after a model change, deleted with the document), the runtime loop, drafting and de-duplication, evals with
trials and rate-limit errors, the job queue (a run whose worker died is picked up again, only one of several workers
claims a run, endless interruptions give up), scheduled re-tests (fire once when due, skip a busy agent, alert on drops,
floors, failures and skipped runs, but not on manual runs or small drops; webhook guard), live-chat traces (opt-in, span
attributes, error status, never test runs, eval runs nested in EvalForge), importing reviewed failures (once, drafts,
duplicates skipped, EvalForge down), templates (settings, approved cases, the incident tool's URL), baseline selection, every robustness fault and its scoring, and an export run in a separate Python process. CI runs them on SQLite
and Postgres and builds the dashboard. `docker compose up` was verified end to end on Postgres.

## Limits
- Robustness faults are simulated inside the runtime (the API is not really taken down), and each run applies one fault
  to every call of that kind. Partial outages, slow-but-working APIs and faults combined are not covered yet.
- The embedding model is English-only and small; first use downloads it (65 MB) unless it is baked into the image, as
  the demo's Dockerfile does. The retrieval benchmark is small (36 questions). Scanned PDFs need OCR (not included).
- The SSRF check resolves the host before connecting; a DNS-rebinding attack isn't fully prevented. Use an egress
  firewall for hard isolation.
- An interrupted test run starts again from the first case (finished cases are not kept), and it waits for the lease
  (60 s) to run out before it is picked up. Runs execute one at a time per worker.
- Alerts go to the dashboard and a webhook only (no email). A schedule checks at most every 6 hours, and re-tests use the
  same model quota as everything else, so a free tier can turn a re-test into "could not be scored".
- The judge is an LLM; calibrate it against human labels (EvalForge's review queues) before trusting it blindly.
- One user per workspace; no teams yet.

## Roadmap
More export templates (other frameworks) · email alerts · teams and shared agents.

## License
MIT, see [LICENSE](LICENSE).
