# Changelog

## Unreleased

- Switch to upstream [tplinkrouterc6u v5.48.0](https://github.com/AlexandrErohin/TP-Link-Archer-C6U/tree/v5.48.0).
  Device Isolation reads now recover from an expired session. VPN device
  assignments use the client’s updated request format.

- After a router login fails, queued operations now report the failure
  without attempting another login for the same provider configuration.
  This reduces the risk of locking out the router admin account during a
  plan. Check connectivity and credentials before starting a new run.

- The provider checks for external edits before updating or deleting DHCP
  reservations and port forwards. If a write loses its reply or the session
  expires during verification, refresh and review a new plan before retrying.

## v0.2.0 (2026-12-17)

- Added import-first managed resources for wireless radios and networks
  (`tplink_wireless_radio`, `tplink_wireless_network`), DHCP server
  (`tplink_dhcp_server`), access control and blacklist entries
  (`tplink_access_control`, `tplink_blocked_device`), device isolation
  (`tplink_device_isolation`), and VPN server/client settings
  (`tplink_vpn_server`, `tplink_vpn_client`, `tplink_vpn_client_device`).
  Hardware-verified on AX23 v2.0 (fw 1.1.2 Build 20250814) for `tplink_blocked_device`,
  `tplink_device_isolation`, `tplink_wireless_network` (`iot_5g`),
  `tplink_wireless_radio` (`5g`), `tplink_vpn_server` (`openvpn`), and
  `tplink_access_control` (`blacklist` mode); PPTP enable is rejected by
  firmware (#21) and remaining write paths have virtual-router coverage (#22).
- Added read-only data sources for wireless radios and networks, DHCP leases,
  IPv6, Ethernet ports, mesh nodes and clients, client statistics, access
  control, device isolation, and VPN status, and extended `tplink_router`,
  `tplink_devices`, and `tplink_dhcp_reservations` (all 17 data sources
  verified on AX23 v2.0).
- **Breaking change:** Removed `password_key_pin`, `auth_key_pin` and the
  `tplink_py.keyprobe` utility. The AX23 v2 regenerates both keys at boot.
  Review your management connection before removing these arguments or
  unsetting `TPLINK_PASSWORD_KEY_PIN` and `TPLINK_AUTH_KEY_PIN` for inventory.
  Stay on v0.1.0 if you require static key verification.
- Session recovery now uses the router library’s `SessionExpired` exception.
  A timeout message alone cannot trigger a retry.
- Added native Linux arm64 release builds and offline package validation,
  starting with v0.2.0. Existing v0.1.0 artifacts are unchanged.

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
