# ZCode Upgrade and Compatibility Policy

This guide covers how a new ZCode version becomes a supported release and how
users deploy verified releases. The main development line follows new ZCode
versions: each release pins one verified client/server/runtime combination and
is identified by the ZCode version it supports (Section 6). Releases are
produced by the manually triggered **Support ZCode** workflow. A version that
is not a routine adaptation stops the workflow before anything changes and
needs the manual work described in Section 4.

## 1. Current Baseline and Boundaries

The current release is the one this tree is. It supports Windows x64 ZCode, the
version named by its tag, connecting to CentOS 7 x86-64 / kernel 3.10 / Bash
SSH. Supported identities and evidence are recorded in
[compatibility.json](../compatibility.json) and the
[validation record](VALIDATION.md). Do not claim support for an arbitrary
version range.

Keep installation under an ordinary user account, with a private runtime and a
managed `.bashrc` SSH hook. Do not replace system libraries, globally set
`LD_LIBRARY_PATH` / `LD_PRELOAD`, or modify the Windows client. Host reboot
remains outside the acceptance scope; reboot recovery is not guaranteed.

Review these assumptions in the current implementation:

- Node version validation in `src/source_server.py` is fixed at `v22.16.0`,
  and native module paths also follow specific assumptions.
- The exact patch targets are Node, bfs, and ugrep. Inspect all ELF files and
  actual startup dependencies in a new release; do not recursively patch the
  entire directory.
- `src/ssh_probe.sh` and its `/bin/sh -c` wrapper require exact matching of the
  complete command. The fixture is the command built by the desktop's
  `buildSourceServerProbeCommand`. It is regenerated from the official desktop
  package for every run: the probe template is not part of the server
  archive, so a client update can change the command while the server archive
  stays usable. Never use probe substring matching.
- Windows desktop acceptance is not performed. A release is gated by automated
  evidence only: static probe extraction, the CentOS 7 container integration
  suite, and a real upgrade from the previous release (Section 5).

## 2. Trigger the Workflow

When the desktop announces a version, open **Actions → Support ZCode → Run
workflow**, enter the ZCode version, and optionally enable **dry run**. The
desktop packages of that version must still be published on the official CDN.

| Input | Result |
|---|---|
| A version newer than the pinned one that is a routine adaptation | Pull request, validation, merge, release |
| The pinned version, once its tag exists | Dry run only: the run revalidates the release and stops before the merge |
| The pinned version, while its tag does not exist yet | Pull request, validation, merge, release |
| A version older than the pinned one | Refused before anything is downloaded |
| A version that is not routine | An issue with the comparison report; nothing changes |
| Dry run | Stops after validation; the pull request stays open and nothing is published |

The workflow uses only the built-in `GITHUB_TOKEN` and needs no secrets. It
pushes to `main`, so the branch protection rules must allow it. A failure after
the pull request exists keeps the `bot` branch and the pull request for
inspection and opens an issue with the run link.

## 3. What the Workflow Checks

`scripts/release_automation.py classify` reads only official, published data
and treats every download as untrusted input:

| Input | Checks |
|---|---|
| Release descriptor | `schemaVersion`, the linux-x64 archive entry, its version, size, and SHA256 |
| Server archive | Downloaded and verified against the descriptor |
| Desktop packages | The Windows installer and the Linux rpm must build the same SSH probe; it is compared with the fixture and with the command wrapper the helper expects |
| Previous server archive | ELF files, `bin/zcode`, the `manifest.json` shape and Node version, `ZCODE_MIN_COMPATIBLE_VERSION`, the option markers used by the helper, the node-pty package shape, and every patched or loaded file |

If the Windows installer cannot be unpacked on the runner, the Linux package
alone is used, and the report and the metadata state that the Windows installer
was not inspected.

