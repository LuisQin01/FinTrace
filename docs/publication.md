# Public release scope

This repository publishes the working application, locked dependencies, software tests, fictional fixtures, evaluation questions, and review/reproduction tools. Local design handoffs, real annual reports and excerpts, candidate packages, human decisions, credentials, generated runtimes, and historical raw artifacts are not published.

The default demo uses deterministic planning over a real Relate graph. The separate `fixture_model` mode calls the configured model over fictional data. No real-company dataset is presented as reviewed. Commit `e3a4e10` is the December 2 public release. This update adds the December 3 source-viewer fixes, portable-store tooling, documentation and sanitized verification exports. The generated store ZIP and competition recording remain local; video hosting and Devpost submission are separate actions and have not been performed.

## Historical release verification

The December 2 publication candidate was checked from an export of the exact staged Git files. The isolated reproduction runner created fresh Python and Node environments and a new runtime; it ran backend/frontend tests, the production build, six HTTP fixture scenarios, export checks, and Relate close/reopen checks. Dependencies could use local download caches. This was a same-machine macOS check, not hosted CI or a cross-platform claim. It made no external model requests.

The run completed successfully at **2026-12-01 16:50:56 UTC**: **498 backend tests and 26 frontend tests passed**, the production build succeeded, and all six HTTP fixture scenarios, exports, mode isolation, and Relate close/reopen checks passed. One existing Starlette deprecation warning remains. The isolated service was stopped successfully.

See the [machine-readable summary](verification/summary.json), [tested software manifest](verification/software-manifest.json), [backend log](verification/pytest.log), [frontend log](verification/npm-test.log), and [build log](verification/npm-build.log). Logs have ANSI color codes removed and local paths replaced with documented placeholders; original and published hashes are recorded in the summary. The parent verification separately checked 89 software files and 38 retained evidence files against manifests and the software archive. These are local checks, not GitHub Actions results.

The 89 software files matched that publication source; this release note and the exported verification files were added after execution. Those hashes and test counts describe the historical release and are not claimed to cover subsequent local source changes. The publication-only `.gitignore` is outside the reproduction runner's software allowlist. Run `uv run python scripts/reproduce_software.py` to generate independent evidence for the source you are using; see [the reproduction procedure](software-reproduction.md).

## December 3 update verification

The December 3 changes passed [513 backend tests](verification/20261203/pytest.log), [27 frontend tests with one worker](verification/20261203/npm-test.log), and the [production build](verification/20261203/npm-build.log). One existing Starlette deprecation warning remains. Backend tests were run as a Python module in an environment allowing the local ports used by test servers. The [verification summary](verification/20261203/verification-summary.md) and [machine-readable record](verification/20261203/summary.json) describe the checks. Exported logs replace local paths with placeholders. Earlier restricted-environment failures remain in the local `artifacts/local-improvements-20261203/` directory; they were not rewritten as successful runs.

These checks use existing dependencies on the same machine. They are not a new isolated-dependency reproduction, a cross-platform result, or GitHub Actions. They cover the December 3 update rather than the earlier `e3a4e10` snapshot; the historical publication manifests above remain unchanged.

## Data and demonstration

Import `fixtures/demo`, then inspect the generated `runtime/generations/<generation>/graph.rl` using `fintrace graph-check` while the server is stopped, or browse relationships in the running UI. The README provides a fictional two-hop query and real-model configuration instructions. The fixture's excerpts are synthetic and do not establish any real company's ownership.

The [demo-store procedure](demo-store.md) prepares an isolated, portable fixture store with close/reopen evidence. It does not copy the user's existing runtime, investigation history or credentials. The demonstration records the actual webpage and actual result downloads; English synthetic narration and subtitles are editorial additions. Historical SenseNova tests and the December 2 and 3 `gpt-5.6-terra` recordings are separate runs, as described in the README and AI disclosure.

The December 3 generated store package remains local at `dist/persistence-proof-20261203/`. Its [exported proof](verification/20261203/persistence-proof.json) records matching queries and unchanged graph bytes after close/reopen and after ZIP extraction into another directory. This is new persistence evidence for the fictional package, separate from the historical full-suite software report above. The ZIP is not included in the repository; the published tool can recreate it.

The updated 93.63-second local video shows the complete fictional original text, actual JSON export and persistence proof, alongside the real-model investigation. Its [run record](verification/20261203/model-run.json) is `a137dfad886647e39a89460b47511228`, with 2 model calls, 3 domain-tool calls and 10,362 ms elapsed. The video, English and Chinese SRT files and downloaded results remain in the local `dist/competition-video-20261203/` directory. The recording has not been uploaded and there is no public viewing link yet. This code publication does not submit the project to Devpost.

The full historical failure records and private review materials remain local. Public software checks do not supersede incomplete human evaluation of financial facts or permissions.
