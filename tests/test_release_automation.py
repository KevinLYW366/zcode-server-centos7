#!/usr/bin/env python3
"""Unit tests for scripts/release_automation.py; loopback HTTP only, no vendor downloads."""

import argparse
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_automation", str(ROOT / "scripts/release_automation.py"))
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)

# Files a run may rewrite and the static documents it must leave alone; copied from the real tree.
TREE_FILES = ("bin/zcode-centos7", "compatibility.json", "src/ssh_probe.sh", "README.md",
              "docs/RELEASE_NOTES.md", "docs/UPGRADE_POLICY.md", ra.RECORD)
# Version-specific facts belong to compatibility.json, the release notes and the validation record.
VERSION_TOKEN = re.compile(r"ZCode[\s\n]+[34]\.\d+\.\d+|zcode-[34]\.\d+\.\d+|\bv[34]\.\d+\.\d+\b"
                           r"|ZCODE_\d+_\d+_\d+|\b0\.[12]\.\d+\b")
# The releases numbered before the scheme of schema 3 were deleted; no document names them any more.
DELETED_RELEASE = re.compile(r"Upgrading from|\bv0\.\d+\.\d+\b|\b0\.[12]\.\d+\b")
# Paths the helper patches or loads; the automation must check the same ones.
HELPER_PATHS = ra.PATCH_TARGETS + (
    "runtime/tools/ripgrep/rg", "runtime/node_modules/node-pty/lib/index.js",
    "runtime/node_modules/node-pty/prebuilds/linux-x64/pty.node",
    "runtime/node_modules/koffi/build/koffi/linux_x64/koffi.node",
    "runtime/node_modules/unsafe-pointer/prebuilds/linux-x64/unsafe-pointer.glibc.node",
    "runtime/node_modules/@napi-rs/keyring-linux-x64-gnu/keyring.linux-x64-gnu.node")
def tree_meta():
    """The tree's own metadata. Expected versions follow from it, so the suite also passes on a prepared
    candidate branch, where make test runs in the pipeline."""
    return ra.load_json(ROOT / "compatibility.json")


def next_version(version):
    """The next patch version: what a newer official ZCode release looks like."""
    major, minor, patch = [int(part) for part in version.split(".")]
    return "%d.%d.%d" % (major, minor, patch + 1)