A release is **routine** when no ELF file was added, removed, or changed, the
bootstrap and the manifest shape are unchanged, the Node version still matches
the helper, the option markers keep their counts, and every patched or loaded
file still exists. A routine release keeps the runtime and the adaptation logic,
pins the new identities, regenerates the probe fixture when the command changed,
and regenerates the release notes and the validation record. The README and
this guide carry no version; the workflow refuses a release that changes them.
Anything else opens an issue instead (Section 4).

Do not relax these checks to pass a release that fails them, and do not enter
false versions. The workflow downloads the proprietary ZCode archives, reads
them as data, and discards them; do not redistribute them.

## 4. Manual Adaptation

When the workflow reports that a version needs adaptation, work by hand in a
separate working directory with a temporary HOME. Keep the issue report: it
holds the comparison with the previous archive. Record sources, dates, sizes,
and SHA256 hashes, and mark missing evidence as "not obtained", never as
passed. A client version alone does not prove that a server with the same
version is required or compatible.

| Change | Required action |
|---|---|
| Node, native modules, or search tools changed | Inspect the ABI and dependencies; adjust the version checks, exact patch targets, and tests; reuse the runtime only after validation |
| Probe or command wrapper changed | Keep exact matching; the probe in the workflow report is the new fixture. Re-check ordinary SSH, PTY, and child-process isolation |
| Installation protocol, state format, data migration, or kernel requirements changed | Review feasibility, migration, and recovery first; keep the version unsupported until that review passes |
| Client and server versions diverge | Review the version relationship assumed by the metadata, packaging checks, and tests |

1. Make the minimum necessary adaptation. Continue rejecting unknown archives,
   preserve the original RPATH/RUNPATH, and keep the existing `source-server`
   commands.
2. Update `compatibility.json`: candidate identities, official archive size and
   hash, exact executable hashes, and applicable limitations. Start with the
   validation entries `pending`; never copy previous dates or passing results.
3. Validate as in Section 5, on a real CentOS 7 host as well as in the
   container. Record the evidence in `compatibility.json` and
   `docs/VALIDATION.md`, and set the status to `stable` only when every entry
   passed.
4. Publish by pushing the tag `v<ZCode version>`, which runs the release
   workflow. The packaging script refuses a stable bundle whose ZCode version is
   missing from `verified_zcode_versions`.

## 5. Validation Evidence

The workflow validates the prepared `bot` branch twice: lint, the unit tests,
and ShellCheck on the runner, then `scripts/ci_centos7.sh` in a `centos:7`
container. The script runs the same checks as an ordinary user and then the
integration suite with a temporary HOME and loopback SSH:

- Fresh installation, repeated installation, preparation without activation,
  repair, `status --json`, verify, daemon handshake, and uninstall.
- Node, child processes, native modules, PTY creation, search tools, and
  immutable release content integrity.
- The exact SSH probe and its official wrapper. Altered probes, ordinary SSH,
  PTY sessions, and different arguments must not trigger the compatibility
  override. Damaged state or files must fall back to system behavior.
- A real upgrade from the previous published release, including rollback after
  an injected post-activation failure, or a same-version repair when the
  pinned version is revalidated.
- Crash and stale-state recovery, and daemon survival after a short-lived
  connection closes.
- Isolation of unrelated `.bashrc` content, existing user tasks, and system
  command environments.

The container has the CentOS 7 userland but the kernel of the runner. The
recorded evidence names that kernel. Results from a real CentOS 7 kernel come
from running the suite with Docker on such a host; this is the only way to
validate a kernel-specific change. From the source root of the proposed
release:

```bash
make lint
make test
shellcheck bin/zcode-centos7 src/ssh_probe_hook.bash scripts/*.sh tests/*.sh

# Fresh installation; the runtime must be an unpacked release runtime.
make test-source-server \
  RUNTIME_DIR=/absolute/path/to/runtime \
  SOURCE_SERVER_ARCHIVE=/absolute/path/to/new-official-server.tar.gz

# A real upgrade from the previous published release.
python3 tests/integration_source_server.py \
  --runtime-dir /absolute/path/to/runtime \
  --archive /absolute/path/to/new-official-server.tar.gz \
  --previous-cli /absolute/path/to/previous-release/bin/zcode-centos7 \
  --previous-archive /absolute/path/to/previous-official-server.tar.gz
```

