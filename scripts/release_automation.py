#!/usr/bin/env python3
"""Release automation for new ZCode versions.

    release_automation.py probe     --asar PATH [--json PATH] [--write-fixture]
    release_automation.py track     [--handled VERSION]...
    release_automation.py classify  --zcode-version V --work DIR --report PATH [--publish] [--published]
    release_automation.py prepare   --report PATH [--date YYYY-MM-DD] [--output PATH]
    release_automation.py finalize  --report PATH --results PATH [--date YYYY-MM-DD]

Downloaded packages are untrusted input and are only read as data. The single
executed piece is a bounded string builder evaluated by scripts/probe_sandbox.js
in an empty context.

A release is identified by the ZCode version it supports: tag v<version>, bundle
zcode-server-centos7-<version>-x86_64.tar.gz and tool_version in compatibility.json.
"""

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
SANDBOX = ROOT / "scripts" / "probe_sandbox.js"
CDN = "https://cdn-zcode.z.ai/zcode/electron/releases"
GITHUB = "https://github.com/KevinLYW366/zcode-server-centos7"
# What the Windows x64 desktop is offered on the stable channel (channel 1), and the releases it lists.
MANIFEST = "https://zcode.z.ai/api/v1/releases/electron/manifest?platform=windows-x86_64&channel=1"
CHANGELOG = "https://zcode.z.ai/en/changelog"
SERVER_TARGET = "linux-x64"
BUNDLE = "zcode-server-centos7-%s-x86_64.tar.gz"
DIRECTORY = "zcode-server-centos7-%s"
DESKTOP_PACKAGES = {"windows": "windows-x64/ZCode-{version}-win-x64.exe",
                    "linux": "linux-x64/ZCode-{version}-linux-x64.rpm"}
# Mirror the helper's exact patch targets and load-checked native modules;
# tests/test_release_automation.py keeps these in step with src/source_server.py.
PATCH_TARGETS = ("runtime/node", "runtime/tools/bfs/bfs", "runtime/tools/ugrep/ugrep")
REQUIRED_PATHS = PATCH_TARGETS + (
    "runtime/tools/ripgrep/rg", "bin/zcode", "runtime/server-cli.js", "runtime/server-core.js",
    "runtime/node_modules/node-pty/lib/index.js", "runtime/node_modules/node-pty/prebuilds/linux-x64/pty.node",
    "runtime/node_modules/koffi/build/koffi/linux_x64/koffi.node",
    "runtime/node_modules/unsafe-pointer/prebuilds/linux-x64/unsafe-pointer.glibc.node",
    "runtime/node_modules/@napi-rs/keyring-linux-x64-gnu/keyring.linux-x64-gnu.node")