def results(kind="cross-version"):
    """Validation results of one pipeline run over the tree's current release."""
    previous = tree_meta()["previous_release"]
    upgrade = {"kind": kind, "status": "passed", "from_release": previous["tag"]}
    if kind == "cross-version":
        upgrade["from_zcode"] = previous["zcode"]
    return {"image": "centos:7", "kernel": "6.8.0-test", "runner": "test runner", "unit_tests": 3,
            "upgrade": upgrade}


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
    pinned = tree_meta()["source_server"]
    if zcode == pinned["version"]:
        # A revalidation keeps the pinned archive: the report must describe exactly that one.
        server = dict((key, pinned[key]) for key in ("version", "target", "size_bytes", "sha256", "url"))
    else:
        server = {"version": zcode, "target": "linux-x64", "size_bytes": 97769829, "sha256": "a" * 64,
                  "url": "%s/%s/zcode-server-linux-x64.tar.gz" % (ra.CDN, zcode)}
    return {
        "schema_version": 1, "date": "2026-12-19", "mode": mode, "zcode_version": zcode, "routine": routine,
        "reasons": [] if routine else ["ELF files were added, removed or changed"],
        "previous": ra.previous_of(tree_meta()),
        "server": server,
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

    def test_unreadable_linux_package_reports_the_tool_error(self):
        if shutil.which("rpm2cpio") is None or shutil.which("cpio") is None:
            self.skipTest("rpm2cpio and cpio are required")
        write(self.root / "package", b"not an rpm")
        with self.assertRaisesRegex(ValueError, "not found inside the Linux desktop package"):
            ra.unpack_linux_asar(self.root / "package", self.root / "unpack")


@contextlib.contextmanager
def serve(handler):
    """Serve handler on an ephemeral loopback port."""
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()
    try:
        yield "http://127.0.0.1:%d/file" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


class DownloadTests(unittest.TestCase):
    """The CDN may drop a connection; a short body must never pass as a complete file."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-download.")
        self.addCleanup(self.temp.cleanup)
        self.target = Path(self.temp.name) / "file"

    def serving(self, short_requests):
        calls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(1)
                self.send_response(200)
                self.send_header("Content-Length", "1000")
                self.end_headers()
                self.wfile.write(b"x" * (100 if len(calls) in short_requests else 1000))
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *args):
                pass
        return Handler, calls

    def test_short_body_is_retried(self):
        handler, calls = self.serving({1})
        with serve(handler) as url, mock.patch("time.sleep"):
            ra.download(url, self.target)
        self.assertEqual((len(calls), self.target.stat().st_size), (2, 1000))

    def test_short_body_is_refused_after_retries(self):
        handler, calls = self.serving({1, 2, 3})
        with serve(handler) as url, mock.patch("time.sleep"):
            with self.assertRaisesRegex(OSError, "100 of 1000 bytes"):
                ra.download(url, self.target)
        self.assertEqual(len(calls), 3)

    def test_published_size_is_still_checked(self):
        handler, _ = self.serving(set())
        with serve(handler) as url:
            with self.assertRaisesRegex(ValueError, "published size"):
                ra.download(url, self.target, size=500)


class TrackTests(unittest.TestCase):
    """Track ZCode lists the versions that are released and not supported, oldest first."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-track.")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        write(self.root / "compatibility.json", json.dumps({"tool_version": "4.2.1"}))

    @staticmethod
    def page(*versions):
        """The changelog markup that pairs a version with its release date."""
        return "".join('<span class="font-mono text-sm">%s</span><span class="text-base">Released Dec 8, 2026</span>'
                       % version for version in versions).encode()

    @contextlib.contextmanager
    def serving(self, manifest, changelog, status=200):
        """Serve an update manifest and a changelog on an ephemeral loopback port."""
        pages = {"/manifest": (manifest, 200), "/changelog": (changelog, status)}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body, code = pages[self.path]
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        with serve(Handler) as url:
            yield url[:-len("/file")] + "/manifest", url[:-len("/file")] + "/changelog"

    def track(self, manifest, changelog, handled=(), status=200):
        with self.serving(manifest, changelog, status) as (manifest_url, changelog_url):
            with contextlib.redirect_stderr(io.StringIO()):
                return ra.unreleased_versions(self.root, list(handled), manifest_url, changelog_url)

    def test_official_sources_are_what_the_desktop_reads(self):
        self.assertEqual(ra.MANIFEST,
                         "https://zcode.z.ai/api/v1/releases/electron/manifest?platform=windows-x86_64&channel=1")
        self.assertEqual(ra.CHANGELOG, "https://zcode.z.ai/en/changelog")

    def test_released_versions_are_listed_oldest_first(self):
        # The manifest serves the newest release; the changelog adds the one it superseded.
        self.assertEqual(self.track(b"version: 4.2.3\n", self.page("4.2.1", "4.2.2", "4.2.3")),
                         (["4.2.2", "4.2.3"], True))

    def test_handled_and_pinned_versions_are_left_out(self):
        self.assertEqual(self.track(b"version: 4.2.3\n", self.page("4.2.2", "4.2.3"), handled=["4.2.2"]),
                         (["4.2.3"], True))
        self.assertEqual(self.track(b"version: 4.2.1\n", self.page("4.2.1")), ([], True))

    def test_a_release_listed_before_the_manifest_serves_it_is_tracked(self):
        self.assertEqual(self.track(b"version: 4.2.3\n", self.page("4.2.3", "4.3.0")), (["4.2.3", "4.3.0"], True))

    def test_without_the_changelog_only_the_manifest_is_tracked(self):
        for changelog, status in ((self.page("4.2.2", "4.2.3"), 500), (b"<html>Rendered in the browser.</html>", 200)):
            with self.subTest(status):
                self.assertEqual(self.track(b"version: 4.2.3\n", changelog, status=status), (["4.2.3"], False))

    def test_the_manifest_must_name_a_version(self):
        self.assertEqual(self.track(b"version: '4.2.3'\r\nfiles: []\r\n", b""), (["4.2.3"], False))
        for manifest in (b"files: []\n", b"version: 4.3.0-beta.1\n"):
            with self.subTest(manifest), self.assertRaisesRegex(ValueError, "names no version"):
                self.track(manifest, b"")

    def test_command_prints_the_versions_and_exits_4_without_the_changelog(self):
        with self.serving(b"version: 4.2.3\n", self.page("4.2.2", "4.2.3")) as sources:
            args = argparse.Namespace(handled=["4.2.2"], manifest_url=sources[0], changelog_url=sources[1])
            with mock.patch.object(ra, "ROOT", self.root), contextlib.redirect_stdout(io.StringIO()) as out:
                code = ra.command_track(args)
            self.assertEqual((code, out.getvalue().split()), (0, ["4.2.3"]))
        with self.serving(b"version: 4.2.3\n", self.page("4.2.2", "4.2.3"), status=500) as sources:
            args = argparse.Namespace(handled=[], manifest_url=sources[0], changelog_url=sources[1])
            with mock.patch.object(ra, "ROOT", self.root), contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ra.command_track(args), 4)
            self.assertEqual(out.getvalue(), "4.2.3\n")


