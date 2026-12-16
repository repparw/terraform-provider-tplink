# Python provider

The provider uses Pyvider for Terraform protocol v6 and the
[pinned router library](dependency-lock.json) for TP-Link SG sessions.
It selects the SG adapter directly to avoid probing other router families
with admin credentials.

The [provider reference](../docs) describes the development branch.
The Terraform acceptance workflow runs against a persistent virtual router.
The new management tests exercise the pinned library's setters against
mock forms. They do not establish that a firmware version accepts a write.
See the [release checklist](../RELEASING.md) for hardware and packaging details.

Run isolated unit tests:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e './python[test]'
pytest python/tests
```

The Go build and release workflow has been removed. Any final Python registry package must be a self-contained
single executable tested through the full provider installation lifecycle.

## Licensing and distribution

The project and frozen Python executable are GPL-3.0-or-later covered.
The retired Go implementation remains available in Git history under MIT. The packaging workflow gathers a
source archive and license inventory for each platform. Release publication
is blocked when a dependency source archive cannot be obtained; review the
resulting archive and license evidence before the first public release.

## RSA public-key pinning

The retired Go `cmd/keyprobe` has been replaced by a Python read-only
probe. Run `python -m tplink_py.keyprobe --host http://192.168.0.1`
over a trusted connection and separately verify the fingerprints before
configuring `password_key_pin` and `auth_key_pin`. The command reads
the two public RSA keys without authenticating.

The provider schema exposes optional `password_key_pin` and `auth_key_pin`
attributes, equivalent to the originally verified RSA
pre-authentication SPKI fingerprints. The pins must be enrolled over a trusted
connection. They are intentionally optional; configuring them against a Python
library without SG pin verification fails closed instead of silently ignoring
them.

CI checks that the branch in `dependency-lock.json` still points to the
pinned commit and tests both SG key checks against that revision.
Correctly pinned login and mismatched password/authentication pins were checked
on the AX23. In each mismatch case authorization failed before session setup.
No router I/O occurs during provider configuration.

## Read-only router inventory for OpenTofu

The replacement for `cmd/tfinventory` uses the pinned Python SG client and
never changes router configuration. It writes `inventory.auto.tfvars` and
`imports.tf` with restrictive file permissions. Both contain private LAN data
and must remain gitignored.

```sh
. .venv/bin/activate
export TPLINK_PASSWORD='...'
# Optionally supply trusted fingerprints via TPLINK_PASSWORD_KEY_PIN / TPLINK_AUTH_KEY_PIN
python -m tplink_py.inventory --dry-run --dir /path/to/nix/infra/router
python -m tplink_py.inventory --dir /path/to/nix/infra/router
```

Review both generated files and confirm that existing household reservations
are preserved before `tofu plan`. Never run `tofu apply` until the plan has
been checked. This tool requires local access to the router; all of its tests
run against local objects only.
