# Local improvements verification — 2026-12-03

The final local regression run passed **513 backend tests**, **27 frontend tests**, and the production frontend build. The backend retains one existing Starlette/httpx deprecation warning. No test assertion, timeout, or validation rule was weakened to obtain these results.

## Final successful commands

From the repository root:

```sh
PYTHONPATH="$PWD/backend:$PWD" .venv/bin/python -m pytest -q -x
```

Result: **513 passed, 1 warning in 152.58 seconds**. Published log: [pytest.log](pytest.log).

From `frontend/`:

```sh
npm test -- --maxWorkers=1
npm run build
```

Results: **7 test files / 27 tests passed**; TypeScript and Vite production build succeeded. Published logs: [npm-test.log](npm-test.log), [npm-build.log](npm-build.log).

The tests include the new original-text viewer, existing PDF transport checks, API/export behavior, Relate graph and ingestion checks, query-plan display, and the new portable store creation/reopen tests. Text-source checks cover explicit distribution permission, original-file hash validation, escaped HTML, snapshot/evidence scope, rejection of symlink escapes and altered files, exclusion of normalized PDF extractions, and exclusion of live packages from the fixture-text viewer.

## Environment and earlier attempts

This is a local regression check using the current macOS workspace and existing installed dependencies. It is **not** a fresh-dependency, cross-platform, remote-model, or real-financial-data acceptance run. Tests use isolated temporary stores; the demonstration service and its runtime were not stopped or opened by this verification run.

All earlier logs are preserved locally under `artifacts/local-improvements-20261203/` (not included in this public directory):

- `pytest.log`: the direct `pytest` console entry point omitted the repository root from Python's module search path, causing existing `scripts.*` imports to fail; this attempt was stopped. The final command uses module invocation and explicit `PYTHONPATH`.
- `pytest-module.log`: module invocation fixed imports, but the default tool sandbox prohibited binding even random loopback ports. Local synthetic HTTP tests failed with `PermissionError: operation not permitted`; this attempt was stopped. A focused failure confirmed the restriction. The final run used the approved unsandboxed execution mode for local test listeners, not a real model service.
- `npm-test.log`: the first full frontend run reported one existing mode-switch test exceeding its default 5-second timeout while the backend suite and build were running concurrently. The full suite was then rerun with one worker; all 27 tests passed without extending timeouts. This records the observed recovery, not a claim of measured performance stability.

`git diff --check` passed after the changes. Test results establish software behavior and source-file integrity; they do not certify financial facts or replace actual human review and permissions.

## Published evidence

[summary.json](summary.json) records original and published SHA-256 hashes. ANSI color codes and machine-specific workspace/home paths were removed; trailing blank lines in the frontend test log were trimmed. [model-run.json](model-run.json) is a separate, actual remote-model run over fictional data; [persistence-proof.json](persistence-proof.json) records actual model-free close/reopen and relocation checks. The video and generated store ZIP remain local.
