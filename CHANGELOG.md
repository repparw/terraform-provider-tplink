# Changelog

## Unreleased

- Added import-first managed resources for wireless radios and networks
  (`tplink_wireless_radio`, `tplink_wireless_network`), DHCP server
  (`tplink_dhcp_server`), access control and blacklist entries
  (`tplink_access_control`, `tplink_blocked_device`), device isolation
  (`tplink_device_isolation`), and VPN server/client settings
  (`tplink_vpn_server`, `tplink_vpn_client`, `tplink_vpn_client_device`).
  Among the new writes, 5 GHz MU-MIMO was exercised on AX23 v2; the other new
  settings have virtual-router coverage.
- Added read-only data sources for wireless radios and networks, DHCP leases,
  IPv6, Ethernet ports, mesh nodes and clients, client statistics, access
  control, device isolation, and VPN status, and extended `tplink_router`,
  `tplink_devices`, and `tplink_dhcp_reservations`.
- **Breaking change:** Removed `password_key_pin`, `auth_key_pin` and the
  `tplink_py.keyprobe` utility. The AX23 v2 regenerates both keys at boot.
  Review your management connection before removing these arguments or
  unsetting `TPLINK_PASSWORD_KEY_PIN` and `TPLINK_AUTH_KEY_PIN` for inventory.
  Stay on v0.1.0 if you require static key verification.
- Session recovery now uses the router library’s `SessionExpired` exception.
  A timeout message alone cannot trigger a retry.
- Added native Linux arm64 release builds and offline package validation,
  starting with the first release after v0.1.0. Existing v0.1.0 artifacts
  are unchanged.

## v0.1.0 (2026-11-03)

- Python/Pyvider provider is now the sole maintained implementation.
- Two managed resources, five read-only data sources, and compatible state
  identities for existing router configuration.
- Hardware-tested Archer AX23 v2.0 read, update, import, replacement planning
  and delete lifecycles, plus RSA public-key verification.
- Explicit session-expiry handling with no retry on ambiguous transport errors.
- New read-only Python inventory generator for OpenTofu adoption.
- Frozen Linux/macOS/Windows provider releases with accompanying source,
  license attribution, SHA256 checksums, and GPG signing.
- GPL-3.0-or-later becomes the repository license. Go source, its CI and
  its inventory tool are retired, with earlier MIT-licensed revisions retained
  in Git history.