OPTION_MARKERS = ("--from-archive", "--prepare-credentials", "--server-root", "--allow-downgrade", "--daemon", "--json")
PROBE_FIXTURE = "src/ssh_probe.sh"
# The validation record of the release this tree is; each git tag keeps its own copy.
RECORD = "docs/VALIDATION.md"
PROBE_BUILDER = "buildSourceServerProbeCommand"
PROBE_QUOTE = "quotePosixShellArg"
PROBE_WRAPPER = "buildPosixShellExecCommand"
NAME = r"[$A-Za-z_][$0-9A-Za-z_]*"
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
LITERAL = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|`(?:[^`\\]|\\.|\$\{[^{}]*\})*`")
FORBIDDEN = re.compile(r"\b(import|require|process|eval|Function|globalThis)\b")
MAX_SNIPPET = 8192


class WindowsUnavailable(ValueError):
    """The Windows installer could not be unpacked; a Linux-only check remains possible."""


def digest_file(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def read_text(path):
    return Path(path).read_text(encoding="utf-8")


def write_text(path, text):
    Path(path).write_text(text, encoding="utf-8")


def run(args, cwd=None, timeout=900):
    """Run a command and return its stdout; a failure raises ValueError."""
    p = subprocess.run([str(a) for a in args], cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode:
        raise ValueError("Command failed: {}\n{}".format(args[0], p.stderr.decode("utf-8", "replace")[-600:]))
    return p.stdout.decode("utf-8", "replace")


def code_only(text):
    """Drop string literals so their contents are not mistaken for code."""
    return LITERAL.sub('""', text)


def tag_pattern(tag):
    # A bundler name tag such as i(fn,"name"); esbuild keepNames emits one per function.
    return r"%s\((%s)\s*,\s*\"%s\"\s*\)" % (NAME, NAME, re.escape(tag))


# ---------------------------------------------------------------- asar and probe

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
    return {"probe": probe, "sha256": hashlib.sha256((probe + "\n").encode()).hexdigest(),
            "wrapped": evaluate(wrapper, wrapper_name, [probe]),
            "libc_policy": libc_policy(asar),
            "source": {"asar_sha256": digest_file(asar), "entry": entry_path, "wrapper_entry": wrapper_path,
                       "snippet_sha256": hashlib.sha256(snippet.encode()).hexdigest()}}


def command_probe(args):
    result = extract_probe(Path(args.asar).resolve())
    fixture = ROOT / PROBE_FIXTURE
    if args.write_fixture:
        data = (result["probe"] + "\n").encode()
        result["fixture"] = "unchanged" if fixture.exists() and fixture.read_bytes() == data else "rewritten"
        if result["fixture"] == "rewritten":
            fixture.write_bytes(data)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.json:
        write_text(args.json, text)
        print("Wrote " + args.json)
    else:
        sys.stdout.write(text)
    return 0


# ---------------------------------------------------------------- classification

def fetch_text(url):
    try:
        response = urllib.request.urlopen(url, timeout=60)
    except urllib.error.HTTPError as error:
        raise ValueError("%s returned HTTP %d" % (url, error.code))
    with response:
        return response.read().decode("utf-8", "replace")


def fetch_json(url):
    return json.loads(fetch_text(url))


def download(url, destination, size=None, sha256=None):
    """Stream a URL to destination, retrying transient failures, and verify it.

    A connection that drops mid-transfer ends as a clean short read, so the
    received length is compared with the Content-Length the server announced;
    size and sha256 are the published values checked at the end."""
    destination = Path(destination)
    for attempt in range(3):
        try:
            response = urllib.request.urlopen(url, timeout=120)
            with response:
                header = response.headers.get("Content-Length")
                announced = int(header) if header is not None else None
                received = 0
                with open(str(destination), "wb") as f:
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        f.write(chunk)
                        received += len(chunk)
            if announced is not None and received != announced:
                raise OSError("The connection ended after %d of %d bytes" % (received, announced))
            break
        except urllib.error.HTTPError as error:
            raise ValueError("%s returned HTTP %d" % (url, error.code))
        except (OSError, http.client.HTTPException):
            if attempt == 2:
                raise
            time.sleep(5)
    if (size is not None and destination.stat().st_size != size) or \
            (sha256 is not None and digest_file(destination) != sha256):
        raise ValueError("Download does not match its published size or SHA-256: " + url)
    return destination


def server_archive_of(descriptor, version):
    """Return the linux-x64 archive entry of an official release descriptor."""
    archives = [a for a in descriptor.get("archives", []) if a.get("target") == SERVER_TARGET]
    archive = archives[0] if archives else {}
    size = archive.get("sizeBytes")
    valid = (descriptor.get("schemaVersion") == 1 and descriptor.get("version") == version
             and archive.get("version") == version and archive.get("fileName") == "zcode-server-linux-x64.tar.gz"
             and re.match(r"^[a-f0-9]{64}$", archive.get("sha256", "")) and type(size) is int and size > 0)
    if not valid:
        raise ValueError("The official descriptor for %s has no valid linux-x64 archive" % version)
    return {"version": version, "target": SERVER_TARGET, "size_bytes": size, "sha256": archive["sha256"],
            "url": "%s/%s/%s" % (CDN, version, archive["fileName"])}


def unpack_windows_asar(installer, directory):
    """Return resources/app.asar from an electron-builder NSIS installer."""
    if shutil.which("7z") is None:
        raise WindowsUnavailable("7z is required to unpack the Windows installer")
    directory.mkdir(parents=True, exist_ok=False)
    run(["7z", "x", "-y", "-o" + str(directory), installer])
    direct = directory / "resources" / "app.asar"
    if direct.is_file():
        return direct
    for member in sorted(directory.rglob("*.7z")):
        if "resources/app.asar" not in run(["7z", "l", "-ba", str(member)]):
            continue
        nested = directory / ("nested-" + member.stem)
        run(["7z", "x", "-y", "-o" + str(nested), str(member), "resources/app.asar"])
        return nested / "resources" / "app.asar"
    raise WindowsUnavailable("resources/app.asar was not found inside the Windows installer")


def unpack_linux_asar(package, directory):
    """Return resources/app.asar from the Linux rpm desktop package."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    if shutil.which("rpm2cpio") is None or shutil.which("cpio") is None:
        raise ValueError("rpm2cpio and cpio are required to unpack the Linux desktop package")
    reader = subprocess.Popen(["rpm2cpio", str(package)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    writer = subprocess.Popen(["cpio", "-idm", "./opt/ZCode/resources/app.asar"], stdin=reader.stdout,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=str(directory))
    reader.stdout.close()
    _, cpio_error = writer.communicate()
    rpm_error = reader.stderr.read()
    reader.stderr.close()
    reader.wait()
    asar = directory / "opt/ZCode/resources/app.asar"
    if reader.returncode or writer.returncode or not asar.is_file():
        detail = b" ".join(part.strip() for part in (rpm_error, cpio_error) if part)
        raise ValueError("resources/app.asar was not found inside the Linux desktop package"
                         + (": " + detail.decode("utf-8", "replace") if detail else ""))
    return asar


def desktop_probe(kind, version, work, package=None):
    """Extract the probe from one desktop package with its provenance."""
    url = "%s/%s/%s" % (CDN, version, DESKTOP_PACKAGES[kind].format(version=version))
    unpack = unpack_windows_asar if kind == "windows" else unpack_linux_asar
    if package is None:
        if kind == "windows" and shutil.which("7z") is None:
            raise WindowsUnavailable("7z is required to unpack the Windows installer")
        package = download(url, work / (kind + "-package"))
    try:
        result = extract_probe(unpack(package, work / (kind + "-unpack")))
    except WindowsUnavailable:
        raise
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        if kind == "windows":
            raise WindowsUnavailable("The Windows desktop bundle could not be inspected: " + str(error))
        raise
    result["package"] = {"url": url, "sha256": digest_file(package)}
    return result


def extract_official(archive, destination):
    """Extract an official server archive into a fresh directory, as the helper would."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(str(archive), "r:gz") as t:
        members = t.getmembers()
        seen = set()
        for m in members:
            parts = PurePosixPath(m.name).parts
            if not parts or parts[0] != "zcode-server-linux-x64" or ".." in parts or m.name.startswith("/") \
                    or "\\" in m.name or any(ord(c) < 32 for c in m.name):
                raise ValueError("Unsafe archive path: " + m.name)
            if not (m.isfile() or m.isdir()) or m.mode & 0o6000:
                raise ValueError("Unsupported archive entry: " + m.name)
            normalized = str(PurePosixPath(m.name))
            if normalized in seen:
                raise ValueError("Duplicate archive entry: " + m.name)
            seen.add(normalized)
        t.extractall(str(destination), members=members)
    return destination / "zcode-server-linux-x64"


def inventory(root):
    """Map every regular file below root to its size, SHA-256 and ELF flag."""
    files = {}
    for directory, _, names in os.walk(str(root)):
        for name in names:
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            h = hashlib.sha256()
            with open(str(path), "rb") as f:
                head = f.read(4)
                h.update(head)
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            files[path.relative_to(root).as_posix()] = {"sha256": h.hexdigest(), "size": path.stat().st_size,
                                                         "elf": head == b"\x7fELF"}
    return files


def marker_counts(text):
    return dict((marker, text.count('"%s"' % marker)) for marker in OPTION_MARKERS)


def min_compatible_version(root):
    """Return ZCODE_MIN_COMPATIBLE_VERSION when the server CLI and core agree."""
    values = []
    for relative in ("runtime/server-cli.js", "runtime/server-core.js"):
        found = re.findall(r'ZCODE_MIN_COMPATIBLE_VERSION\s*=\s*(?:true\s*\?\s*)?"([^"]+)"',
                           read_text(Path(root) / relative))
        values.append(found[0] if found else None)
    return values[0] if values[0] is not None and values[0] == values[1] else None


def expected_node_version(source_server_py):
    """Read the Node version the helper insists on from its own source."""
    found = re.search(r'\[node, "--version"\], self\.env\) == "(v[0-9.]+)"', read_text(source_server_py))
    return found.group(1)[1:] if found else None


def compare_archives(previous, current, node_version):
    """Compare two extracted official archives; return facts and non-routine reasons."""
    previous, current = Path(previous), Path(current)
    old_files, new_files = inventory(previous), inventory(current)
    added = sorted(set(new_files) - set(old_files))
    removed = sorted(set(old_files) - set(new_files))
    changed = sorted(p for p in set(new_files) & set(old_files) if new_files[p]["sha256"] != old_files[p]["sha256"])

    def elf(files, paths):
        return [p for p in paths if files[p]["elf"]]

    old_manifest, new_manifest = load_json(previous / "manifest.json"), load_json(current / "manifest.json")
    keys = ("entrypoints", "native", "plugins", "product", "target", "tools")

    def shape(manifest):
        components = sorted((c.get("id"), tuple(c.get("paths", []))) for c in manifest.get("components", []))
        return dict((k, manifest.get(k)) for k in keys), components

    old_markers = marker_counts(read_text(previous / "runtime/server-cli.js"))
    new_markers = marker_counts(read_text(current / "runtime/server-cli.js"))
    pty = load_json(current / "runtime/node_modules/node-pty/package.json")
    bootstrap = "bin/zcode" in old_files and "bin/zcode" in new_files and \
        old_files["bin/zcode"]["sha256"] == new_files["bin/zcode"]["sha256"]
    facts = {
        "files": len(new_files), "files_added": added, "files_removed": removed, "files_changed": changed,
        "elf_count": len(elf(new_files, new_files)), "elf_added": elf(new_files, added),
        "elf_removed": elf(old_files, removed), "elf_changed": elf(new_files, changed),
        "bootstrap_identical": bootstrap, "node_version": new_manifest.get("nodeVersion"),
        "manifest_shape_identical": shape(old_manifest) == shape(new_manifest),
        "min_compatible_version": min_compatible_version(current), "option_markers": new_markers,
        "option_markers_unchanged": old_markers == new_markers and all(new_markers.values()),
        "node_pty_exports_only": "exports" in pty and "main" not in pty,
        "required_paths_present": all(p in new_files for p in REQUIRED_PATHS),
        "executables": dict((p, new_files[p]["sha256"]) for p in PATCH_TARGETS if p in new_files)}
    reasons = []
    if facts["elf_added"] or facts["elf_removed"] or facts["elf_changed"]:
        reasons.append("ELF files were added, removed or changed; the runtime and patch targets need review")
    if not bootstrap:
        reasons.append("The bin/zcode bootstrap changed")
    if facts["node_version"] != node_version:
        reasons.append("Node %s differs from the version checked by the helper" % facts["node_version"])
    if not facts["manifest_shape_identical"]:
        reasons.append("The manifest changed its components, entry points, native modules, tools or plugins")
    if facts["min_compatible_version"] is None:
        reasons.append("ZCODE_MIN_COMPATIBLE_VERSION was not found in the server CLI and core")
    if not facts["option_markers_unchanged"]:
        reasons.append("The server CLI option markers used by the helper changed")
    if not facts["node_pty_exports_only"]:
        reasons.append("node-pty no longer has the exports-without-main package shape")
    if not facts["required_paths_present"]:
        reasons.append("A file the helper patches or loads is missing")
    return facts, reasons


def probe_summary(result):
    """Public facts of one desktop probe extraction, without the command text."""
    if result is None:
        return None
    return {"package": result["package"], "asar_sha256": result["source"]["asar_sha256"],
            "entry": result["source"]["entry"], "snippet_sha256": result["source"]["snippet_sha256"]}


def render_report(report):
    lines = ["# ZCode %s: %s" % (report["zcode_version"], report["mode"]), "",
             "Routine: **%s**. Previous release %s supports ZCode %s." % (
                 "yes" if report["routine"] else "no", report["previous"]["tag"],
                 report["previous"]["zcode"]), ""]
    if report["reasons"]:
        lines += ["## Needs adaptation", ""] + ["- " + reason for reason in report["reasons"]] + [""]
    probe = report["probe"]
    lines += ["## Client SSH probe", "",
              "- Command length %d, SHA-256 `%s`; %s the current fixture." % (
                  probe["length"], probe["sha256"], "differs from" if probe["changed"] else "identical to"),
              "- The client %s a glibc older than 2.28." % ("warns about" if probe["libc_policy"] == "warn"
                                                             else "rejects" if probe["libc_policy"] == "throw"
                                                             else "handles unknownly with"),
              "- Windows package: %s." % ("not inspected" if probe["windows"] is None else
                                          "`%s`" % probe["windows"]["package"]["sha256"]),
              "- Linux package: `%s`." % probe["linux"]["package"]["sha256"], ""]
    if report["server"]:
        lines += ["## Server archive", "",
                  "- `%s`" % report["server"]["url"],
                  "- %d bytes, SHA-256 `%s`" % (report["server"]["size_bytes"], report["server"]["sha256"]), ""]
    facts = report["archive"]
    if facts:
        lines += ["## Archive comparison with %s" % report["previous"]["zcode"], "",
                  "- ELF files: %d, added %d, removed %d, changed %d." % (
                      facts["elf_count"], len(facts["elf_added"]), len(facts["elf_removed"]), len(facts["elf_changed"])),
                  "- Files: %d total, %d added, %d removed, %d changed in place." % (
                      facts["files"], len(facts["files_added"]), len(facts["files_removed"]), len(facts["files_changed"])),
                  "- Bootstrap identical: %s. Node %s. ZCODE_MIN_COMPATIBLE_VERSION %s." % (
                      facts["bootstrap_identical"], facts["node_version"], facts["min_compatible_version"]),
                  "- Option markers: %s." % facts["option_markers"], ""]
    return "\n".join(lines)


def command_classify(args):
    version = args.zcode_version
    if not VERSION.match(version):
        raise ValueError("The ZCode version must look like 4.2.2")
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    meta = load_json(ROOT / "compatibility.json")
    report = {"schema_version": 1, "date": time.strftime("%Y-%m-%d", time.gmtime()),
              "mode": classify_target(version, meta["source_server"]["version"], args.publish, args.published),
              "zcode_version": version, "previous": previous_of(meta),
              "server": None, "archive": None, "reasons": []}
    descriptor_url = "%s/%s/source-server-release.json" % (CDN, version)
    report["descriptor"] = fetch_json(descriptor_url)
    server = server_archive_of(report["descriptor"], version)
    if args.server_archive:
        server["path"] = str(Path(args.server_archive).resolve())
        if Path(server["path"]).stat().st_size != server["size_bytes"] or digest_file(server["path"]) != server["sha256"]:
            raise ValueError("The provided server archive does not match the official descriptor")
    report["server"] = server
    if report["mode"] == "revalidation" and server["sha256"] != meta["source_server"]["sha256"]:
        report["reasons"].append("The official archive of the pinned version was published again with another hash")
    # A revalidation keeps the pinned server archive and only rechecks the client.
    linux = desktop_probe("linux", version, work, args.linux_package)
    windows = None
    try:
        if not args.linux_only:
            windows = desktop_probe("windows", version, work, args.windows_package)
    except WindowsUnavailable as error:
        print("release_automation: " + str(error), file=sys.stderr)
        return 3
    if windows and (windows["probe"] != linux["probe"] or windows["libc_policy"] != linux["libc_policy"]):
        raise ValueError("The Windows and Linux desktop packages build different SSH probes")
    probe = linux["probe"]
    fixture = read_text(ROOT / PROBE_FIXTURE)
    report["probe"] = {"text": probe, "sha256": linux["sha256"], "length": len(probe),
                       "changed": probe + "\n" != fixture, "libc_policy": linux["libc_policy"],
                       "windows": probe_summary(windows), "linux": probe_summary(linux)}
    sys.path.insert(0, str(ROOT / "tests"))
    from ssh_harness import client_exec_command
    if client_exec_command(probe) != linux["wrapped"]:
        raise ValueError("tests/ssh_harness.py no longer matches the desktop shell wrapper")
    if report["mode"] == "release":
        server["path"] = str(download(server["url"], work / "zcode-server-linux-x64.tar.gz",
                                      server["size_bytes"], server["sha256"]))
        previous = meta["source_server"]
        previous_path = Path(args.previous_archive or download(previous["url"], work / "previous-server.tar.gz",
                                                              previous["size_bytes"], previous["sha256"])).resolve()
        if previous_path.stat().st_size != previous["size_bytes"] or digest_file(previous_path) != previous["sha256"]:
            raise ValueError("The previous archive does not match the pinned official identity")
        current_tree = extract_official(server["path"], work / "current")
        previous_tree = extract_official(previous_path, work / "previous")
        facts, reasons = compare_archives(previous_tree, current_tree,
                                          expected_node_version(ROOT / "src/source_server.py"))
        if facts["executables"] != meta["source_server"].get("executables"):
            reasons.append("The exact patch targets differ from the pinned executable hashes")
        report["archive"], report["reasons"] = facts, reasons
        report["executables"] = facts["executables"]
    report["routine"] = not report["reasons"]
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    write_text(args.report, text)
    if args.markdown:
        write_text(args.markdown, render_report(report))
    print("ZCode %s: %s, routine=%s" % (version, report["mode"], report["routine"]))
    return 0


# ---------------------------------------------------------------- tracking

def manifest_version(text):
    """Return the version the official update manifest serves to the desktop."""
    found = re.search(r"^version:[ \t]*(.+?)[ \t]*$", text, re.M)
    version = found.group(1).strip().strip("'\"") if found else ""
    if not VERSION.match(version):
        raise ValueError("The official update manifest names no version")
    return version


def changelog_versions(text):
    """Return the versions the official changelog lists with their release date."""
    return set(re.findall(r">(\d+\.\d+\.\d+)</span>\s*<span[^>]*>\s*Released\b", text))


def unreleased_versions(root, handled, manifest_url=MANIFEST, changelog_url=CHANGELOG):
    """Return the ZCode versions to support, oldest first, and whether the changelog was read.

    A version is released when the update manifest serves it or the changelog lists it, so a
    version superseded between two checks is still supported. The manifest is what the desktop
    reads; the changelog is markup that may change, and without it only the manifest is tracked.
    """
    pinned = load_json(Path(root) / "compatibility.json")["tool_version"]
    released = [manifest_version(fetch_text(manifest_url))]
    try:
        released += changelog_versions(fetch_text(changelog_url))
    except (ValueError, OSError) as error:
        print("release_automation: the changelog could not be read: " + str(error), file=sys.stderr)
    tracked = [version for version in set(released) - set(handled) if version_key(version) > version_key(pinned)]
    return sorted(tracked, key=version_key), len(released) > 1


def command_track(args):
    versions, changelog_read = unreleased_versions(ROOT, args.handled, args.manifest_url, args.changelog_url)
    for version in versions:
        print(version)
    # The run may continue without the changelog, but a version superseded between two checks can be missed.
    return 0 if changelog_read else 4


# ---------------------------------------------------------------- release preparation

def version_key(version):
    return tuple(int(part) for part in version.split("."))


def release_identity(version):
    """The tag, bundle and top-level directory of the release for a ZCode version."""
    return {"tag": "v" + version, "zcode": version, "bundle": BUNDLE % version, "directory": DIRECTORY % version}


def previous_of(meta):
    """The published release a run upgrades or repairs from, as the report names it.

    finalize leaves the published release itself here, so the next run starts from it;
    a candidate tree still names the release it replaces.
    """
    return dict(meta["previous_release"], tool_version=meta["tool_version"])


def classify_target(version, pinned, publish, published):
    """Return the run mode for a ZCode version, or refuse it.

    A newer version is a release. The pinned version is only revalidated, and
    publishing it is refused once its tag exists: a published version is never
    released twice. An older version is always refused; the workflow only moves
    forward.
    """
    if version_key(version) < version_key(pinned):
        raise ValueError("ZCode %s is older than the pinned release %s" % (version, pinned))
    if version != pinned:
        return "release"
    if publish and published:
        raise ValueError("ZCode %s is already published as v%s; the pinned version is only revalidated in a dry run"
                         % (version, version))
    return "revalidation"


def probe_sources(report):
    """Describe where the probe came from, naming a Windows package that was skipped."""
    linux = report["probe"]["linux"]["package"]
    windows = report["probe"]["windows"]
    if windows:
        return ("the official ZCode %s Windows x64 installer (package SHA-256 %s, app.asar SHA-256 %s) "
                "and the Linux x64 rpm (package SHA-256 %s), which build the same command") % (
            report["zcode_version"], windows["package"]["sha256"], windows["asar_sha256"], linux["sha256"])
    return ("the official ZCode %s Linux x64 rpm (package SHA-256 %s); the Windows installer was not "
            "inspected in this run") % (report["zcode_version"], linux["sha256"])


def probe_statement(report):
    probe = report["probe"]
    policy = {"warn": "warns about", "throw": "rejects"}.get(probe["libc_policy"], "handles unknownly with")
    return ("The probe fixture is the exact command built by buildSourceServerProbeCommand in the desktop "
            "Host bundle, extracted statically from %s. It %s the previous fixture (%d characters). The client "
            "%s a glibc older than 2.28.") % (
        probe_sources(report), "differs from" if probe["changed"] else "is identical to", probe["length"], policy)


def probe_limitation(report):
    """What compatibility.json states about the probe; the package hashes are in the client fields."""
    probe = report["probe"]
    policy = {"warn": "warns about", "throw": "rejects"}.get(probe["libc_policy"], "handles unknownly with")
    windows = report["probe"]["windows"]
    source = ("the official ZCode %s desktop packages" if windows
              else "the official ZCode %s Linux rpm (the Windows installer was not inspected in this run)"
              ) % report["zcode_version"]
    return ("The probe fixture is the exact command built by %s and %s the previous fixture. The client %s a glibc "
            "older than 2.28.") % (source, "differs from" if probe["changed"] else "is identical to", policy)


def pending_validation(meta, date):
    """Validation entries for a candidate; nothing is marked passed before CI runs."""
    def pending():
        return {"status": "pending", "date": date, "note": "Filled by the release pipeline after validation."}
    return {
        "client_probe_static_verification": pending(),
        "isolated_source_server_integration": pending(),
        "isolated_version_upgrade": pending(),
        "host_reboot": meta["validation"].get("host_reboot", {
            "status": "excluded-by-user", "date": date,
            "note": "The existing exclusion remains in effect; no host reboot is performed."}),
        "pending": ["client_probe_static_verification", "isolated_source_server_integration",
                    "isolated_version_upgrade"]}


def record_markdown(report, date, runtime_id):
    server, probe, facts, previous = report["server"], report["probe"], report["archive"], report["previous"]
    added, removed, changed = (len(facts[k]) for k in ("files_added", "files_removed", "files_changed"))
    return "\n".join([
        "# ZCode %s validation record" % report["zcode_version"], "",
        "Generated by the release automation on %s for release v%s: a routine adaptation of the ZCode %s release." % (
            date, report["zcode_version"], previous["zcode"]), "",
        "## Pinned inputs", "",
        "- [Official release descriptor](%s/%s/source-server-release.json)." % (CDN, report["zcode_version"]),
        "- [Official Linux x64 archive](%s)." % server["url"],
        "- Size: %s bytes." % "{:,}".format(server["size_bytes"]),
        "- SHA-256: `%s`." % server["sha256"],
        "- Runtime identity: `%s` (unchanged)." % runtime_id, "",
        "## Client SSH probe", "",
        probe_statement(report), "",
        "## Archive comparison", "",
        "A file-by-file comparison with the official %s archive found:" % previous["zcode"], "",
        "- All %d ELF files are byte-identical; none was added or removed, so the patch targets keep the hashes "
        "pinned in [compatibility.json](../compatibility.json). `bin/zcode` is byte-identical as well." % facts["elf_count"],
        "- `manifest.json` keeps the %s Node version and the component shape. `ZCODE_MIN_COMPATIBLE_VERSION` is "
        "\"%s\"; the option markers used by the helper keep their counts (%s)." % (
            facts["node_version"], facts["min_compatible_version"],
            ", ".join("%s %d" % item for item in sorted(facts["option_markers"].items()))),
        "- Files: %d added, %d removed, %d changed in place; none of them is an ELF file. No server-side behavior "
        "change was required in `src/source_server.py`; the release pins the new identities%s." % (
            added, removed, changed, " and regenerates the SSH probe fixture" if probe["changed"] else ""), "",
        "## Validation", "",
        "Pending: filled in by the release pipeline after the CentOS 7 container integration.", ""])


def revalidation_markdown(report, date):
    return "\n".join([
        "", "## Revalidation (%s)" % date, "",
        "Generated by the release automation. The official %s server archive and the pinned runtime are "
        "unchanged; no new ZCode version is supported. %s" % (report["zcode_version"], probe_statement(report)), "",
        "### Validation", "",
        "Pending: filled in by the release pipeline after the CentOS 7 container integration.", ""])


VERIFICATION_PENDING = "Automated verification is pending in the release pipeline."


def release_notes(zcode, verification):
    """Render docs/RELEASE_NOTES.md; it is published verbatim by the release workflow.

    The notes name the ZCode version of the release and nothing about earlier releases.
    """
    return "\n".join([
        "<!-- Generated by scripts/release_automation.py and published verbatim as the release body; GitHub renders "
        "each source newline as a line break, so keep every paragraph on a single long line. -->",
        "",
        "Windows x64 ZCode %s over SSH to CentOS 7 x86-64, with the bundled private runtime. No root "
        "access is required; the Windows client stays unchanged." % zcode,
        "",
        "Download `%s` (+ `.sha256`) and follow the "
        "[installation guide](%s/blob/v%s/README.md#quick-start). To upgrade an existing installation, see "
        "[upgrade or repair](%s/blob/v%s/README.md#upgrade-and-maintenance)." % (
            BUNDLE % zcode, GITHUB, zcode, GITHUB, zcode),
        "",
        verification,
        "",
        "Details: [validation record](%s/blob/v%s/%s) · "
        "[upgrade policy](%s/blob/v%s/docs/UPGRADE_POLICY.md). Other ZCode versions: use the release tagged "
        "with that version under [releases](%s/releases)." % (GITHUB, zcode, RECORD, GITHUB, zcode, GITHUB),
        ""])


def verification_line(report, results, date):
    upgrade = results.get("upgrade", {}).get("kind")
    source = ("the official ZCode %s Windows installer and Linux rpm" if report["probe"].get("windows")
              else "the official ZCode %s Linux rpm") % report["zcode_version"]
    return ("Automated verification passed on %s: the SSH probe extracted statically from %s, the integration "
            "suite in a CentOS 7 container, and %s. Windows desktop acceptance is not part of the automated "
            "checks.") % (
        date, source, "a same-version repair" if upgrade == "repair" else "an upgrade from the previous "
        "published release")


def prepare_release(root, report, date):
    """Rewrite the release data at root for the run described by report.

    README.md and docs/UPGRADE_POLICY.md carry no version and are never
    modified: a run changes the metadata, the probe fixture and the generated
    documents only.
    """
    root = Path(root)
    if not report["routine"]:
        raise ValueError("The release needs manual adaptation: " + "; ".join(report["reasons"]))
    meta = load_json(root / "compatibility.json")
    if report["previous"] != previous_of(meta):
        raise ValueError("The report was classified against a different tree state")
    old_zcode = meta["source_server"]["version"]
    release = report["mode"] == "release"
    zcode = report["zcode_version"]

    if report["probe"]["changed"]:
        write_text(root / PROBE_FIXTURE, report["probe"]["text"] + "\n")
    if digest_file(root / PROBE_FIXTURE) != report["probe"]["sha256"]:
        raise ValueError("The probe fixture does not match the report")

    if release:
        for key in ("version", "target", "size_bytes", "sha256", "url"):
            meta["source_server"][key] = report["server"][key]
        meta["source_server"]["executables"] = report["executables"]
    meta["tool_version"], meta["status"] = zcode, "candidate"
    # Nothing is verified for the candidate until the pipeline passes, not even in a
    # revalidation that keeps the previously verified ZCode version.
    meta["verified_zcode_versions"] = []
    meta["candidate_zcode_versions"] = [zcode]
    meta["client"]["version"] = zcode
    windows = report["probe"]["windows"]
    meta["client"]["host_bundle_sha256"] = windows["asar_sha256"] if windows else None
    meta["client"]["desktop_package"] = dict((k, windows["package"][k]) for k in ("url", "sha256")) if windows else None
    meta["probe_sha256"] = report["probe"]["sha256"]
    meta["validation"] = pending_validation(meta, date)
    meta["limitations"][0] = "Pin the desktop to ZCode %s; the probe cannot identify the client version." % zcode
    meta["limitations"][2] = probe_limitation(report)
    if release:
        # While the tree is a candidate, the release it replaces is the upgrade source.
        meta["previous_release"] = release_identity(old_zcode)
    save_json(root / "compatibility.json", meta)
    # The CLI reports the release version from the metadata it ships with.
    reported = run([root / "bin" / "zcode-centos7", "--version"]).split()
    if reported != ["zcode-centos7", meta["tool_version"]]:
        raise ValueError("The CLI reports %s, not the release version %s" % (" ".join(reported), meta["tool_version"]))

    write_text(root / "docs/RELEASE_NOTES.md", release_notes(zcode, VERIFICATION_PENDING))
    record = root / RECORD
    if release:
        write_text(record, record_markdown(report, date, meta["runtime"]["id"]))
    else:
        text = read_text(record) if record.exists() else "# ZCode %s validation record\n" % zcode
        write_text(record, text.rstrip("\n") + "\n" + revalidation_markdown(report, date))
    return {"tool_version": meta["tool_version"], "zcode_version": zcode, "mode": report["mode"],
            "previous": report["previous"], "probe_changed": report["probe"]["changed"]}


def upgrade_sentence(results):
    """Describe the upgrade path that was exercised, as one sentence."""
    upgrade = results.get("upgrade", {})
    if upgrade.get("kind") == "repair":
        return "A same-version repair from release %s refreshed the versioned state and support files in place." % \
            upgrade.get("from_release", "the previous release")
    return "A real upgrade from release %s with ZCode %s, including rollback after an injected post-activation fault." % \
        (upgrade.get("from_release", "the previous release"), upgrade.get("from_zcode", "the previous version"))


def validation_markdown(report, results, date):
    version = report["zcode_version"]
    tests = "%d Python unit tests" % results["unit_tests"] if results.get("unit_tests") else "the Python unit tests"
    return "\n".join([
        "Automated checks passed on %s. They ran on the runner and, except for ShellCheck, again in a %s container "
        "on kernel `%s` (%s):" % (date, results.get("image", "CentOS 7"), results.get("kernel", "unknown"),
                                  results.get("runner", "runner")),
        "",
        "- Syntax checks, CLI regressions, all %s and ShellCheck." % tests,
        "- The integration suite with the official %s archive in a temporary HOME: fresh and repeated installation, "
        "repair, the exact SSH probe and its fallback, daemon handshake, rollback and recovery, and uninstall." % version,
        "- %s" % upgrade_sentence(results),
        "",
        "The release bundle is built from the merged commit by the release workflow." if report["mode"] == "release"
        else "The official server archive and the pinned runtime are unchanged; no new ZCode version is supported.",
        "Windows desktop acceptance and host reboot recovery are not part of the automated checks.", ""])


def finalize_release(root, report, results, date):
    """Record the validation results of a prepared candidate as passed evidence."""
    root = Path(root)
    meta = load_json(root / "compatibility.json")
    if meta["status"] != "candidate" or meta["tool_version"] != report["zcode_version"] \
            or not meta["validation"]["pending"]:
        raise ValueError("The tree is not the candidate prepared from this report")
    # prepare has moved previous_release on for a new version, so the pinned archive is what ties the tree to the report.
    if meta["source_server"]["sha256"] != report["server"]["sha256"]:
        raise ValueError("The tree does not pin the official archive of this report")
    version = meta["source_server"]["version"]
    passed = lambda note: {"status": "passed", "date": date, "note": note}
    meta["status"] = "stable"
    meta["verified_zcode_versions"] = [version]
    meta["validation"]["client_probe_static_verification"] = passed(probe_statement(report))
    meta["validation"]["isolated_source_server_integration"] = passed(
        "CentOS 7 container on kernel %s (%s): fresh install, repeated install, the exact SSH probe and wrapper, "
        "corruption fallback, daemon handshake, rollback, recovery and uninstall." % (
            results.get("kernel", "unknown"), results.get("runner", "runner")))
    meta["validation"]["isolated_version_upgrade"] = passed(upgrade_sentence(results) + " Exercised in the CentOS 7 "
                                                           "container with the previous published release bundle.")
    meta["validation"]["pending"] = []
    # Once published, this release is what a later run upgrades or repairs from.
    meta["previous_release"] = release_identity(version)
    save_json(root / "compatibility.json", meta)
    record = root / RECORD
    heading = "### Validation" if report["mode"] == "revalidation" else "## Validation"
    text = read_text(record)
    write_text(record, text[:text.rindex(heading)] + validation_markdown(report, results, date))
    write_text(root / "docs/RELEASE_NOTES.md",
               release_notes(meta["tool_version"], verification_line(report, results, date)))
    return {"tool_version": meta["tool_version"], "zcode_version": version}


def command_prepare(args):
    summary = prepare_release(ROOT, load_json(args.report), args.date or time.strftime("%Y-%m-%d", time.gmtime()))
    if args.output:
        save_json(args.output, summary)
    print("Prepared release v%s for ZCode %s (%s)" % (summary["tool_version"], summary["zcode_version"], summary["mode"]))
    return 0


def command_finalize(args):
    summary = finalize_release(ROOT, load_json(args.report), load_json(args.results),
                               args.date or time.strftime("%Y-%m-%d", time.gmtime()))
    print("Finalized release v%s for ZCode %s" % (summary["tool_version"], summary["zcode_version"]))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    probe = commands.add_parser("probe", help="extract the SSH probe from a desktop app.asar")
    probe.add_argument("--asar", required=True)
    probe.add_argument("--json", help="write the result here instead of stdout")
    probe.add_argument("--write-fixture", action="store_true", help="regenerate " + PROBE_FIXTURE)
    probe.set_defaults(run=command_probe)
    track = commands.add_parser("track", help="print the released ZCode versions that are not supported, oldest first")
    track.add_argument("--handled", action="append", default=[], metavar="VERSION",
                       help="a version that has its tag or an open adaptation issue; repeatable")
    track.add_argument("--manifest-url", default=MANIFEST,
                       help="read the update manifest from this URL instead of the official one")
    track.add_argument("--changelog-url", default=CHANGELOG,
                       help="read the changelog from this URL instead of the official one")
    track.set_defaults(run=command_track)
    classify = commands.add_parser("classify", help="compare a ZCode version with the pinned release")
    classify.add_argument("--zcode-version", required=True)
    classify.add_argument("--work", required=True, help="empty directory for downloads and extraction")
    classify.add_argument("--report", required=True)
    classify.add_argument("--markdown", help="human-readable report, used as the PR body")
    classify.add_argument("--server-archive", help="use this official server archive instead of downloading")
    classify.add_argument("--previous-archive", help="use this earlier official archive instead of downloading")
    classify.add_argument("--windows-package", help="use this Windows installer instead of downloading")
    classify.add_argument("--linux-package", help="use this Linux rpm instead of downloading")
    classify.add_argument("--linux-only", action="store_true",
                          help="skip the Windows installer and record it as not inspected")
    classify.add_argument("--publish", action="store_true",
                          help="the run will merge and release; the pinned version is then refused once its tag exists")
    classify.add_argument("--published", action="store_true",
                          help="the tag v<version> already exists on origin (the workflow checks with git ls-remote)")
    classify.set_defaults(run=command_classify)
    prepare = commands.add_parser("prepare", help="rewrite the tree for a routine release")
    prepare.add_argument("--report", required=True)
    prepare.add_argument("--date", help="release date, default today (UTC)")
    prepare.add_argument("--output", help="write a short summary here")
    prepare.set_defaults(run=command_prepare)
    finalize = commands.add_parser("finalize", help="record passed validation as release evidence")
    finalize.add_argument("--report", required=True)
    finalize.add_argument("--results", required=True, help="validation results written by the pipeline")
    finalize.add_argument("--date", help="release date, default today (UTC)")
    finalize.set_defaults(run=command_finalize)
    args = parser.parse_args()
    if not getattr(args, "run", None):
        parser.print_help()
        return 2
    try:
        return args.run(args)
    except WindowsUnavailable as error:
        print("release_automation: " + str(error), file=sys.stderr)
        return 3
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        print("release_automation: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
