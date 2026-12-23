# ZCode Upgrade and Compatibility Policy

This guide covers how a new ZCode version becomes a supported release and how
users deploy verified releases. The main line follows new ZCode versions: each
release pins one verified client/server/runtime combination and is identified
by the ZCode version it supports (Section 6). The **Track ZCode** workflow
checks for released versions that are not supported and starts the **Support
ZCode** workflow for each of them; a version that is not a routine adaptation
stops it before anything changes and needs the manual work of Section 4.

## 1. Current Baseline and Boundaries

The current release is the one this tree is: Windows x64 ZCode, the version
named by its tag, connecting to CentOS 7 x86-64 / kernel 3.10 / Bash SSH. Its
identities and evidence are in [compatibility.json](../compatibility.json)
and the [validation record](VALIDATION.md); do not claim support for an
arbitrary version range. Keep installation under an ordinary user account,
with a private runtime and a managed `.bashrc` SSH hook. Do not replace
system libraries, globally set `LD_LIBRARY_PATH` / `LD_PRELOAD`, or modify
the Windows client. Host reboot is outside the acceptance scope; reboot
recovery is not guaranteed.

Assumptions of the current implementation to review in a new release:

- Node version validation in `src/source_server.py` is fixed at `v22.16.0`,
  and native module paths follow specific assumptions. The exact patch
  targets are Node, bfs, and ugrep: inspect all ELF files and the actual
  startup dependencies, and do not recursively patch the directory.
- `src/ssh_probe.sh` and its `/bin/sh -c` wrapper require exact matching of
  the complete command. The fixture is the command built by the desktop's
  `buildSourceServerProbeCommand` and is regenerated from the official
  desktop package for every run, because a client update can change the
  command while the server archive stays usable. Never use substring matching.
- Windows desktop acceptance is not performed; a release is gated by the
  automated evidence of Section 5 only.

## 2. Track and Trigger the Workflows

**Track ZCode** runs twice a day and on demand. It reads the version that the
official update manifest serves to the Windows x64 desktop on the stable
channel and adds the versions the changelog lists between the current release
and that one, so a version superseded between two checks is still supported.
It starts **Support ZCode** for every version that has neither a tag nor an
open adaptation issue, oldest first and one run at a time; a failed run is
tried again by the next check. Versions that were never announced are not
tracked.

The first automatic release is a dry run: `DRY_RUN` in
`.github/workflows/track.yml` is `"true"`, and every check repeats the dry run
of a released version. Set it to `"false"` once a dry run has passed; the next
check then releases that version and the ones after it.

To support a version by hand, open **Actions → Support ZCode → Run workflow**,
enter the ZCode version, and optionally enable **dry run**. The desktop
packages of that version must be published on the official CDN.

| Input | Result |
|---|---|
| A version newer than the pinned one that is a routine adaptation | Pull request, validation, merge, release |
| The pinned version, once its tag exists | Dry run only: the run revalidates the release and stops before the merge |
| The pinned version, while its tag does not exist yet | Pull request, validation, merge, release |
| A version older than the pinned one | Refused before anything is downloaded |
| A version that is not routine | An issue with the comparison report; nothing changes |
| Dry run | Stops after validation; the pull request stays open and nothing is published |

Both workflows need only the built-in `GITHUB_TOKEN`, and Support ZCode pushes
to `main`, so the branch protection rules must allow it. A failed run opens
an issue, which the next successful run closes. A failure after the pull
request exists keeps the `bot` branch and the pull request for inspection.
Pushing a `v*` tag triggers the release workflow; a tag pushed with
`GITHUB_TOKEN` triggers nothing, so the workflow starts the release workflow
itself.

## 3. What the Workflow Checks

`scripts/release_automation.py classify` reads only official, published data
and treats every download as untrusted input:

| Input | Checks |
|---|---|
| Release descriptor | `schemaVersion`, the linux-x64 archive entry, its version, size, and SHA256 |
| Server archive | Downloaded and verified against the descriptor |
| Desktop packages | The Windows installer and the Linux rpm must build the same SSH probe; it is compared with the fixture and the command wrapper the helper expects. If the installer cannot be unpacked, the Linux rpm alone is used, and the report and the metadata state that the Windows installer was not inspected |
| Previous server archive | ELF files, `bin/zcode`, the `manifest.json` shape and Node version, `ZCODE_MIN_COMPATIBLE_VERSION`, the option markers used by the helper, the node-pty package shape, and every patched or loaded file |

