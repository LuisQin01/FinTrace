# Public release scope

This repository publishes the working application, locked dependencies, software tests, fictional fixtures, evaluation questions, and review/reproduction tools. Local design handoffs, real annual reports and excerpts, candidate packages, human decisions, credentials, generated runtimes, and historical raw artifacts are not published.

The default demo uses deterministic planning over a real Relate graph. The separate `fixture_model` mode calls the configured model over fictional data. No real-company dataset is presented as reviewed. Publishing this repository does not constitute a Devpost submission or a completed competition video.

## Verification

The publication candidate is checked from an export of the exact staged Git files. The isolated reproduction runner creates fresh Python and Node environments and a new runtime; it runs backend/frontend tests, the production build, six HTTP fixture scenarios, export checks, and Relate close/reopen checks. Dependencies may use local download caches. This is a same-machine macOS check, not hosted CI or a cross-platform claim. It makes no external model requests.

The run completed successfully at **2026-12-01 16:50:56 UTC**: **498 backend tests and 26 frontend tests passed**, the production build succeeded, and all six HTTP fixture scenarios, exports, mode isolation, and Relate close/reopen checks passed. One existing Starlette deprecation warning remains. The isolated service was stopped successfully.

See the [machine-readable summary](verification/summary.json), [tested software manifest](verification/software-manifest.json), [backend log](verification/pytest.log), [frontend log](verification/npm-test.log), and [build log](verification/npm-build.log). Logs have ANSI color codes removed and local paths replaced with documented placeholders; original and published hashes are recorded in the summary. The parent verification separately checked 89 software files and 38 retained evidence files against manifests and the software archive. These are local checks, not GitHub Actions results.

The 89 software files match the final publication source; this release note and the exported verification files were added after execution. The publication-only `.gitignore` is outside the reproduction runner's software allowlist. Run `uv run python scripts/reproduce_software.py` to generate your own independent evidence; see [the reproduction procedure](software-reproduction.md).

## Data and demonstration

Import `fixtures/demo`, then inspect the generated `runtime/generations/<generation>/graph.rl` using `fintrace graph-check` while the server is stopped, or browse relationships in the running UI. The README provides a fictional two-hop query and real-model configuration instructions. The fixture's excerpts are synthetic and do not establish any real company's ownership.

The full historical failure records and private review materials remain local. Public software checks do not supersede incomplete human evaluation of financial facts or permissions.
