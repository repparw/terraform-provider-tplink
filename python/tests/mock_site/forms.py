"""In-memory SG forms for the real library's parsers and setters."""
import json
from urllib.parse import parse_qsl

MAC = "02-00-00-00-00-01"


def respond(router, db, path, body, save):
    fields = dict(parse_qsl(body, keep_blank_values=True))
    op = fields.pop("operation")
    forms = {
        router._url_ipv4_dhcps: {"enable": "on", "leasetime": "120", "domain": "local"},
        router._url_device_isolation_enable: {"enable": "false"},
        router._url_device_isolation_list: [{"mac": MAC, "name": "printer"}],
        router._url_access_control_enable: {"enable": "off"},
        router._url_access_control_mode: {"access_mode": "black"},
        router._url_access_control_black_list: [],
        router._url_openvpn: {"enabled": "off", "port": "1194"},
        router._url_pptpd: {"enabled": "off"},
        router._url_vpnconn_openvpn: [],
        router._url_vpnconn_pptpd: [],
        router._url_vpn_client_enable: {"enable": "off"},
        router._url_vpn_client_server: [
            {"key": "one", "type": "openvpn", "enable": "on", "password": "mock-secret"},
            {"key": "two", "type": "wireguard", "enable": "off"}],
        router._url_vpn_client_user_list: [{"mac": MAC, "access": "off"}],
        router._url_ipv4_dhcp_leases: [{"macaddr": MAC, "ipaddr": "192.0.2.10",
                                        "name": "printer", "leasetime": "1:02:03"}],
        "admin/status?form=router": [{"name": "wan", "speed": "1000", "status": "connected",
                                      "duplex": "full"}, {"name": "lan1", "status": "unplugged"}],
        "admin/network?form=status_ipv6&operation=read": {"wan_ipv6_enable": "on",
                                                         "wan_ipv6_pridns": "2001:db8::1"},
        "admin/network?form=wan_ipv6_dynamic&operation=read": {"prefix": "2001:db8::"},
        router._url_easymesh_device_list: [{"mac": MAC, "role": "main_router", "name": "router"}],
    }
    if "mesh_sclient_detail" in path:
        return {"mesh_nclient_list": [{"mac": MAC, "connection_type": "5G", "signal_strength": -60}]}
    if path == router._url_ipv4_dhcps_write:
        path = router._url_ipv4_dhcps
    row = db.setdefault(path, forms[path])
    if op in ("read", "load", "list"):
        return row
    if op == "write":
        row.update(fields)
    elif op == "insert":
        row.insert(0, json.loads(fields["new"]))
    elif op == "remove":
        row.pop(int(fields["index"]))
    elif op == "update":
        index = row.index(json.loads(fields["old"]))
        updated = json.loads(fields["new"])
        if path == router._url_vpn_client_server and updated["enable"] == "on":
            for profile in row:
                profile["enable"] = "off"
        row[index] = updated
    else:
        raise AssertionError(op)
    save(db)