For a same-version repair, replace `--previous-cli` and `--previous-archive`
with `--repair-cli /absolute/path/to/published-release/bin/zcode-centos7`. The
previous release must be an original release bundle with all support files,
not a copied CLI alone. The integration script creates a temporary HOME and a
separate `.zcode`, and cleans up its own test processes. Restrict fault
injection to these temporary objects; never substitute a production directory.
If the runtime identity changes, add upgrade and recovery validation with the
old and new runtimes separately; do not weaken the previous release's checks.

The default upgrade source is the previous published release. Upgrades that
skip versions or cross installation models require separate validation and
documented paths. Existing scripts do not cover newly introduced changes: if
the probe, runtime, or state format changes, additionally verify its failure
recovery paths.

These checks do not cover Windows desktop operation or host reboot recovery,
and automated evidence establishes neither. `compatibility.json` records the
scope: `validation` holds one entry per check with its status and date,
`verified_zcode_versions` lists the versions with passed evidence, and
`desktop_acceptance` is `not-performed`, because the workflow never performs
it. When the user confirms desktop acceptance after a release, change that
entry to `user-confirmed` with the date and record the result in
`docs/VALIDATION.md`; the next release starts from `not-performed` again.
Distinguish automated output from manual confirmation. An exclusion does not
establish verification of the corresponding feature.

## 6. Versioning and Release

- A release is identified by the ZCode version it supports: the tag is
  `v<X.Y.Z>`, the bundle is `zcode-server-centos7-<X.Y.Z>-x86_64.tar.gz`, its
  top-level directory is `zcode-server-centos7-<X.Y.Z>`, and `tool_version`
  in `compatibility.json` is `<X.Y.Z>`. The CLI reports `tool_version` from
  the bundled metadata. There is no separate tool version.
- The workflow publishes only a tag that does not exist yet. A version newer
  than the pinned one is a release. The pinned version is revalidated, and once
  its tag exists this is only possible as a dry run. An older version is
  refused.
- Re-releasing the same ZCode version is a manual decision, for example after
  a fix in the helper or the probe fixture. Validate it with a dry run first,
  then merge and push a tag that differs from the published one. Never move a
  published tag or overwrite its assets. `previous_release` in
  `compatibility.json` and the validation record name the release an
  installation is repaired from.
- The workflow publishes no release candidate. A candidate is merged and tagged
  only after its validation passed; a failed run leaves the pull request open.
- A changed archive hash under the same official version also requires
  reassessment. Retain the old identity and source, and publish a new release
  and validation record. Do not silently relax hash checks or overwrite
  published artifacts.
- Keep the metadata, the release notes and the validation record synchronized.
  The README and this guide are version-free: version-specific facts belong to
  `compatibility.json`, `docs/RELEASE_NOTES.md` and `docs/VALIDATION.md`, and
  the unit tests reject a version in the static documents. Each git tag keeps
  the documents of its release; the README resolves the latest release from
  its tag.
- Record the supported combination, previous release, recovery conditions,
  missing evidence, and unverified items. Follow the script checks for
  artifact names, Git tags, and the release version. This guide and the
  validation record are part of the bundle.
- For a manual release, build with an explicit runtime archive and verify the
  artifacts: bundled documents, runtime and compatibility metadata, archive
  SHA256, and the standalone compatibility metadata SHA256. For example:

  ```bash
  RUNTIME_ARCHIVE=/absolute/path/to/verified-runtime.tar.gz make release
  ```

  A derived archive's hash belongs to local installation state, not to the
  official archive identity. Do not redistribute proprietary ZCode archives.
