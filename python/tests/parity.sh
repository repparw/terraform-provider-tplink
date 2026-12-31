# Run after the virtual router acceptance lifecycle.
set -euo pipefail
: "${TPLINK_MOCK_STORE:?missing virtual router store}"
: "${TF_CLI_CONFIG_FILE:?missing development override}"
CLI=${CLI:-terraform}
mkdir -p "$RUNNER_TEMP/parity"
cd "$RUNNER_TEMP/parity"
sed '/^resource /,$d' ../lifecycle/main.tf > main.tf
cat >> main.tf <<'HCL'
resource "tplink_dhcp_server" "test" {
  enabled       = false
  primary_dns   = "9.9.9.9"
  secondary_dns = "1.1.1.2"
}
resource "tplink_access_control" "test" { enabled = true }
resource "tplink_device_isolation" "test" { enabled = true }
resource "tplink_vpn_server" "test" {
  protocol = "openvpn"
  enabled  = true
}
resource "tplink_vpn_client" "test" {
  enabled   = true
  server_id = "two"
}
resource "tplink_vpn_client_device" "test" {
  mac     = "02-00-00-00-00-01"
  enabled = true
}
resource "tplink_blocked_device" "test" { mac = "02-00-00-00-00-02" }
resource "tplink_wireless_network" "test" {
  network = "host_5g"
  ssid = "Office & Lab + 5G"
  security = "wpa2_wpa3"
}
HCL
# Both CLIs skip provider validation unless a resource uses it.
cp main.tf original.tf.tmp
for pin in password_key_pin auth_key_pin; do
  sed "/^provider \"tplink\" {/a\  $pin = \"obsolete\"" original.tf.tmp > main.tf
  if "$CLI" validate -no-color > diagnostic.txt 2>&1; then
    echo "Unexpectedly accepted $pin" >&2
    exit 1
  fi
  grep -Fq 'Unsupported argument' diagnostic.txt
  grep -Fq "$pin" diagnostic.txt
done
mv original.tf.tmp main.tf
for setting in dhcp_server access_control device_isolation vpn_client; do
  "$CLI" import "tplink_${setting}.test" router
done
"$CLI" import tplink_vpn_server.test openvpn
"$CLI" import tplink_vpn_client_device.test 02-00-00-00-00-01
"$CLI" import tplink_wireless_network.test host_5g
"$CLI" apply -auto-approve
cat >> main.tf <<'HCL'
data "tplink_dhcp_leases" "test" {}
data "tplink_mesh_nodes" "test" {}
data "tplink_mesh_clients" "test" {}
data "tplink_device_stats" "test" {}
data "tplink_ethernet_ports" "test" {}
data "tplink_ipv6" "test" {}
data "tplink_access_control" "test" {}
data "tplink_device_isolation" "test" {}
data "tplink_vpn_server" "test" {}
data "tplink_vpn_client" "test" {}
data "tplink_wireless_network" "test" { network = "host_5g" }
HCL
"$CLI" apply -auto-approve
"$CLI" plan -detailed-exitcode
"$CLI" show -json > state.json
python - <<'PY'
from pathlib import Path
import json
state = Path("state.json").read_text()
assert "mock-secret" not in state
rows = json.loads(state)["values"]["root_module"]["resources"]
dhcp = next(r["values"] for r in rows if r["type"] == "tplink_dhcp_server")
assert not dhcp["enabled"] and dhcp["primary_dns"] == "9.9.9.9" and dhcp["secondary_dns"] == "1.1.1.2"
data = {r["type"].removeprefix("tplink_"): r["values"] for r in rows if r["mode"] == "data"}
assert data["wireless_network"]["ssid"] == "Office & Lab + 5G"
assert data["wireless_network"]["security"] == "wpa2_wpa3"
assert data["mesh_clients"]["clients"][0]["connection"] == "5G"
assert data["mesh_nodes"]["nodes"][0]["role"] == "main_router"
assert data["ipv6"]["primary_dns"] == "2001:db8::1"
assert len(data["ethernet_ports"]["ports"]) == 2
assert data["device_stats"]["devices"][0]["up_speed"] == 0
assert data["dhcp_leases"]["leases"][0]["remaining"] == "1:02:03"
assert data["access_control"]["blocked_devices"][0]["mac"] == "02-00-00-00-00-02"
assert data["device_isolation"]["enabled"]
assert data["vpn_server"]["openvpn_enabled"]
assert data["vpn_client"]["devices"][0]["enabled"]
assert [s["id"] for s in data["vpn_client"]["servers"] if s["active"]] == ["two"]
PY
# Simulate removal of an imported VPN device through the router UI.
python - <<'PYTEST'
import json, os
from pathlib import Path
store = Path(os.environ["TPLINK_MOCK_STORE"])
rows = json.loads(store.read_text())
key, = [k for k in rows if "form=vpn_user_list" in k]
assert len(rows[key]) == 1
rows[key] = []
store.write_text(json.dumps(rows))
PYTEST
"$CLI" apply -refresh-only -auto-approve
"$CLI" state list > refreshed.txt
if grep -Fxq 'tplink_vpn_client_device.test' refreshed.txt; then
  echo "Externally deleted VPN device remained in state" >&2
  exit 1
fi
cp "$TPLINK_MOCK_STORE" before.json
"$CLI" destroy -auto-approve
python - <<'PY'
import json, os
before = json.load(open("before.json"))
before["admin/access_control?form=black_list"] = []
assert before == json.load(open(os.environ["TPLINK_MOCK_STORE"]))
PY
