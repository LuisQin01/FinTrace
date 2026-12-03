# FinTrace

**Trace corporate relationships back to their evidence.** FinTrace is a local financial-report research assistant built with a persistent **Relate 1.4.0** graph, FastAPI, and a React interface in Chinese.

财报关系与证据链调查助手：查询直接持股、明确披露的控制关系与品牌归属，最多沿三段有向关系追溯来源。每段关系均可查看证据，并导出 Markdown 或 JSON。

## What you can try

- Ask a question, inspect directed relationship paths, and open the evidence for each assertion. The fictional text fixture also has a local full-source view with the matching quotation highlighted.
- Distinguish supported results, conflicting disclosures, ambiguous names, missing evidence, and unsupported questions.
- Limit a search to two or three hops, cancel an investigation, and inspect public tool events.
- Browse the graph without a model key. Use a real LLM for intent parsing and evidence-grounded wording when configured.
- Prepare smaller candidate review packages and record human decisions and permissions using the included CLI tools.

**This public version ships fictional fixtures only.** It does not contain real annual reports, candidate excerpts, human review records, or a validated real-company dataset. The model does not infer control merely from an ownership chain. Financial accuracy has not been established by the software tests.

## How and why it uses Relate

Relate is the actual relationship query engine, embedded in the Python application. Entities, assertions, reports, and evidence form a persistent graph. Each business hop retains its direction and source; traversal is bounded to three hops. The LLM cannot execute arbitrary Cypher, shell commands, or web requests.

**Mode: single-file persistent Relate store inside a generation directory.** After importing the fixture, the graph lives at:

```text
runtime/generations/<generation>/graph.rl
```

This mode keeps each imported snapshot inspectable after a restart, without a separate database server. SQLite stores investigation state, not the corporate relationship graph. The `graph-check` command prints the actual store location and graph statistics. The web app provides a graph and evidence view.

Generated runtimes are excluded from Git. Create one from the included fixture using the commands below. The [portable demo-store procedure](docs/demo-store.md) also creates an inspectable fixture-only store and checks it after closing and reopening Relate. Stop the web service before opening that same runtime with a CLI command; the app uses a single Relate connection and one server process.

The [December 3 persistence evidence](docs/verification/20261203/persistence-proof.json) records B → C → D queries before and after closing and reopening the graph, followed by extraction of the ZIP elsewhere and the same checks again. The generated ZIP contains only the fictional graph and its source assets. It is not included in the repository; the procedure above recreates it, its checksums and an independent proof from this checkout.

## Install and run