A release is **routine** when that comparison found none of the changes it
checks for. A routine release keeps the runtime and the adaptation logic,
pins the new identities, regenerates the probe fixture when the command
changed, and regenerates the release notes and the validation record; the
README and this guide carry no version, and the workflow refuses a release
that changes them. Anything else opens an issue instead (Section 4).

Do not relax these checks to pass a release that fails them, and do not enter
false versions. The workflow downloads the proprietary ZCode archives, reads
them as data, and discards them; do not redistribute them.

## 4. Manual Adaptation

When the workflow reports that a version needs adaptation, work by hand in a
separate working directory with a temporary HOME, keeping the issue report
with its comparison against the previous archive. Record sources, dates,
sizes, and SHA256 hashes, and mark missing evidence as "not obtained", never
as passed. A client version alone does not prove that a server with the same
version is required or compatible.

| Change | Required action |
|---|---|
| Node, native modules, or search tools changed | Inspect the ABI and dependencies; adjust the version checks, exact patch targets, and tests; reuse the runtime only after validation |
| Probe or command wrapper changed | Keep exact matching; the probe in the workflow report is the new fixture. Re-check ordinary SSH, PTY, and child-process isolation |
| Installation protocol, state format, data migration, or kernel requirements changed | Review feasibility, migration, and recovery first; keep the version unsupported until that review passes |
| Client and server versions diverge | Review the version relationship assumed by the metadata, packaging checks, and tests |

1. Make the minimum necessary adaptation. Continue rejecting unknown
   archives, preserve the original RPATH/RUNPATH, and keep the existing
   `source-server` commands.
2. Update `compatibility.json`: candidate identities, official archive size
   and hash, exact executable hashes, and applicable limitations. Start with
   the validation entries `pending`; never copy previous dates or passing
   results.
3. Validate as in Section 5, on a real CentOS 7 host as well as in the
   container. Record the evidence in `compatibility.json` and
   `docs/VALIDATION.md`, and set the status to `stable` only when every entry
   passed.
4. Publish by pushing the tag `v<ZCode version>`, which runs the release
   workflow. The packaging script refuses a stable bundle whose ZCode version
   is missing from `verified_zcode_versions`.

## 5. Validation Evidence

The workflow validates the prepared `bot` branch twice: lint, the unit tests,
and ShellCheck on the runner, then `scripts/ci_centos7.sh` in a `centos:7`
container. The script runs the same checks as an ordinary user and then the
integration suite with a temporary HOME and loopback SSH:

- Installation and maintenance: fresh and repeated installation, preparation
  without activation, repair, `status --json`, verify, daemon handshake, and
  uninstall, with Node, child processes, native modules, PTY, search tools,
  and immutable release content verified.
- The exact SSH probe and its official wrapper: altered probes, ordinary
  SSH, PTY sessions, and different arguments must not trigger the
  compatibility override; damaged state or files fall back to system behavior.
- An upgrade from the previous published release, including rollback after
  an injected post-activation failure, or a same-version repair when the
  pinned version is revalidated; crash and stale-state recovery; daemon
  survival after a short-lived connection; and isolation of unrelated
  `.bashrc` content, user tasks, and the system command environment.

The container has the CentOS 7 userland but the kernel of the runner, and the
evidence names that kernel. Validate a kernel-specific change by also running
the suite with Docker on a real CentOS 7 host. From the source root of the
proposed release:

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
with `--repair-cli /absolute/path/to/published-release/bin/zcode-centos7`.
The previous release must be an original release bundle with all support
files, not a copied CLI alone. The integration script uses a temporary HOME
and cleans up its own test processes; restrict fault injection to these
temporary objects, never a production directory. If the runtime identity
changes, validate upgrade and recovery with the old and new runtimes
separately. Upgrades that skip versions or cross installation models need
separate validation, and a changed probe, runtime, or state format also
needs its failure recovery paths verified.

`compatibility.json` records the scope: `validation` holds one entry per
check with its status and date, and `verified_zcode_versions` the versions
with passed evidence. These checks cover neither Windows desktop operation
nor host reboot recovery, and an exclusion does not establish verification.

## 6. Versioning and Release