class TargetTests(unittest.TestCase):
    """A release is identified by the ZCode version it supports, and is published once."""

    def test_release_identity(self):
        self.assertEqual(ra.release_identity("4.2.1"), {
            "tag": "v4.2.1", "zcode": "4.2.1", "bundle": "zcode-server-centos7-4.2.1-x86_64.tar.gz",
            "directory": "zcode-server-centos7-4.2.1"})

    def test_classify_target(self):
        self.assertEqual(ra.classify_target("4.2.2", "4.2.1", True, False), "release")
        self.assertEqual(ra.classify_target("4.3.0", "4.2.1", True, False), "release")
        self.assertEqual(ra.classify_target("4.2.1", "4.2.1", False, True), "revalidation")
        # The first publication of an already pinned version: the tag does not exist yet.
        self.assertEqual(ra.classify_target("4.2.1", "4.2.1", True, False), "revalidation")
        with self.assertRaisesRegex(ValueError, "already published"):
            ra.classify_target("4.2.1", "4.2.1", True, True)
        with self.assertRaisesRegex(ValueError, "older than the pinned release"):
            ra.classify_target("4.2.0", "4.2.1", False, False)


class StaticDocsTests(unittest.TestCase):
    """README and the upgrade policy carry no version; a release never edits them."""

    def test_static_documents_name_no_version(self):
        for relative in ("README.md", "docs/UPGRADE_POLICY.md"):
            text = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIsNone(VERSION_TOKEN.search(text), relative + ": " + str(VERSION_TOKEN.search(text)))

    def test_generated_documents_name_no_deleted_release(self):
        for relative in ("docs/RELEASE_NOTES.md", ra.RECORD):
            text = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIsNone(DELETED_RELEASE.search(text), relative + ": " + str(DELETED_RELEASE.search(text)))

    def test_release_script_names_the_release_like_the_automation(self):
        script = (ROOT / "scripts/build-release.sh").read_text(encoding="utf-8")
        for template in (ra.BUNDLE, "zcode-server-centos7-%s-compatibility.json", ra.DIRECTORY):
            self.assertIn(template.replace("%s", "${VERSION}"), script, template)
        self.assertIn("/%s" % ra.RECORD, script)
        self.assertNotIn("LEGACY.md", script)
        self.assertNotIn("docs/archive", script)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="zcode-automation.")
        self.root = Path(self.temp.name)
        for relative in TREE_FILES:
            write(self.root / relative, (ROOT / relative).read_bytes())
        os.chmod(str(self.root / "bin/zcode-centos7"), 0o755)
        meta = tree_meta()
        # The release version is the supported ZCode version.
        self.zcode = meta["source_server"]["version"]
        self.assertEqual(meta["tool_version"], self.zcode)
        self.previous = meta["previous_release"]
        self.new_zcode = next_version(self.zcode)
        self.record = ra.RECORD

    def tearDown(self):
        self.temp.cleanup()

    def text(self, relative):
        return (self.root / relative).read_text(encoding="utf-8")

    def assert_static_docs_unchanged(self):
        for relative in ("README.md", "docs/UPGRADE_POLICY.md", "bin/zcode-centos7"):
            self.assertEqual((self.root / relative).read_bytes(), (ROOT / relative).read_bytes(), relative)

    def assert_helper_contract(self):
        # The same rules tests/test_source_server.py applies to the tree: the pipeline runs make test on
        # the prepared branch, before and after finalize.
        meta = ra.load_json(self.root / "compatibility.json")
        version = meta["source_server"]["version"]
        self.assertEqual((meta["candidate_zcode_versions"], meta["client"]["version"]), ([version], version))
        entries = [entry for entry in meta["validation"].values() if isinstance(entry, dict)]
        if meta["status"] == "stable":
            self.assertIn(version, meta["verified_zcode_versions"])
            self.assertEqual(meta["validation"]["pending"], [])
            self.assertTrue(all(entry["status"] != "pending" for entry in entries))
        else:
            self.assertNotIn(version, meta["verified_zcode_versions"])
        # Desktop operation is not verified: the pipeline records automated checks only.
        self.assertNotIn("desktop_acceptance", meta["validation"])
        self.assertEqual(meta["validation"]["host_reboot"]["status"], "excluded-by-user")
        self.assertEqual(ra.digest_file(self.root / "src/ssh_probe.sh"), meta["probe_sha256"])
        reported = subprocess.check_output([str(self.root / "bin/zcode-centos7"), "--version"]).decode().split()
        self.assertEqual(reported, ["zcode-centos7", meta["tool_version"]])

    def test_a_new_release_drops_the_desktop_acceptance_of_an_older_tree(self):
        meta = tree_meta()
        meta["validation"]["desktop_acceptance"] = {"status": "user-confirmed", "date": "2026-12-22",
                                                    "note": "Confirmed for the released tool version."}
        write(self.root / "compatibility.json", json.dumps(meta, indent=2).encode())
        report = synthetic_report("revalidation", self.zcode)
        ra.prepare_release(self.root, report, "2026-12-23")
        self.assertNotIn("desktop_acceptance", ra.load_json(self.root / "compatibility.json")["validation"])
        ra.finalize_release(self.root, report, results("repair"), "2026-12-23")
        self.assertNotIn("desktop_acceptance", ra.load_json(self.root / "compatibility.json")["validation"])

    def test_revalidation_keeps_the_release_and_the_server(self):
        report = synthetic_report("revalidation", self.zcode)
        summary = ra.prepare_release(self.root, report, "2026-12-19")
        self.assert_helper_contract()
        self.assert_static_docs_unchanged()
        self.assertEqual(summary["tool_version"], self.zcode)
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual((meta["status"], meta["tool_version"], meta["source_server"]["version"]),
                         ("candidate", self.zcode, self.zcode))
        self.assertEqual(meta["previous_release"], self.previous)
        # Nothing is verified again until the pipeline has passed.
        self.assertEqual(meta["verified_zcode_versions"], [])
        self.assertEqual(meta["validation"]["pending"], ["client_probe_static_verification",
                                                         "isolated_source_server_integration",
                                                         "isolated_version_upgrade"])
        # The notes name the ZCode version of the release, never an earlier release.
        notes = self.text("docs/RELEASE_NOTES.md")
        self.assertIn("ZCode %s over SSH" % self.zcode, notes)
        self.assertNotIn("Upgrading from", notes)
        self.assertIn(ra.VERIFICATION_PENDING, notes)
        ra.finalize_release(self.root, report, results("repair"), "2026-12-19")
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual((meta["status"], meta["verified_zcode_versions"]), ("stable", [self.zcode]))
        # A published release is what the next run starts from.
        self.assertEqual(meta["previous_release"], ra.release_identity(self.zcode))
        self.assertEqual(meta["validation"]["pending"], [])
        self.assertEqual(meta["validation"]["isolated_version_upgrade"]["status"], "passed")
        record = self.text(self.record)
        self.assertIn("## Revalidation (2026-12-19)", record)
        self.assertIn("same-version repair from release %s" % self.previous["tag"], record)
        # A revalidation may be the first publication of the pinned version, so the bundle may well be new.
        self.assertIn("no new ZCode version is supported", record)
        self.assertNotIn("bundle is unchanged", record)
        self.assertIn("Automated verification passed on 2026-12-19", self.text("docs/RELEASE_NOTES.md"))
        self.assert_helper_contract()
        self.assert_static_docs_unchanged()

    def test_release_pins_the_new_version_and_regenerates_the_probe(self):
        report = synthetic_report("release", self.new_zcode, probe_changed=True)
        summary = ra.prepare_release(self.root, report, "2026-12-19")
        self.assertEqual((summary["tool_version"], summary["zcode_version"]), (self.new_zcode, self.new_zcode))
        self.assert_helper_contract()
        self.assert_static_docs_unchanged()
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual((meta["candidate_zcode_versions"], meta["client"]["version"],
                          meta["source_server"]["version"]), ([self.new_zcode], self.new_zcode, self.new_zcode))
        self.assertEqual(meta["verified_zcode_versions"], [])
        self.assertEqual((meta["client"]["host_bundle_sha256"], meta["client"]["desktop_package"]["sha256"]),
                         ("c" * 64, "b" * 64))
        self.assertEqual((self.root / "src/ssh_probe.sh").read_text(encoding="utf-8"), report["probe"]["text"] + "\n")
        self.assertEqual(meta["probe_sha256"], ra.digest_file(self.root / "src/ssh_probe.sh"))
        # The release being replaced is the upgrade source of the next one.
        self.assertEqual(meta["previous_release"], ra.release_identity(self.zcode))
        notes = self.text("docs/RELEASE_NOTES.md")
        self.assertIn("ZCode %s over SSH" % self.new_zcode, notes)
        self.assertIn(ra.BUNDLE % self.new_zcode, notes)
        self.assertIn(ra.VERIFICATION_PENDING, notes)
        self.assertNotIn("Upgrading from", notes)
        record = self.text(self.record)
        self.assertIn("# ZCode %s validation record" % self.new_zcode, record)
        self.assertIn("- All 13 ELF files are byte-identical", record)
        self.assertIn("6 added, 0 removed, 56 changed in place", record)
        ra.finalize_release(self.root, report, results(), "2026-12-19")
        record = self.text(self.record)
        self.assertNotIn("Pending:", record)
        self.assertIn("real upgrade from release %s with ZCode %s" % (self.previous["tag"], self.previous["zcode"]),
                      record)
        self.assert_helper_contract()
        self.assert_static_docs_unchanged()
        self.assertEqual(ra.load_json(self.root / "compatibility.json")["verified_zcode_versions"], [self.new_zcode])

    def test_next_release_upgrades_from_the_release_just_published(self):
        first = synthetic_report("release", self.new_zcode)
        ra.prepare_release(self.root, first, "2026-12-19")
        ra.finalize_release(self.root, first, results(), "2026-12-19")
        later = next_version(self.new_zcode)
        second = synthetic_report("release", later)
        # Classified against the tree the first release left behind.
        second["previous"] = ra.previous_of(ra.load_json(self.root / "compatibility.json"))
        summary = ra.prepare_release(self.root, second, "2026-12-20")
        self.assertEqual(summary["tool_version"], later)
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertEqual(meta["previous_release"], ra.release_identity(self.new_zcode))
        # The record names the release the new one was compared with.
        self.assertIn("routine adaptation of the ZCode %s release" % self.new_zcode, self.text(self.record))

    def test_linux_only_release_records_the_missing_windows_check(self):
        report = synthetic_report("release", self.new_zcode, windows=False)
        ra.prepare_release(self.root, report, "2026-12-19")
        meta = ra.load_json(self.root / "compatibility.json")
        self.assertIsNone(meta["client"]["host_bundle_sha256"])
        self.assertIsNone(meta["client"]["desktop_package"])
        self.assertIn("the Windows installer was not inspected in this run", meta["limitations"][2])

    def test_unroutine_or_stale_reports_are_refused(self):
        with self.assertRaisesRegex(ValueError, "manual adaptation"):
            ra.prepare_release(self.root, synthetic_report("release", self.new_zcode, routine=False), "2026-12-19")
        stale = synthetic_report("revalidation", self.zcode)
        stale["previous"]["tag"] = "v0.0.1"
        with self.assertRaisesRegex(ValueError, "different tree state"):
            ra.prepare_release(self.root, stale, "2026-12-19")
        report = synthetic_report("revalidation", self.zcode)
        ra.prepare_release(self.root, report, "2026-12-19")
        foreign = synthetic_report("revalidation", self.zcode)
        foreign["server"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "does not pin the official archive"):
            ra.finalize_release(self.root, foreign, results("repair"), "2026-12-19")
        ra.finalize_release(self.root, report, results("repair"), "2026-12-19")
        # A stable tree is no longer the candidate.
        with self.assertRaisesRegex(ValueError, "not the candidate"):
            ra.finalize_release(self.root, report, results("repair"), "2026-12-19")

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