- Each release is tagged with the ZCode version it supports, so users of a
  version find their release by tag; the README quick start installs the
  latest release. Pushing a `v*` tag triggers the release workflow; document
  checks do not require pushing tags. The Support ZCode workflow pushes its
  tag with `GITHUB_TOKEN`, which triggers no workflow, so it starts the
  release workflow itself.

## 7. User Deployment and Recovery

The verified stable upgrade source of a release is the previous release named
by `previous_release` in [compatibility.json](../compatibility.json); the
results are in the [validation record](VALIDATION.md). A repair of an
installation that already runs the pinned server version keeps that server and
is not a server downgrade.

Deploy only a release that explicitly supports the current client. Before
upgrading, finish remote tasks, disconnect the desktop, and retain the complete
previous tool directory, old official archive, compatibility metadata, installed
state, and local derived archives/runtime/backups. Do not clean up this recovery
material during an upgrade. Derived archives embed their original absolute paths
and cannot be moved to another home directory or installation root.

Verify and unpack the new tool and obtain its explicitly supported official
archive. Then run the following from the new tool directory as the same SSH user.
This is a procedure template: replace
`/absolute/path/to/supported-official-server.tar.gz` with the verified actual path.

```bash
bin/zcode-centos7 source-server repair \
  --archive /absolute/path/to/supported-official-server.tar.gz
bin/zcode-centos7 source-server verify
bin/zcode-centos7 source-server status --json
```

Check each exit status and stop subsequent steps if any command fails. Connect
the matching new client only after verify succeeds and status reports `ready`
as `true`. To explicitly check daemon readiness, run
`bin/zcode-centos7 source-server verify --handshake`; it starts or reuses a daemon
and leaves it running. The updater does not use `--force`. Replacing tool files
alone does not migrate the server or its state.

After failure, retain redacted logs and check the active server version, running
state, and recovery outcome using a tool that matches the restored state. If
recovery is incomplete, follow that release's verified recovery procedure. Do not
repeat desktop installation or manually edit pointers or state. Automatic rollback
of failed activation does not guarantee downgrade at any time. Publish manual
downgrade commands only after verifying server downgrade and data compatibility;
repair with an older tool is not a general downgrade guarantee.

If the client has already been upgraded while the server has reverted, use the
previous matching client or wait for adaptation. Do not let the new client force
another unsupported installation. `uninstall` only removes the compatibility hook;
it is not a version rollback command.

## 8. Release Checklist

The workflow performs these steps for a routine release. For a manual release,
complete them by hand and copy this checklist into the validation record,
filling in each result and evidence location. Distinguish passed, failed,
pending, and excluded items; an exclusion does not establish verification of the
corresponding feature.

- [ ] Record the client identity, official server requirements, upgrade source, and official archive size/SHA256.
- [ ] Compare the desktop packages, the probe and its wrapper, the manifest, ELF files, ABI, the installation protocol, and migration requirements; identify missing evidence.
- [ ] Classify the changes, and justify runtime reuse or replacement.
- [ ] Update the necessary identities, the exact adaptation, and related tests; do not inherit previous passing results into candidate status.
- [ ] Pass syntax checks, unit tests, and ShellCheck.
- [ ] Pass the CentOS 7 fresh-install, idempotency, runtime functionality, and SSH/child-process isolation checks.
- [ ] Pass a real upgrade from the previous published release, post-activation failure recovery, damaged recovery material checks, and explicit repair.
- [ ] State which upgrades that skip versions are unverified.
- [ ] Record `desktop_acceptance` as `not-performed`, and disclose the unverified areas: desktop operation and host reboot.
- [ ] Synchronize the compatibility metadata, release notes, validation record and bundle contents; verify the hashes. The README and this guide need no change.
- [ ] Retain previous releases and local recovery material, and check state and connectivity after deployment.