Prerequisites: **Python 3.11**, **Node.js 22+**, npm, and [uv](https://docs.astral.sh/uv/). Development and isolated reproduction have been exercised on macOS; other platforms are not claimed as verified.

```sh
git clone https://github.com/LuisQin01/FinTrace.git
cd FinTrace
uv sync --extra dev --locked --python 3.11
cd frontend
npm ci
npm run build
cd ..
uv run fintrace doctor
uv run fintrace validate-data --input fixtures/demo
uv run fintrace import-data --input fixtures/demo --store runtime
uv run fintrace graph-check --store runtime
uv run fintrace serve --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000**. Select the fictional snapshot and try **“虚构乙到虚构星品牌有哪些关系路径？”**. The fixture contains B → C → D with evidence `ev2` and `ev3`. Click a relationship to inspect its excerpt, then export the result. The UI labels fictional data explicitly.

For frontend development, run `npm run dev` in `frontend/`; Vite proxies `/api` to the backend on port 8000. Production serves the built frontend from FastAPI. Do not add Uvicorn workers against a shared runtime.

## Real-model demo and judge API keys

| Mode | Data | Planner / answer |
|---|---|---|
| `fixture` | Fictional fixture | Deterministic software-test planner; no LLM call |
| `fixture_model` | Fictional fixture | Real configured LLM plus real Relate queries |
| `live` | Human-reviewed real-data package, not included | Real configured LLM plus real Relate queries |

Judges supply their own API key. The historical model tests and the recorded competition demo use different configurations:

| Evidence | Service / endpoint | Configured model |
|---|---|---|
| Historical model tests | SenseNova, `https://token.sensenova.cn/v1` | `sensenova-6.8-flash-lite` |
| December 2 and 3 competition recordings | User-authorized third-party OpenAI-compatible service, `https://api.laoshirenai.com/v1` | `gpt-5.6-terra` |

The model name records the configured request; the third-party endpoint is not an official OpenAI endpoint. The recording contains actual remote calls, not the deterministic fixture planner. It does not establish compatibility for other providers or models.

To reproduce the recorded model configuration, set these server-side variables in your shell or a local, Git-ignored `.env` before starting the service. Supply a key for your own account with that service:

```dotenv
LLM_PROVIDER=openai-compatible
LLM_BASE_URL=https://api.laoshirenai.com/v1
LLM_MODEL=gpt-5.6-terra
LLM_API_KEY=YOUR_OWN_API_KEY
```

Restart the backend after configuration, select **`fixture_model`** in the fictional snapshot, and run the question again. Model failures are reported rather than replaced with deterministic answers. For the historical SenseNova setup, replace the base URL and model with the values in the table. Another OpenAI-compatible provider can use the same variables, but its compatibility must be checked separately.

Keys stay on the server and must never be committed. No private configuration file or shared account is supplied. Questions and selected evidence excerpts are sent to the configured provider; local deployment is not fully offline. No paid model requests are required for the default fixture demo or software test suite.

## Recorded competition demo — December 3

A 93.63-second MP4 with English narration and subtitles, plus separate English and Chinese SRT files, has been produced locally. It has not been uploaded, so there is no public viewing link yet. The recording shows a Chinese question, actual model execution and Relate traversal, the complete fictional source with its quotation highlighted, the actual exported JSON, and recorded persistence checks. The video carries the disclosure **虚构示例数据＋真实模型 / Fictional sample data + real model** throughout.

The [actual run record](docs/verification/20261203/model-run.json) is `a137dfad886647e39a89460b47511228`: `fixture_model`, remote execution, 2 model calls, 3 domain-tool calls, and 10,362 ms. The [verification summary](docs/verification/20261203/verification-summary.md) describes the evidence and its scope. Video files and downloaded Markdown/JSON remain in the local `dist/competition-video-20261203/` delivery directory and are not part of this repository. English synthetic narration and subtitles are editorial additions; the model's answers and application output are recorded as returned.

## Verification

```sh
uv run python -m pytest -q
cd frontend
npm test
npm run build
cd ..
```

For a fresh environment with locked dependencies, a new runtime, full tests, production build, HTTP checks, and Relate close/reopen checks:

```sh
uv run python scripts/reproduce_software.py
```

The runner uses a dynamically allocated local port and preserves each run under a new `artifacts/software-reproduction-*` directory. It never copies `.env`, existing runtime, real data, or previous artifacts. See [isolation, evidence, and platform limits](docs/software-reproduction.md) and the [public release scope](docs/publication.md).

The December 3 update has a separate [verification summary](docs/verification/20261203/verification-summary.md) and [machine-readable record](docs/verification/20261203/summary.json): [513 backend tests passed](docs/verification/20261203/pytest.log), [27 frontend tests passed with one worker](docs/verification/20261203/npm-test.log), and the [production build succeeded](docs/verification/20261203/npm-build.log). One existing Starlette deprecation warning remains. These checks used existing dependencies on the same machine, with local test ports allowed; they are not a new isolated-dependency reproduction or hosted CI run. The published evidence exports have local paths redacted. Earlier restricted-environment attempts remain local. The older summary in `docs/verification/summary.json` covers only the December 2 publication snapshot.

Software tests validate behavior and contracts, not financial-answer accuracy. Real-model testing on fictional material also does not constitute human acceptance of real financial facts.

## Review tools and boundaries

The scripts `review_candidates.py`, `prepare_review_scope.py`, `review_permissions.py`, and `prepare_reviewed_package.py` support selecting candidate assertions, human review, explicit permissions, and independent package preparation. Use each script's `--help`; real input packages must be supplied separately. These tools do not approve facts or rights on a person's behalf. Synthetic end-to-end tests exercise their integration.

The application supports at most four model requests and eight domain-tool calls per investigation, with a 90-second total budget. Cancellation prevents late output from overwriting the terminal state. A missing relationship means insufficient evidence within this dataset, not that the relationship cannot exist.

Arbitrary PDF upload with automatic trustworthy graph construction, cross-year comparisons, and related-party transaction analysis are not implemented. This update includes the December 3 source-viewer fixes, portable-store tooling and documented verification, extending the earlier `e3a4e10` release. The generated store ZIP and video remain local. Video hosting and Devpost submission are separate steps and have not been performed.

## Project layout

- `backend/fintrace/`: Relate integration, ingestion, model client, investigation service, API and CLI.
- `frontend/`: React/TypeScript interface, directed graph, evidence viewer, and tests.
- `fixtures/`: explicitly fictional data and a reproducible fixture builder.
- `evaluation/`: fictional questions, separate from product retrieval data.
- `scripts/`: diagnostics, review workflows, and isolated reproduction.
- `tests/`: backend, real Relate integration, HTTP contracts, and synthetic review tests.

API documentation is available at `/docs` on the running server. The service binds to loopback by default and is intended for local use.

## License and AI disclosure

New project code is MIT licensed. Third-party material retains its own rights. See [LICENSE](LICENSE), [third-party notices](THIRD_PARTY_NOTICES.md), [reuse disclosure](REUSE_MANIFEST.md), and [AI usage](AI_USAGE.md). AI-assisted development is disclosed; it is not a substitute for human review of financial claims or data permissions.
