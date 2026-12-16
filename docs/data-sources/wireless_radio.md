---
page_title: "tplink_wireless_radio Data Source - tplink"
description: |-
  Read selected wireless settings without managing the radio.
---

# tplink_wireless_radio (Data Source)

Set `band` to `"2g"` or `"5g"`. The data source returns `channel`,
`channel_width`, `transmit_power`, `mu_mimo` and `airtime_fairness`.
When the router selects a channel automatically, `channel` stays `"auto"`
as the operating frequency changes.

```hcl
data "tplink_wireless_radio" "main" {
  band = "5g"
}
```
