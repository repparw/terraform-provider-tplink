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

## Read-only router inventory for OpenTofu

The replacement for `cmd/tfinventory` uses the pinned Python SG client and
never changes router configuration. It writes `inventory.auto.tfvars` and
`imports.tf` with restrictive file permissions. Both contain private LAN data
and must remain gitignored.

```sh
. .venv/bin/activate
export TPLINK_PASSWORD='...'
python -m tplink_py.inventory --dry-run --dir /path/to/nix/infra/router
python -m tplink_py.inventory --dir /path/to/nix/infra/router
```

Review both generated files and confirm that existing household reservations
are preserved before `tofu plan`. Never run `tofu apply` until the plan has
been checked. This tool requires local access to the router; all of its tests
run against local objects only.
