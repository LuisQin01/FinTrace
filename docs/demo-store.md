# Portable fictional Relate store

Generate a portable store from the included `fixtures/demo` without model keys:

```sh
uv run python scripts/prepare_demo_store.py create --output dist/demo-store
```

The output directory must not already exist. The tool creates a new runtime
inside it; it never opens the application's existing runtime or copies `.env`,
real-report candidates, investigation history or human decisions.

The output contains `FinTrace-demo-store.zip`, `proof.json`, `SHA256SUMS`, a short
README and an unpacked `store/`. The archive includes `active.json`, the real
`generations/<generation>/graph.rl`, its manifest and the project-authored
fictional source text. It uses relative paths and requires no original-machine
directory. The temporary lock file is not distributed.

Before writing a successful proof, the tool actually queries B → C → D and
ev2/ev3, checks the quotations against source bytes, closes the graph, reopens it,
and verifies identical results and unchanged graph bytes. It then extracts the
ZIP into a different temporary directory and repeats those checks. The report
records the actual Relate version, generation, graph counts, path and evidence
rows, platform and SHA-256 hashes. It does not call a model.

The [December 3 recorded proof](verification/20261203/persistence-proof.json)
is included with the [verification summary](verification/20261203/verification-summary.md).
It comes from an actual run of this procedure with the fictional fixture.
The generated ZIP itself is not checked into this repository; run the creation
command above to build and verify your own copy.

To inspect the extracted store, run these commands from the FinTrace checkout,
replacing `DEMO/store` with the directory you extracted:

```sh
uv run fintrace graph-check --store DEMO/store
uv run python scripts/prepare_demo_store.py verify --store DEMO/store
uv run fintrace serve --store DEMO/store --host 127.0.0.1 --port 8001
```

Run CLI checks only while the service using that store is stopped. The runtime
lock rejects concurrent access. Copy/extract to a new location for another
service; never point simultaneous processes at the same store.

This demonstrates physical persistence and relocation on the recorded platform.
It is not a cross-platform guarantee, a financial-accuracy evaluation, or human
acceptance of real corporate relationships. The dataset remains fictional and
the model-based demo must still be labelled `fixture_model`.
