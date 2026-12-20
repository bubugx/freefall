"""Require executed Swift regressions to fail on main and the earlier PR code."""

import pathlib
import re
import subprocess


def run(label, suites, failed):
    result = subprocess.run(
        ["app/scripts/test.sh", "--filter", suites],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    folder = pathlib.Path(".scratch/pr-review")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (label + ".log")).write_text(result.stdout)
    print(result.stdout, flush=True)
    assert result.returncode != 0, label + ": regression did not fail"
    assert "Test run with" in result.stdout, label + ": runtime tests did not finish"
    assert "Expectation failed" in result.stdout, label + ": no behavior assertion failed"
    for name in failed:
        assert re.search(r"Test .*" + re.escape(name) + r".*failed", result.stdout), name


base = "67d375713405aab12cea4bc5eadab121d822af71"
subprocess.run(["git", "restore", "--source=" + base, "--", "app/Sources"], check=True)
run(
    "latest-main",
    "BrainProcessTests|CapturePermissionTests",
    [
        "existingIPv6BrainIsReusedWithoutReadingKeys",
        "ipv4ListenerDoesNotCountAsAnIPv6Brain",
        "permissionFailureDiscardsPushToTalkWithoutSubmitting",
        "permissionFailureEndsLiveAndStopsTheMicrophone",
    ],
)
subprocess.run(["git", "restore", "--source=HEAD", "--", "app/Sources"], check=True)
run(
    "previous-permission-cleanup",
    "CapturePermissionTests",
    ["permissionFailureDiscardsPushToTalkWithoutSubmitting"],
)
print("Confirmed behavior failures on latest main and the previous PR cleanup.", flush=True)
