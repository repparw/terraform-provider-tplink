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
5. Review the latest release-candidate CI: unit tests, Terraform simulated
   CRUD/import/replace, and Linux/macOS/Windows frozen-binary schema, archive,
   and offline package-installation checks. Download the artifact from the
   *specific successful head commit* being considered for the release.
6. Before tagging, run the Linux release-candidate executable on Alpha and
   perform a read-only plan against the existing router/OpenTofu state.
   Do not modify household entries or use `tofu apply` for this release check.
   After registry publication, independently test fresh `terraform init` and
   `tofu init` with the real registry source addresses and clean caches.
7. Configure the GitHub Actions `publish` environment with mandatory maintainer
   approval and restrict deployments to tags matching `v[0-9]*`. Protect
   these tags against updates and deletion. If tag creation is restricted,
   allow the cut workflow to create them with its repository token. Store
   `GPG_PRIVATE_KEY` and `PASSPHRASE` as environment secrets. Use an RSA/DSA
   GPG signing key (not an ECC-only key) for Terraform Registry compatibility.
   Register its public key with Terraform Registry and separately with OpenTofu.
   Never commit a private key.

## Release procedure

After merging, wait for the test, lifecycle and package workflows on
`main` to pass for the commit you want to release. Use the latest
`tplink-python-linux_amd64` artifact from that commit's package run for
the read-only Alpha check in step 6. Record the SHA-256 of the downloaded
Actions ZIP before extracting it. Use the outer ZIP that contains the
provider package and executable.

Run [Cut Python provider release](.github/workflows/python-release-cut.yml)
from `main`. Enter the version without `v`, the full commit SHA and the
package run ID from the Actions URL. Enter the tested ZIP's digest as
`sha256:<64 lowercase hex digits>`. Repeat the Alpha check if the artifact
changes, even when a rerun keeps the same run ID.

The workflow creates an unsigned annotated tag and dispatches the build
with the repository token. Only the cut job needs `contents: write` and
`actions: write`. The cut stops if a branch or tag already uses the version
name. After approval, publication checks the remote tag against the build
commit. Versions such as `1.2.3-rc.1` publish as prereleases and cannot
become the latest stable release.

If a cut fails before tagging, start a fresh dispatch. Reruns cannot tag.
If dispatch fails after tagging, check Actions for an existing run before
retrying with `gh workflow run python-release.yml --ref refs/tags/vX.Y.Z`.
Never move or recreate the tag.

The `.github/workflows/python-release.yml` workflow builds four
platforms (Linux amd64 and arm64, macOS arm64, and Windows amd64), runs a real Terraform schema handshake and packages binary ZIPs
plus matching source/license ZIPs.
It does **not** publish until the `publish` environment job is approved.
That job validates the artifacts, signs their checksums, verifies the
signature and creates the GitHub Release. A maintainer must then complete registry registration separately.

**Verify the tag build separately.** Python transitive dependencies and PyInstaller are not fully locked,
so a tag-triggered rebuild might differ. After creating the tag, wait for
all four `release` matrix jobs to succeed, download the
`release-linux_amd64` artifact from the **tag-triggered** workflow run, and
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
