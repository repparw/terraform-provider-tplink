---
page_title: "tplink_wireless_radio Resource - tplink"
description: |-
  Manage selected settings on an existing Archer AX23 v2 radio.
---

# tplink_wireless_radio (Resource)

Import the existing radio by band. Removing it from state leaves the radio
running. A write can disconnect clients and interrupt a mesh uplink. Review
the plan over wired Ethernet.

```hcl
resource "tplink_wireless_radio" "main" {
  band    = "5g"
  mu_mimo = true
}

import {
  to = tplink_wireless_radio.main
  id = "5g"
}
```

## Settings

Use `2g` or `5g` for the required `band`. Import each band once. The remaining
attributes are optional. Omit a setting to observe it without enforcing it.

| Attribute | Values |
| --- | --- |
| `channel` | `"auto"` or a channel number as a string, such as `"36"` |
| `channel_width` | `"auto"`, `"20"`, `"40"` on either band, plus `"80"` on 5 GHz |
| `transmit_power` | `"low"`, `"middle"`, `"high"` |
| `mu_mimo` | Boolean |
| `airtime_fairness` | Boolean |

Choose channels and widths supported by the router in its configured region.
The provider reads both bands before a write. For a channel or width change,
it sends both values, taking an omitted companion from the live radio.
It checks both bands afterward. A mismatch stops the apply. Inspect the router
and refresh the plan before retrying. The router provides no atomic rollback.

The verified AX23 firmware accepts a standalone 5 GHz MU-MIMO update.
Other write combinations have mock coverage only. Smart Connect, radio
enablement, network names and security settings are outside this resource.
