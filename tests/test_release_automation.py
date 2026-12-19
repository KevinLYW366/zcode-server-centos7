#!/usr/bin/env python3
"""Unit tests for scripts/release_automation.py; no network and no vendor downloads."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_automation", str(ROOT / "scripts/release_automation.py"))
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)

# Files prepare_release and finalize_release rewrite; copied from the real tree.
TREE_FILES = ("bin/zcode-centos7", "compatibility.json", "src/ssh_probe.sh", "README.md",
              "docs/RELEASE_NOTES.md", "docs/UPGRADE_POLICY.md", "docs/ZCODE_4_2_1_COMPATIBILITY.md")
# Paths the helper patches or loads; the automation must check the same ones.
HELPER_PATHS = ra.PATCH_TARGETS + (
    "runtime/tools/ripgrep/rg", "runtime/node_modules/node-pty/lib/index.js",
    "runtime/node_modules/node-pty/prebuilds/linux-x64/pty.node",
    "runtime/node_modules/koffi/build/koffi/linux_x64/koffi.node",
    "runtime/node_modules/unsafe-pointer/prebuilds/linux-x64/unsafe-pointer.glibc.node",
    "runtime/node_modules/@napi-rs/keyring-linux-x64-gnu/keyring.linux-x64-gnu.node")
RESULTS = {"image": "centos:7", "kernel": "6.8.0-test", "runner": "test runner", "unit_tests": 3,
           "upgrade": {"kind": "cross-version", "from_tool": "0.2.9", "from_zcode": "4.2.1", "status": "passed"}}


def build_asar(path, entries):
    """Write a minimal Electron asar holding the given {name: bytes} entries."""
    header, data = {"files": {}}, b""
    for name, blob in sorted(entries.items()):
        node, parts = header, name.split("/")
        for part in parts[:-1]:
            node = node["files"].setdefault(part, {"files": {}})
        node["files"][parts[-1]] = {"size": len(blob), "offset": str(len(data))}
        data += blob
    raw = json.dumps(header).encode()
    padded = raw + b"\x00" * (-len(raw) % 4)
    with open(str(path), "wb") as f:
        f.write(struct.pack("<IIII", 4, 8 + len(padded), 4 + len(padded), len(raw)) + padded + data)
    return path


BUILDER = ("var QT='\"$HOME/.zcode/server\"',bs=\"__ZCODE_PROBE_\";"
           "function uet(e){return[\"set +e\",`printf '${bs}END__\\\\n'`,"
           "...e?[`printf '${bs}RELEASE__\\\\n'`]:[],\"uname -s || exit $?\"].join(\"; \")}"
           "i(uet,\"buildSourceServerProbeCommand\");")
WRAPPER = ("function n(r){return`'${r.replaceAll(\"'\",`'\"'\"'`)}'`}i(n,\"quotePosixShellArg\");"
           "function u(r){return`/bin/sh -c ${n(r)}`}i(u,\"buildPosixShellExecCommand\");")
PROBE = "set +e; printf '__ZCODE_PROBE_END__\\n'; uname -s || exit $?"


def desktop_bundle(path, builder=BUILDER, policy="function fet(e,t,n){n.onLog?.({phase:\"probe\"})}"
                                       "i(fet,\"warnUnsupportedLibc\");"):
    return build_asar(path, {
        "out/host/index.js": (builder + policy).encode(),
        "out/host/chunk-W.js": WRAPPER.encode(),
        "out/host/blob.bin": b"\x7fELF\x00\x00\x00",
        "package.json": b'{"name":"zcode"}'})


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def server_tree(root, elf=b"\x7fELF-node", node_version="22.16.0", version="4.2.1", markers=ra.OPTION_MARKERS):
    """A minimal extracted server archive with the files the comparison reads."""
    write(root / "bin/zcode", "#!/bin/sh\nexec runtime/node runtime/server-cli.js\n")
    write(root / "manifest.json", json.dumps({
        "appVersion": version, "nodeVersion": node_version, "target": "linux-x64", "product": "zcode-server",
        "entrypoints": {"cli": "runtime/server-cli.js"}, "native": ["node-pty"], "tools": ["bfs", "ugrep"],
        "plugins": [], "components": [{"id": "node-runtime", "paths": ["runtime/node"]}]}))
    for relative in ra.REQUIRED_PATHS:
        write(root / relative, elf if relative in HELPER_PATHS else b"script\n")
    write(root / "runtime/node_modules/node-pty/package.json", '{"exports": {}, "main": "x"}' if markers is None
          else '{"exports": {}}')
    write(root / "runtime/server-cli.js", "".join('opt="%s";' % marker for marker in (markers or ())) +
          'ZCODE_MIN_COMPATIBLE_VERSION = true ? "%s" : ZCODE_VERSION;' % version)
    write(root / "runtime/server-core.js", 'ZCODE_MIN_COMPATIBLE_VERSION = true ? "%s" : ZCODE_VERSION;' % version)
    return root


def synthetic_report(mode, zcode, routine=True, probe_changed=False, windows=True):
    probe = "set +e; printf '__ZCODE_PROBE_END__\\\\n'" if probe_changed else \
        (ROOT / "src/ssh_probe.sh").read_text(encoding="utf-8")[:-1]
    package = {"url": "https://example.invalid/package", "sha256": "b" * 64}
    source = {"package": package, "asar_sha256": "c" * 64, "entry": "/out/host/index.js", "snippet_sha256": "d" * 64}
    executables = ra.load_json(ROOT / "compatibility.json")["source_server"]["executables"]
    return {
        "schema_version": 1, "date": "2026-12-19", "mode": mode, "zcode_version": zcode, "routine": routine,
        "reasons": [] if routine else ["ELF files were added, removed or changed"],
        "previous": {"tool_version": "0.2.9", "zcode_version": "4.2.1"},
        "server": {"version": zcode, "target": "linux-x64", "size_bytes": 97769829, "sha256": "a" * 64,
                   "url": "%s/%s/zcode-server-linux-x64.tar.gz" % (ra.CDN, zcode)},
        "executables": executables,
        "archive": {"files": 9736, "files_added": ["a"] * 6, "files_removed": [], "files_changed": ["c"] * 56,
                    "elf_count": 13, "elf_added": [], "elf_removed": [], "elf_changed": [],
                    "bootstrap_identical": True, "node_version": "22.16.0", "manifest_shape_identical": True,
                    "min_compatible_version": zcode, "option_markers": dict((m, 1) for m in ra.OPTION_MARKERS),
                    "option_markers_unchanged": True, "node_pty_exports_only": True,
                    "required_paths_present": True, "executables": executables},
        "probe": {"text": probe, "sha256": hashlib.sha256((probe + "\n").encode()).hexdigest(),
                  "length": len(probe), "changed": probe_changed, "libc_policy": "warn",
                  "windows": source if windows else None,
                  "linux": dict(source, asar_sha256="e" * 64, snippet_sha256="f" * 64)}}

class AsarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-automation.")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_text_entries_skip_binaries_and_other_prefixes(self):
        asar = desktop_bundle(self.root / "app.asar")
        entries = dict(ra.asar_text(asar, "/out/host/"))
        self.assertEqual(set(entries), {"/out/host/index.js", "/out/host/chunk-W.js"})
        self.assertEqual(len(list(ra.asar_text(asar, "/out/"))), 2)
        self.assertEqual(len(list(ra.asar_text(asar, "/"))), 3)

    @unittest.skipIf(shutil.which("node") is None, "node is required for the sandbox")
    def test_extract_probe_reports_command_wrapper_and_policy(self):
        result = ra.extract_probe(desktop_bundle(self.root / "app.asar"))
        self.assertEqual(result["probe"], PROBE)
        self.assertEqual(result["wrapped"], "/bin/sh -c '" + PROBE.replace("'", "'\"'\"'") + "'")
        self.assertEqual(result["libc_policy"], "warn")
        self.assertEqual(result["sha256"], hashlib.sha256((PROBE + "\n").encode()).hexdigest())
        throwing = desktop_bundle(self.root / "throw.asar", policy="function g(e,t){throw new Error(t)}"
                                                           "i(g,\"assertSupportedGlibc\");")
        self.assertEqual(ra.extract_probe(throwing)["libc_policy"], "throw")

    @unittest.skipIf(shutil.which("node") is None, "node is required for the sandbox")
    def test_extract_probe_rejects_unexpected_bundles(self):
        cases = {
            "no name tag": BUILDER.replace("i(uet,", "i(uetX,"),
            "code in the builder": BUILDER.replace('"set +e",', 'require("fs"),'),
            "constants with code": BUILDER.replace("var QT=", "var QT=process.exit(1),x="),
        }
        for label, builder in cases.items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    ra.extract_probe(desktop_bundle(self.root / "bad.asar", builder=builder))
        with self.assertRaisesRegex(ValueError, "too large"):
            ra.builder_snippet(build_asar(self.root / "big.asar", {
                "out/host/index.js": BUILDER.replace('bs="__ZCODE_PROBE_"', 'bs="' + "a" * 9000 + '"').encode()}))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-automation.")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def compare(self, **changes):
        old = server_tree(self.root / "old")
        new = server_tree(self.root / "new", **changes)
        return ra.compare_archives(old, new, "22.16.0")

    def test_identical_binaries_are_routine(self):
        facts, reasons = self.compare()
        self.assertEqual(reasons, [])
        self.assertEqual(facts["elf_count"], len(HELPER_PATHS))
        self.assertTrue(facts["bootstrap_identical"] and facts["manifest_shape_identical"])
        self.assertEqual(facts["min_compatible_version"], "4.2.1")

    def test_binary_changes_need_adaptation(self):
        facts, reasons = self.compare(elf=b"\x7fELF-other")
        self.assertEqual(len(facts["elf_changed"]), len(HELPER_PATHS))
        self.assertTrue(any("ELF" in reason for reason in reasons))
        write(self.root / "new/runtime/node_modules/new.node", b"\x7fELF-new")
        _, reasons = ra.compare_archives(self.root / "old", self.root / "new", "22.16.0")
        self.assertTrue(any("ELF" in reason for reason in reasons))

    def test_node_markers_and_shape_are_checked(self):
        self.assertTrue(any("Node" in reason for reason in self.compare(node_version="24.0.0")[1]))
        self.assertTrue(any("option markers" in reason for reason in self.compare(markers=("--json",))[1]))
        self.assertTrue(any("node-pty" in reason for reason in self.compare(markers=None)[1]))
        self.assertTrue(any("ZCODE_MIN_COMPATIBLE_VERSION" in reason for reason in self.compare(version="")[1]))

    def test_descriptor_must_declare_the_linux_archive(self):
        archive = {"target": "linux-x64", "version": "9.9.9", "fileName": "zcode-server-linux-x64.tar.gz",
                   "sha256": "f" * 64, "sizeBytes": 10}
        good = {"schemaVersion": 1, "version": "9.9.9", "archives": [archive]}
        self.assertEqual(ra.server_archive_of(good, "9.9.9")["url"],
                         "https://cdn-zcode.z.ai/zcode/electron/releases/9.9.9/zcode-server-linux-x64.tar.gz")
        for broken in (dict(good, version="9.9.8"), dict(good, archives=[dict(archive, version="9.9.8")]),
                       dict(good, archives=[dict(archive, sha256="abc")]),
                       dict(good, archives=[dict(archive, sizeBytes=True)]), dict(good, schemaVersion=2)):
            with self.subTest(broken=broken):
                with self.assertRaises(ValueError):
                    ra.server_archive_of(broken, "9.9.9")

    def test_official_archives_are_extracted_safely(self):
        def archive(name, kind):
            path = self.root / (name + ".tar.gz")
            with tarfile.open(str(path), "w:gz") as t:
                info = tarfile.TarInfo(kind)
                info.type = tarfile.SYMTYPE if kind.endswith("link") else tarfile.REGTYPE
                t.addfile(info)
            return path
        self.assertEqual(ra.extract_official(archive("good", "zcode-server-linux-x64/bin"), self.root / "ok").name,
                         "zcode-server-linux-x64")
        for name, kind in (("escape", "../x"), ("absolute", "/x"), ("link", "zcode-server-linux-x64/link")):
            with self.subTest(kind):
                with self.assertRaises(ValueError):
                    ra.extract_official(archive(name, kind), self.root / name)


class VersionTextTests(unittest.TestCase):
    def test_next_tool_version(self):
        self.assertEqual(ra.next_tool_version("0.2.9"), "0.2.10")
        self.assertEqual(ra.next_tool_version("0.2.10"), "0.2.11")
        self.assertEqual(ra.next_tool_version("0.3.0-rc.1"), "0.3.0")

    def test_version_tokens_are_whole_and_may_chain(self):
        text = "v0.2.8, 0.2.9-zcode-4.2.1-x86_64, 0.2.90, 10.2.9, 4.2.1.5 and 4.2.1."
        shifted, counts = ra.shift_versions(text, [("0.2.9", "0.2.10", 1), ("0.2.8", "0.2.9", 1)])
        self.assertEqual(shifted, "v0.2.9, 0.2.10-zcode-4.2.1-x86_64, 0.2.90, 10.2.9, 4.2.1.5 and 4.2.1.")
        self.assertEqual(counts, [1, 1])
        with self.assertRaisesRegex(ValueError, "at least 1"):
            ra.shift_versions("nothing here", [("0.2.9", "0.2.10", 1)])


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-automation.")
        self.root = Path(self.temp.name)
        for relative in TREE_FILES:
            write(self.root / relative, (ROOT / relative).read_bytes())

    def tearDown(self):
        self.temp.cleanup()

    def test_maintenance_release_bumps_the_tool_and_keeps_the_server(self):
        report = synthetic_report("maintenance", "4.2.1")
        summary = ra.prepare_release(self.root, report, "2026-12-19")
        self.assertEqual(summary["tool_version"], "0.2.10")
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual((meta["status"], meta["tool_version"], meta["source_server"]["version"]),
                         ("candidate", "0.2.10", "4.2.1"))
        self.assertEqual(meta["verified_zcode_versions"], ["4.2.1"])
        self.assertEqual(meta["validation"]["pending"], ["client_probe_static_verification",
                                                         "isolated_source_server_integration",
                                                         "isolated_version_upgrade"])
        self.assertIn('readonly PROGRAM_VERSION="0.2.10"', (self.root / "bin/zcode-centos7").read_text(encoding="utf-8"))
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn("| ZCode | 4.2.1 | 4.2.0 |", readme)
        self.assertIn("[v0.2.9](https://github.com/KevinLYW366/zcode-server-centos7/blob/v0.2.9/README.md)", readme)
        self.assertNotIn("3.16.2 |", readme)
        notes = (self.root / "docs/RELEASE_NOTES.md").read_text(encoding="utf-8")
        self.assertIn("Upgrading from 0.2.9 / ZCode 4.2.1:", notes)
        self.assertIn("Automated verification is pending in the release pipeline.", notes)
        ra.finalize_release(self.root, report, dict(RESULTS, upgrade={"kind": "repair", "from_tool": "0.2.9"}), "2026-12-19")
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual(meta["status"], "stable")
        self.assertEqual(meta["validation"]["pending"], [])
        self.assertEqual(meta["validation"]["isolated_version_upgrade"]["status"], "passed")
        record = (self.root / "docs/ZCODE_4_2_1_COMPATIBILITY.md").read_text(encoding="utf-8")
        self.assertIn("## Maintenance release 0.2.10 (2026-12-19)", record)
        self.assertIn("same-version repair from tool 0.2.9", record)
        self.assertIn("Automated verification passed on 2026-12-19", (self.root / "docs/RELEASE_NOTES.md").read_text(encoding="utf-8"))

    def test_release_pins_the_new_version_and_regenerates_the_probe(self):
        report = synthetic_report("release", "4.2.2", probe_changed=True)
        summary = ra.prepare_release(self.root, report, "2026-12-19")
        self.assertEqual((summary["tool_version"], summary["zcode_version"]), ("0.2.10", "4.2.2"))
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual((meta["candidate_zcode_versions"], meta["client"]["version"], meta["source_server"]["version"]),
                         (["4.2.2"], "4.2.2", "4.2.2"))
        self.assertEqual((meta["client"]["host_bundle_sha256"], meta["client"]["desktop_package"]["sha256"]),
                         ("c" * 64, "b" * 64))
        self.assertEqual((self.root / "src/ssh_probe.sh").read_text(encoding="utf-8"), report["probe"]["text"] + "\n")
        self.assertEqual(meta["probe_sha256"], ra.digest_file(self.root / "src/ssh_probe.sh"))
        self.assertEqual(meta["previous_releases"][0], {"zcode": "4.2.1", "tool": "0.2.9"})
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn("Release **0.2.10** supports **Windows x64 ZCode 4.2.2**", readme)
        self.assertIn("releases/4.2.2/zcode-server-linux-x64.tar.gz", readme)
        self.assertIn("(docs/ZCODE_4_2_2_COMPATIBILITY.md)", readme)
        notes = (self.root / "docs/RELEASE_NOTES.md").read_text(encoding="utf-8")
        self.assertIn("Upgrading from 0.2.9 / ZCode 4.2.1:", notes)
        self.assertIn("<official 4.2.2 archive>", notes)
        policy = (self.root / "docs/UPGRADE_POLICY.md").read_text(encoding="utf-8")
        self.assertIn("The **0.2.10** release supports Windows x64 ZCode", policy)
        self.assertIn("upgrade source for `0.2.10` is tool `0.2.9` with ZCode\n4.2.1.", policy)
        record = (self.root / "docs/ZCODE_4_2_2_COMPATIBILITY.md").read_text(encoding="utf-8")
        self.assertIn("# ZCode 4.2.2 compatibility", record)
        self.assertIn("- All 13 ELF files are byte-identical", record)
        self.assertIn("6 added, 0 removed, 56 changed in place", record)
        ra.finalize_release(self.root, report, RESULTS, "2026-12-19")
        record = (self.root / "docs/ZCODE_4_2_2_COMPATIBILITY.md").read_text(encoding="utf-8")
        self.assertNotIn("Pending:", record)
        self.assertIn("real upgrade from tool 0.2.9 with ZCode 4.2.1", record)
        self.assertEqual(ra.load_json(self.root / "compatibility.json")["verified_zcode_versions"], ["4.2.2"])

    def test_linux_only_release_records_the_missing_windows_check(self):
        report = synthetic_report("release", "4.2.2", windows=False)
        ra.prepare_release(self.root, report, "2026-12-19")
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertIsNone(meta["client"]["host_bundle_sha256"])
        self.assertIsNone(meta["client"]["desktop_package"])
        self.assertIn("the Windows installer was not inspected in this run", meta["limitations"][2])

    def test_unroutine_or_stale_reports_are_refused(self):
        with self.assertRaisesRegex(ValueError, "manual adaptation"):
            ra.prepare_release(self.root, synthetic_report("release", "4.2.2", routine=False), "2026-12-19")
        stale = synthetic_report("maintenance", "4.2.1")
        stale["previous"]["tool_version"] = "0.2.8"
        with self.assertRaisesRegex(ValueError, "different tree state"):
            ra.prepare_release(self.root, stale, "2026-12-19")
        with self.assertRaisesRegex(ValueError, "not the candidate"):
            ra.finalize_release(self.root, synthetic_report("maintenance", "4.2.1"), RESULTS, "2026-12-19")

    def test_helper_constants_match_the_helper_source(self):
        # The helper quotes native modules relative to runtime/node_modules.
        quoted = [path for path in HELPER_PATHS if not path.startswith("runtime/node_modules/")] + [
            "runtime/node_modules/node-pty/lib/index.js",
            "node-pty/prebuilds/linux-x64/pty.node", "koffi/build/koffi/linux_x64/koffi.node",
            "unsafe-pointer/prebuilds/linux-x64/unsafe-pointer.glibc.node",
            "@napi-rs/keyring-linux-x64-gnu/keyring.linux-x64-gnu.node"]
        source = (ROOT / "src/source_server.py").read_text(encoding="utf-8")
        for literal in quoted:
            self.assertIn('"%s"' % literal, source, literal)
        for path in HELPER_PATHS:
            self.assertIn(path, ra.REQUIRED_PATHS)
        for marker in ra.OPTION_MARKERS:
            self.assertIn('"%s"' % marker, source, marker)
        self.assertEqual(ra.expected_node_version(ROOT / "src/source_server.py"), "22.16.0")


class RealArchiveTests(unittest.TestCase):
    """Opt-in: ZCODE_ARCHIVE_PAIR=old.tar.gz,new.tar.gz compares real official archives."""

    def test_real_pair(self):
        pair = os.environ.get("ZCODE_ARCHIVE_PAIR")
        if not pair:
            self.skipTest("set ZCODE_ARCHIVE_PAIR to compare real official archives")
        old, new = pair.split(",")
        with tempfile.TemporaryDirectory(prefix="zcode-automation.") as directory:
            node = ra.expected_node_version(ROOT / "src/source_server.py")
            facts, reasons = ra.compare_archives(ra.extract_official(old, Path(directory) / "old"),
                                                 ra.extract_official(new, Path(directory) / "new"), node)
        print("ELF %d, added %d, removed %d, changed %d; reasons %s" % (
            facts["elf_count"], len(facts["elf_added"]), len(facts["elf_removed"]), len(facts["elf_changed"]), reasons))
        self.assertTrue(len(facts["elf_changed"]) < facts["elf_count"])


if __name__ == "__main__":
    unittest.main()