class GhOutputTests(unittest.TestCase):
    """The Track ZCode and Support ZCode workflows parse gh output with these scripts, never with jq filters."""

    def helper(self, script, *args, **kwargs):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / script)] + list(args),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)

    def test_first_element_or_nothing(self):
        first = lambda data, field: self.helper("json_first.py", field, input=data)
        self.assertEqual(first(b'[{"number": 7}, {"number": 8}]', "number").stdout, b"7\n")
        self.assertEqual(first(b'[{"databaseId": 12345}]', "databaseId").stdout, b"12345\n")
        # An empty list means "not found"; a renamed field is an error and not an empty list.
        self.assertEqual((first(b"[]", "number").returncode, first(b"[]", "number").stdout), (0, b""))
        self.assertNotEqual(first(b'[{"id": 7}]', "number").returncode, 0)

    def test_every_element_or_nothing(self):
        listing = lambda data, field: self.helper("json_list.py", field, input=data)
        self.assertEqual(listing(b'[{"title": "a"}, {"title": "b"}]', "title").stdout, b"a\nb\n")
        self.assertEqual((listing(b"[]", "title").returncode, listing(b"[]", "title").stdout), (0, b""))
        self.assertNotEqual(listing(b'[{"name": "a"}]', "title").returncode, 0)

    def test_field_of_standard_input(self):
        body = self.helper("json_field.py", "/dev/stdin", "body", input=b'{"body": "first\\nsecond"}')
        self.assertEqual((body.returncode, body.stdout), (0, b"first\nsecond\n"))

    @staticmethod
    def workflows():
        return [(name, (ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))
                for name in ("track.yml", "support.yml")]

    def test_workflow_uses_no_jq_filters(self):
        # gh prints null for the first element of an empty array, which looks like a found item.
        for name, workflow in self.workflows():
            self.assertNotIn("--jq", workflow, name)
        self.assertEqual(dict(self.workflows())["support.yml"].count("| python3 scripts/json_first.py"), 6)

    def test_jobs_that_run_scripts_check_out_first(self):
        # Each job starts on a fresh runner: without actions/checkout there is no scripts/ directory.
        for name, workflow in self.workflows():
            jobs, current = {}, None
            for line in workflow.splitlines():
                if re.match(r"^  [A-Za-z]+:\s*$", line):
                    current = line.strip().rstrip(":")
                    jobs[current] = [False, False]
                if current is None:
                    continue
                jobs[current][0] |= "uses: actions/checkout" in line
                jobs[current][1] |= "scripts/" in line
            self.assertEqual([job for job, (checkout, scripts) in jobs.items() if scripts and not checkout], [], name)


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
