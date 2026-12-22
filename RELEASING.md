# Python provider release checklist

**v0.1.0 was published on [GitHub](https://github.com/repparw/terraform-provider-tplink/releases/tag/v0.1.0) on 2026-11-03** and is listed in the [Terraform Registry](https://registry.terraform.io/providers/repparw/tplink/latest) and [OpenTofu Registry](https://search.opentofu.org/provider/repparw/tplink/latest).

This checklist records how v0.1.0 was verified and published. Reuse it for
future releases, adjusting the tag, platforms and asset list. The active
Python provider is GPL-3.0-or-later; the retired Go provider remains in Git
history.

## Verified scope and limitations

- Hardware writes verified only on Archer AX23 v2.0, firmware 1.1.2 Build 20250814.
- Frozen Linux binary requires a compatible glibc loader. Stock NixOS needs
  `programs.nix-ld.enable = true;` and any required dynamic libraries such
  as `libz` available to nix-ld. A standalone NixOS packaging option is open.
- The provider only retries explicit router-reported session expiry. Unknown
  network timeouts are not retried, as writes may already have succeeded.
- Passive-first auto-detection is not in the Python release. AX23 uses SG
  explicitly and avoids legacy credential-based probing.

## Before release

1. Run `python python/check_dependency_pin.py` to confirm the pinned
   Python-library commit still resolves to the reviewed SHA in
   `python/dependency-lock.json`. Keep the matching source available.
2. Check that Terraform and OpenTofu reject both removed RSA pin arguments
   during the virtual router acceptance run.
3. Keep `docs/` and `examples/` in sync with the Python provider schema and the new Python inventory generator.
4. Review the CI-produced, per-platform `tplink-provider-sources_*.zip` archives.
   The automated `python/verify_release_sources.py` gate checks archive integrity,
   provider and router-library source presence, dependency source hashes, and
   the license inventory. This is not a substitute for a human review of the
   actual frozen binary's transitive components, corresponding-source coverage,
   and third-party license obligations. Historical Go versions retain MIT terms.
5. Review the exact `main` commit's CI runs after merge:
   - `Python provider tests` (`.github/workflows/python-ci.yml`)
   - `Terraform and OpenTofu lifecycle acceptance` (`.github/workflows/python-terraform-acceptance.yml`)
   - `Python provider frozen executable` (`.github/workflows/python-package.yml`)

   All three run automatically on every push to `main` (and can also be
   dispatched manually on `main`). Download the `tplink-python-linux_amd64`
   artifact from the *specific successful `main` run* for the exact candidate
   commit SHA and note that `python-package.yml` run ID.
6. Before cutting a release tag, run that Linux release-candidate executable
   on Alpha and perform a read-only plan against the existing router/OpenTofu
   state. Do not modify household entries or use `tofu apply` for this release
   check. After registry publication, independently test fresh `terraform init`
   and `tofu init` with the real registry source addresses and clean caches.
7. Configure GitHub repository protections before cutting a release:
   - Configure the GitHub Actions `publish` environment with mandatory
     maintainer approval and a tag-only deployment policy (`v*` tags). Store
     `GPG_PRIVATE_KEY` and `PASSPHRASE` as `publish` environment secrets only
     (never as repository-wide secrets). Use an RSA/DSA GPG signing key (not
     an ECC-only key) for Terraform Registry compatibility. Register its public
     key with Terraform Registry and separately with OpenTofu. Never commit a
     private key.
   - Ensure GitHub Actions workflow permissions allow `python-release-cut.yml`
     to use its job-scoped `GITHUB_TOKEN` (`contents: write` and
     `actions: write`).
   - If a repository tag ruleset restricts `v*` tags, keep tag updates and
     deletions blocked and add `GitHub Actions` as a bypass actor (or allow
     creation from trusted workflows) so `python-release-cut.yml` can create
     new non-overwriting annotated `v*` tags without a long-lived PAT.

## Release procedure

Only after the release PR is merged to `main`, all three exact-SHA `main` CI
workflows succeed, and the pre-tag Alpha read-only check passes on that commit's
`tplink-python-linux_amd64` artifact, manually dispatch **Cut Python provider
release** (`.github/workflows/python-release-cut.yml`) from `main`:

- `version`: bare SemVer without a leading `v` (for example `0.3.0`; tagged as
  `v0.3.0`). The public Terraform Registry expects `v`-prefixed semantic-version
  tags; the old `pyprovider-v*` convention cannot publish a registry version.
- `commit_sha`: the exact 40-character commit SHA on `main`'s first-parent
  history to tag.
- `alpha_pre_tag_check_confirmed`: set to `true` only after completing the
  read-only Alpha plan check against that commit's Linux artifact.
- `alpha_pre_tag_package_run_id`: the numeric GitHub Actions run ID of the
  verified `main` `python-package.yml` run whose `linux_amd64` artifact passed
  on Alpha.

The release-cut workflow (`python/release_cut.py`) runs in two jobs:

1. `verify` (read-only `contents: read`, `actions: read`, `main` only):
   validates the version, exact 40-character SHA on `main`'s first-parent
   history, absence of any existing `v<version>` tag or GitHub Release (including
   drafts), successful latest `main` CI runs and jobs across `python-ci.yml`,
   `python-terraform-acceptance.yml`, and `python-package.yml` (all four
   platforms), matching `alpha_pre_tag_package_run_id`, immutable dependency pin
   at the exact `commit_sha`, and dispatch support in `commit_sha`'s
   `.github/workflows/python-release.yml`.
2. `cut` (`contents: write`, `actions: write`, `main` only, zero custom
   secrets): creates a non-overwriting annotated tag `refs/tags/v<version>` via
   the GitHub Git Data API, reads it back to confirm it is an annotated tag
   pointing to `commit_sha`, and explicitly dispatches
   `.github/workflows/python-release.yml` on `refs/tags/v<version>` (because
   tags pushed with `GITHUB_TOKEN` do not fire `push: tags` triggers).

If tag creation succeeds but the `workflow_dispatch` trigger fails transiently,
do **not** delete or move the tag; trigger the existing 4-platform release build
manually with:

```bash
gh workflow run python-release.yml --ref refs/tags/v<version>
```

The `.github/workflows/python-release.yml` workflow accepts both `push: tags`
(`v[0-9]*`) and `workflow_dispatch` **strictly on `v`-prefixed SemVer tags**
(manual dispatches on branches or untrusted refs are rejected before either
`release` or `publish` runs). It builds four platforms (Linux amd64 and arm64,
macOS arm64, and Windows amd64), runs a real Terraform schema handshake, and
packages binary ZIPs plus matching source/license ZIPs.
It does **not** publish until the `publish` environment job is approved.
That job validates the artifacts, signs their checksums, verifies the
signature, and creates the GitHub Release (`--verify-tag`). A maintainer must
then complete registry registration separately.

**The `main` CI package artifact is a preflight candidate, not proof of the
final release binary.** Python transitive dependencies and PyInstaller are not
fully locked, so a tag rebuild might differ. After the release cut dispatches
`python-release.yml`, wait for all four `release` matrix jobs to succeed,
download the `release-linux_amd64` artifact from the **tag** workflow run, and
repeat Alpha's read-only executable/plan checks on that exact artifact.
Inspect the matching source ZIP and dependency inventory from the same run.
Only approve the protected `publish` job after this second check succeeds.
If the tag artifact fails, do not publish or move the tag; fix the issue and
prepare a new candidate/version. Configure the protected environment before
creating any tag because a newly referenced GitHub environment may have no
approval rules until explicitly configured.

For Terraform Registry, sign in through GitHub, add the ASCII-armored public
GPG key in User Settings > Signing Keys, then use Publish > Provider to register
`repparw/terraform-provider-tplink` (see
[HashiCorp's publishing guide](https://developer.hashicorp.com/terraform/registry/providers/publishing)).

For OpenTofu Registry, use the **GitHub issue forms** in
[opentofu/registry](https://github.com/opentofu/registry):
[provider submission](https://github.com/opentofu/registry/issues/new?template=provider.yml)
and [provider signing-key submission](https://github.com/opentofu/registry/issues/new?template=provider_key.yml).
These must be submitted through the interactive issue-form UI. Its automation
explicitly rejects plain API/CLI-created issues and direct metadata PRs.
Allow for review before relying on `registry.opentofu.org/repparw/tplink`.

Starting with the next release after 0.1.0, the matrix also produces
`terraform-provider-tplink_<version>_linux_arm64.zip` and its matching
`tplink-provider-sources_<version>_linux_arm64.zip`. Both pass the same
schema handshake, offline registry installation, and source verification gates
as the other platforms before signing. CI builds natively on
[GitHub's `ubuntu-24.04-arm` runner](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
The existing 0.1.0 assets remain unchanged.

Expected assets for 0.1.0:

- `terraform-provider-tplink_0.1.0_linux_amd64.zip`
- `terraform-provider-tplink_0.1.0_darwin_arm64.zip`
- `terraform-provider-tplink_0.1.0_windows_amd64.zip`
- `tplink-provider-sources_0.1.0_linux_amd64.zip`
- `tplink-provider-sources_0.1.0_darwin_arm64.zip`
- `tplink-provider-sources_0.1.0_windows_amd64.zip`
- `terraform-provider-tplink_0.1.0_manifest.json` (protocol 6.0)
- `terraform-provider-tplink_0.1.0_SHA256SUMS`
- `terraform-provider-tplink_0.1.0_SHA256SUMS.sig` (binary detached GPG)

Each archive contains the frozen `terraform-provider-tplink_v0.1.0`
executable (with `.exe` on Windows), the GPL license and notices.
The checksum file covers all six ZIPs and the versioned manifest.

Verify the signature against the published public signing key and the zip
checksums before registering the release. Confirm independent
`terraform init` / `tofu init` using supported registry addresses and a
clean provider cache. Do not assume a release visible on GitHub is usable
from either registry.

## Documentation and scope

The provider's identity is `tplink`. The
registry source addresses `registry.terraform.io/repparw/tplink` and
`registry.opentofu.org/repparw/tplink` are independently registered.
v0.1.0 is listed in both registries. Only AX23 v2.0 firmware 1.1.2 has
been hardware-validated; other devices require independent testing.
