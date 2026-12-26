"""Build the actual AX pipeline at the selected baseline and candidate.

The local harness excludes only app resolution/window masking and audio, which
are outside its measured paths. Compile alongside the matching FreefallCore sources.
An optional separate diagnostic build counts AX reads without timing them.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def run(cmd):
    subprocess.run(cmd, check=True)


def without_method(source, signature):
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[:start] + source[end:]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--counts", action="store_true")
    args = parser.parse_args()
    repo, scratch = args.repo, args.scratch
    scratch.mkdir(parents=True, exist_ok=True)
    mode = scratch / ("counts" if args.counts else "timing")
    mode.mkdir(exist_ok=True)
    common = ["swiftc", "-O", "-target", "arm64-apple-macosx14.0"]
    core = scratch / "libFreefallCore.dylib"
    core_stamp = scratch / "core-sources.sha256"
    core_key = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((repo / "app/Sources/FreefallCore").glob("*.swift")))).hexdigest()
    if not core.exists() or not core_stamp.exists() or core_stamp.read_text() != core_key:
        run(common + ["-emit-module", "-emit-library", "-module-name", "FreefallCore", "-o", str(core)]
            + [str(p) for p in sorted((repo / "app/Sources/FreefallCore").glob("*.swift"))])
        core_stamp.write_text(core_key)
    refs = {"UpstreamClient": args.baseline, "OptimizedClient": None}
    manifest = {}
    for module, ref in refs.items():
        folder = mode / module
        folder.mkdir(exist_ok=True)
        sources = []
        hashes = {}
        for filename in ["AX.swift", "LiveSupport.swift", "Elements.swift"]:
            path = "app/Sources/FreefallClient/" + filename
            source = (subprocess.check_output(["git", "show", ref + ":" + path], cwd=repo).decode()
                      if ref else (repo / path).read_text())
            hashes[path] = hashlib.sha256(source.encode()).hexdigest()
            if filename == "LiveSupport.swift":
                source = source.split("/// Plays the live agent's voice", 1)[0]
                source = without_method(source, "public static func app(")
                source = without_method(source, "public static func windowRects(")
            if filename == "AX.swift":
                lines = []
                for line in source.splitlines():
                    if args.counts:
                        if "AXUIElementCopyAttributeValue(" in line:
                            lines.append("        AXProbe.singles += 1")
                        if "AXUIElementCopyMultipleAttributeValues(" in line:
                            lines.append("        AXProbe.batches += 1")
                    lines.append(line)
                source = "\n".join(lines) + "\n"
                source += "\npublic enum AXProbe { public static var singles = 0; public static var batches = 0 }\n"
            dest = folder / filename
            dest.write_text(source)
            sources.append(str(dest))
        manifest[module] = {"reference": ref or "working tree", "sourceSha256": hashes}
        library = mode / ("lib" + module + ".dylib")
        stamp = folder / "build.json"
        key = json.dumps(manifest[module], sort_keys=True)
        if not library.exists() or not stamp.exists() or stamp.read_text() != key:
            run(common + ["-emit-module", "-emit-library", "-enable-testing", "-module-name", module,
                          "-I", str(scratch), "-L", str(scratch), "-lFreefallCore", "-o", str(library)] + sources)
            stamp.write_text(key)
    driver = Path(__file__).with_name("benchmark-ax-pipeline.swift")
    run(common + ["-parse-as-library", "-I", str(scratch), "-I", str(mode), "-L", str(scratch), "-L", str(mode),
                  "-lFreefallCore", "-lUpstreamClient", "-lOptimizedClient",
                  "-o", str(mode / "pipeline-benchmark"), str(driver)])
    (mode / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(mode / "pipeline-benchmark")


if __name__ == "__main__":
    main()
