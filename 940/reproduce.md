# Reproduce Freefall PR #940

Mac used here: Apple M1 Pro, macOS 14.4.1 (23E224). Baseline `a85dec96`. Candidate `6f1acc9bf7bf57a514e26d6cdd1957731c0be9ba`.

## Native AX

From a Git worktree at the candidate commit, make sure it can resolve upstream commit `a85dec96`. The harness builds those native AX query, table and recheck sources with the same FreefallCore and runs an owned AppKit fixture. This run used CLT Swift 5.10.

```sh
python3 /path/to/evidence/940/build-ax-benchmark.py "$PWD" /path/to/ax-build --baseline a85dec96
/path/to/ax-build/timing/pipeline-benchmark native-ax.json 30
```

The harness alternates revision order and compares their outputs on every round. [Raw samples](native-ax.json) are in milliseconds. The table reports medians and nearest-rank p95 estimates from 30 samples per revision.

| Fixture | Main p50 | PR p50 | Main p95 | PR p95 |
| --- | ---: | ---: | ---: | ---: |
| 48 controls, table + 20 checks | 43.75 | 24.77 | 52.14 | 26.85 |
| 240 controls, table + 20 checks | 194.14 | 111.64 | 641.28 | 148.95 |

## Swift regression tests

This run used Swift 6.1.3 and SDK 15.4. The local compiler needed `-gnone` for debug info.

```sh
app/scripts/test.sh -j 4 -Xswiftc -gnone --filter 'AXReadTests|AXFrameTests|ElementReaderTests|ElementCheckTests'
```

[Swift test results](swift-tests.txt).

## Repository simulator

Set the local `main` ref to `a85dec96` and use a project virtualenv with Python 3.12.16. Run inside the candidate checkout.

```sh
export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1
.venv/bin/python scripts/latency_bench.py --baseline main
.venv/bin/python scripts/latency_bench.py --compare main
```

[Baseline raw JSON](simulator-main.json) and [candidate raw JSON](simulator-candidate.json). This simulator uses fixed waits and fake providers. The native AX timings above measure the Swift work affected by the PR.
