#!/usr/bin/env python3
"""Release automation: extract the SSH probe from an official desktop bundle.

    release_automation.py probe --asar PATH [--json PATH] [--write-fixture]

Desktop packages are untrusted input and are only read as data. The single
executed piece is a bounded string builder evaluated by scripts/probe_sandbox.js
in an empty context.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
SANDBOX = ROOT / "scripts" / "probe_sandbox.js"
PROBE_FIXTURE = ROOT / "src" / "ssh_probe.sh"
PROBE_BUILDER = "buildSourceServerProbeCommand"
PROBE_QUOTE = "quotePosixShellArg"
PROBE_WRAPPER = "buildPosixShellExecCommand"
NAME = r"[$A-Za-z_][$0-9A-Za-z_]*"
LITERAL = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|`(?:[^`\\]|\\.|\$\{[^{}]*\})*`")
FORBIDDEN = re.compile(r"\b(import|require|process|eval|Function|globalThis)\b")
MAX_SNIPPET = 8192


def digest_file(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def code_only(text):
    """Drop string literals so their contents are not mistaken for code."""
    return LITERAL.sub('""', text)


def tag_pattern(tag):
    # A bundler name tag such as i(fn,"name"); esbuild keepNames emits one per function.
    return r"%s\((%s)\s*,\s*\"%s\"\s*\)" % (NAME, NAME, re.escape(tag))


def asar_open(path):
    """Return (file, header, data offset) for an Electron asar archive."""
    f = open(str(path), "rb")
    f.read(4)  # pickle: size of the following field
    header_size = int.from_bytes(f.read(4), "little")
    f.read(4)  # pickle: header object size
    json_length = int.from_bytes(f.read(4), "little")
    header = json.loads(f.read(json_length).decode("utf-8"))
    return f, header, 8 + header_size


def asar_entries(node, prefix=""):
    for name, entry in node.get("files", {}).items():
        path = prefix + "/" + name
        if "files" in entry:
            for item in asar_entries(entry, path):
                yield item
        else:
            yield path, entry


def asar_text(path, prefix):
    """Yield (path, text) for packed text entries below prefix."""
    f, header, base = asar_open(path)
    try:
        for entry_path, entry in asar_entries(header):
            if entry.get("unpacked") or not 0 < entry["size"] <= 80 * 1024 * 1024:
                continue
            if not entry_path.startswith(prefix):
                continue
            f.seek(base + int(entry.get("offset", 0)))
            data = f.read(entry["size"])
            if b"\x00" in data[:4096]:
                continue
            yield entry_path, data.decode("utf-8", "replace")
    finally:
        f.close()


def find_tag(asar, tag, prefix="/out/host/"):
    """Return (entry path, text) of the first host entry carrying a name tag."""
    for entry_path, text in asar_text(asar, prefix):
        if re.search(tag_pattern(tag), text):
            return entry_path, text
    raise ValueError("Desktop bundle has no function tagged " + tag)


def tagged_function(text, tag):
    """Return (function name, source, start offset) for a tagged function."""
    match = re.search(tag_pattern(tag), text)
    start = text.rindex("function %s(" % match.group(1), 0, match.start())
    return match.group(1), text[start:match.start()], start


def plain(body):
    """True when a function body holds no code beyond string building."""
    return not FORBIDDEN.search(code_only(body))


def builder_snippet(asar):
    """Return the probe builder with the string constants it closes over."""
    entry_path, text = find_tag(asar, PROBE_BUILDER)
    function_name, body, start = tagged_function(text, PROBE_BUILDER)
    constants = text[text.rindex("var ", 0, start):start]
    shape = re.compile(r"^(var [^;]*;)(function %s\(%s\)\{.*\})$" % (NAME, NAME), re.S)
    snippet = constants + body
    if not shape.match(snippet) or not re.match(r'^[\w$",\s=;]+$', code_only(constants)):
        raise ValueError("Unexpected probe builder shape in " + entry_path)
    if len(snippet) > MAX_SNIPPET:
        raise ValueError("Probe builder snippet is too large")
    if not plain(body):
        raise ValueError("Probe builder is not a plain string builder")
    return function_name, snippet, entry_path


def wrapper_snippet(asar):
    """Return quotePosixShellArg and buildPosixShellExecCommand as one snippet."""
    entry_path, text = find_tag(asar, PROBE_WRAPPER)
    parts, wrapper_name = [], None
    for tag in (PROBE_QUOTE, PROBE_WRAPPER):
        name, body, _ = tagged_function(text, tag)
        if not re.match(r"^function %s\(%s\)\{.*\}$" % (NAME, NAME), body, re.S) or not plain(body):
            raise ValueError("Unexpected shell wrapper shape in " + entry_path)
        parts.append(body)
        wrapper_name = name
    snippet = "\n".join(parts)
    if len(snippet) > MAX_SNIPPET:
        raise ValueError("Shell wrapper snippet is too large")
    return wrapper_name, snippet, entry_path


def evaluate(snippet, function_name, arguments):
    """Call function_name(...arguments) on a snippet inside the sandbox."""
    with tempfile.TemporaryDirectory(prefix="zcode-probe.") as directory:
        snippet_path = os.path.join(directory, "snippet.js")
        arguments_path = os.path.join(directory, "args.json")
        with open(snippet_path, "w") as f:
            f.write(snippet)
        with open(arguments_path, "w") as f:
            f.write(json.dumps(arguments))
        p = subprocess.run(["node", str(SANDBOX), snippet_path, function_name, arguments_path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if p.returncode:
        raise ValueError("Sandbox rejected the desktop snippet: " + p.stderr.decode("utf-8", "replace").strip()[:400])
    return json.loads(p.stdout.decode("utf-8"))


def libc_policy(asar):
    """Report whether the desktop rejects or only warns about an old glibc."""
    for tag, marker, policy in (("assertSupportedGlibc", "throw", "throw"), ("warnUnsupportedLibc", "onLog", "warn")):
        try:
            _, text = find_tag(asar, tag)
        except ValueError:
            continue
        if marker in tagged_function(text, tag)[1]:
            return policy
    return "unknown"


def extract_probe(asar):
    function_name, snippet, entry_path = builder_snippet(asar)
    # The production artifact policy sends the probe without a RELEASE section.
    probe = evaluate(snippet, function_name, [False])
    if not probe.startswith("set +e;") or "__ZCODE_PROBE_END__" not in probe or "\n" in probe or "\r" in probe:
        raise ValueError("Desktop probe has an unexpected shape")
    wrapper_name, wrapper, wrapper_path = wrapper_snippet(asar)
    return {"probe": probe, "probe_sha256": hashlib.sha256((probe + "\n").encode()).hexdigest(),
            "wrapped": evaluate(wrapper, wrapper_name, [probe]),
            "libc_policy": libc_policy(asar),
            "source": {"asar": str(asar), "asar_sha256": digest_file(asar), "entry": entry_path,
                       "wrapper_entry": wrapper_path,
                       "snippet_sha256": hashlib.sha256(snippet.encode()).hexdigest()}}


def command_probe(args):
    result = extract_probe(Path(args.asar).resolve())
    if args.write_fixture:
        data = (result["probe"] + "\n").encode()
        if not PROBE_FIXTURE.exists() or PROBE_FIXTURE.read_bytes() != data:
            PROBE_FIXTURE.write_bytes(data)
            result["fixture"] = "rewritten"
        else:
            result["fixture"] = "unchanged"
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.json:
        Path(args.json).write_text(text, encoding="utf-8")
        print("Wrote " + args.json)
    else:
        sys.stdout.write(text)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    probe = commands.add_parser("probe", help="extract the SSH probe from a desktop app.asar")
    probe.add_argument("--asar", required=True)
    probe.add_argument("--json", help="write the result here instead of stdout")
    probe.add_argument("--write-fixture", action="store_true", help="regenerate src/ssh_probe.sh")
    probe.set_defaults(run=command_probe)
    args = parser.parse_args()
    if not getattr(args, "run", None):
        parser.print_help()
        return 2
    try:
        return args.run(args)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print("release_automation: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