- A release is identified by the ZCode version it supports: the tag is
  `v<X.Y.Z>`, the bundle is `zcode-server-centos7-<X.Y.Z>-x86_64.tar.gz`, its
  top-level directory is `zcode-server-centos7-<X.Y.Z>`, and `tool_version`
  in `compatibility.json` is `<X.Y.Z>`. There is no separate tool version.
- The workflow publishes only a tag that does not exist yet: a version newer
  than the pinned one is a release; the pinned version is only revalidated,
  and once its tag exists only as a dry run; an older version is refused. A
  candidate is merged and tagged only after its validation passed; a failed
  run leaves the pull request open.
- Re-releasing the same ZCode version is a manual decision, for example
  after a fix in the helper or the probe fixture or when the official archive
  changes under the same version. Validate it with a dry run first, then
  merge and push a tag that differs from the published one. Never move a
  published tag, overwrite its assets, or silently relax hash checks.
- `previous_release` in `compatibility.json` names the release a run
  upgrades or repairs from. A finished release sets it to itself, so the
  next run starts from the latest release.
- Keep `compatibility.json`, `docs/RELEASE_NOTES.md` and
  `docs/VALIDATION.md` synchronized: version-specific facts belong there,
  while the README and this guide are version-free and the unit tests reject
  a version in them. Each git tag keeps the documents of its release.
- For a manual release, build with an explicit runtime archive and verify the
  artifacts (bundled documents, runtime, metadata, archive SHA256):

  ```bash
  RUNTIME_ARCHIVE=/absolute/path/to/verified-runtime.tar.gz make release
  ```

  A derived archive's hash belongs to local installation state, not to the
  official archive identity. Do not redistribute proprietary ZCode archives.

## 7. User Deployment and Recovery

Deploy only a release that explicitly supports the current client. A repair
keeps an installation that already runs the pinned server version on that
server; it is not a server downgrade. The verified upgrade source of each
release is recorded in the [validation record](VALIDATION.md). Before
upgrading, finish remote tasks, disconnect the desktop, and keep the complete
previous tool directory, old official archive, compatibility metadata,
installed state, and local derived archives, runtime, and backups: they are
the recovery material. Derived archives embed their original absolute paths
and cannot be moved to another home directory or installation root.

Verify and unpack the new tool, obtain its official archive, and run the
following from the new tool directory as the same SSH user:

```bash
bin/zcode-centos7 source-server repair \
  --archive /absolute/path/to/supported-official-server.tar.gz
bin/zcode-centos7 source-server verify
bin/zcode-centos7 source-server status --json
```

Check each exit status and stop if a command fails. Connect the matching new
client only after verify succeeds and status reports `ready` as `true`. To
check daemon readiness, run `verify --handshake`; it starts or reuses a
daemon and leaves it running. Replacing tool files alone does not migrate the
server or its state.

After a failure, keep redacted logs and check the active server version,
running state, and recovery outcome with a tool that matches the restored
state. If recovery is incomplete, follow that release's verified recovery
procedure; do not repeat the desktop installation or edit pointers or state
by hand. Automatic rollback of a failed activation does not guarantee a
downgrade, and neither does repair with an older tool; `uninstall` only
removes the compatibility hook. If the client was already upgraded while the
server reverted, use the previous matching client or wait for adaptation,
and do not let the new client force another unsupported installation.

## 8. Release Checklist

The workflow performs these steps for a routine release. For a manual release,
complete them by hand and copy the checklist into the validation record with
each result and evidence location, distinguishing passed, failed, pending,
and excluded items.

- [ ] Record the client identity, official server requirements, upgrade source, and official archive size/SHA256; mark missing evidence.
- [ ] Compare the desktop packages, the probe and its wrapper, the manifest, ELF files, ABI, the installation protocol, and migration needs; classify the changes and justify runtime reuse.
- [ ] Make the minimum adaptation and update the identities and tests without inheriting previous passing results.
- [ ] Pass syntax checks, unit tests, ShellCheck, and the CentOS 7 integration checks including upgrade, failure recovery, and explicit repair; state which version-skipping upgrades are unverified.
- [ ] Disclose the unverified areas: desktop operation and host reboot.
- [ ] Synchronize the metadata, release notes, validation record, and bundle contents and verify the hashes; after deployment, keep the recovery material and check state and connectivity.
