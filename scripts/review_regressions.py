"""Require executed Swift regressions to fail on main and the earlier PR code."""

import os
import pathlib
import re
import subprocess


def run(label, suites, failed):
    sdk = ["--sdk", os.environ["SDKROOT"]] if os.environ.get("SDKROOT") else []
    debug = ["-Xswiftc", "-gnone"] if os.environ.get("SWIFT_TEST_NO_DEBUG") == "1" else []
    result = subprocess.run(
        ["app/scripts/test.sh", *sdk, *debug, "--filter", suites],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    folder = pathlib.Path(".scratch/pr-review")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (label + ".log")).write_text(result.stdout)
    print(result.stdout, flush=True)
    assert "Test run with" in result.stdout, label + ": runtime tests did not finish"
    if not failed:
        assert result.returncode == 0, label + ": candidate failed"
        assert re.search(r"^✔ Test (?!run with ).* passed", result.stdout, re.M), label + ": no positive test ran"
        return
    assert result.returncode != 0, label + ": regression did not fail"
    assert "Expectation failed" in result.stdout, label + ": no behavior assertion failed"
    for name in failed:
        assert re.search(r"^✘ Test " + re.escape(name) + r"\(.*\) failed after", result.stdout, re.M), name


base = "67d375713405aab12cea4bc5eadab121d822af71"
previous_cleanup = "c175c50102cbe67eb431d83e93e9199a01b28d8c"
candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
subprocess.run(["git", "diff", "--quiet"], check=True)
subprocess.run(["git", "diff", "--cached", "--quiet"], check=True)
try:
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
    subprocess.run(["git", "restore", "--source=" + previous_cleanup, "--", "app/Sources"], check=True)
    run(
        "previous-permission-cleanup",
        "CapturePermissionTests",
        [
            "permissionFailureDiscardsPushToTalkWithoutSubmitting",
            "permissionFailureCannotSubmitAnOnDeviceTranscriptionAlreadyInFlight",
        ],
    )
    subprocess.run(["git", "restore", "--source=" + candidate, "--", "app/Sources"], check=True)
    run(
        "current-candidate",
        "BrainProcessTests|CapturePermissionTests|CaptureStartTests|OnDeviceSpeechTests|CompanionRecoveryTests|InputReadiness",
        [],
    )
finally:
    subprocess.run(["git", "restore", "--source=" + candidate, "--", "app/Sources"], check=True)
print("Confirmed the negative controls and the repaired Swift paths.", flush=True)
