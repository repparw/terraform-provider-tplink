---
name: verify-tplink-provider
description: Verify TP-Link provider changes to router behavior, Terraform schema or state, and release packages. Skip routine fleet operations.
---

# Verify the TP-Link provider

Start without a router. From the repo root, use an isolated environment with
`./python[test]` installed. Check that `tplink_py.__file__` points into this
checkout, especially when switching worktrees. Run `python -m pytest -q python/tests`.

Choose additional checks by what changed. Use the workflows at the candidate
commit and check which cases they actually exercise.

- **Router client or adapter.** Exercise the affected path with a fake client.
  For writes, check read-back and distinguish explicit session expiry from a
  timeout after the router may have committed. Assert that a timeout never
  replays the write. For a dependency change, run `python python/check_dependency_pin.py`
  with network access and check the tests against the pinned fork revision.
- **Schema or state.** Follow [schema-smoke](../../../.github/workflows/python-ci.yml)
  and the [mock lifecycle](../../../.github/workflows/python-terraform-acceptance.yml).
  Use disposable state, the workflow's mock site, a fresh `TPLINK_MOCK_STORE`
  and the invalid mock host. Check the actual CLI schema and planned actions.
  After import or apply, expect a clean second plan. For import-only resources,
  compare the mock store before and after Terraform destroy. The device
  configuration must be unchanged.
- **Packaging or release.** Follow the [package workflow](../../../.github/workflows/python-package.yml),
  [release-cut workflow](../../../.github/workflows/python-release-cut.yml), and
  [release procedure](../../../RELEASING.md). Verify the frozen executable and
  install the exact ZIP through the offline mirror. Record the platform,
  revision, `python-package.yml` run ID, and artifact digest. A development
  override bypasses registry installation. Cut releases only from verified
  `main` commits after the pre-tag read-only Alpha check, then repeat the
  read-only Alpha check on the tag-run `release-linux_amd64` artifact before
  approving `publish`.

## Hardware boundary

Use hardware only when the task calls for it. The router allows one admin
session. Coordinate access before login, even for a read-only plan. Stop on a
pin mismatch until the new keys are independently verified. Keep credentials,
inventory, raw plans and state private. A live write needs explicit authorization
for that change and a recovery path.

Report separately what passed in simulation, which package was tested, and
which operations ran on which device and firmware. Call out untested writes.
Leave deployment and consumer lockfile changes to the consuming project.
