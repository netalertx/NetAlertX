## Overview

Import devices from any REST API that returns JSON

Designed to replace small vendor-specific plugins for systems like OPNsense, RouterOS, asset management tools, and custom inventory APIs. Multiple endpoints can be configured independently in a single plugin instance.

### Quick setup guide

Navigate to **Settings** > **REST Import** and click **Add** to create an import definition.

| Field | Description |
|---|---|
| **Name** | Friendly label shown in logs (e.g. `OPNsense DHCP`) |
| **URL** | Full REST endpoint URL |
| **Method** | `GET` or `POST` |
| **Verify SSL** | Disable for self-signed certificates |
| **Auth Type** | `none`, `basic`, or `bearer` |
| **Username / API Key** | Used with `basic` auth |
| **Password / API Secret** | Used with `basic` auth |
| **Bearer Token** | Used with `bearer` auth |
| **Custom Headers** | Optional. One `Key: Value` per line |
| **POST Body** | Optional JSON body for `POST` requests |
| **Device List Path** | Dot-separated path to the array of records (e.g. `rows`, `data.devices`). Leave blank if the response is already an array |

### Field mapping

Map API response fields to NetAlertX scan fields. Leave a mapping blank to skip that field.

| Popup field | Scan column |
|---|---|
| MAC Address | `scanMac` |
| IP Address | `scanLastIP` |
| Device Name | `scanName` |
| Vendor | `scanVendor` |
| SSID | `scanSSID` |
| Device Type | `scanType` |
| Parent MAC | `scanParentMAC` |
| Parent Port | `scanParentPort` |
| Site | `scanSite` |
| VLAN | `scanVlan` |

### Fake MAC generation

Enable **Generate Fake MAC** when the API does not expose MAC addresses (e.g. remote ICMP scans, IP-only inventory systems). A deterministic fake MAC is derived from the IP address using the `fa:ce:` prefix. Requires a valid IP mapping.

> [!WARNING]
> Fake MACs can cause inconsistencies if IP addresses change between scans. Static IPs are strongly recommended when using this feature.

### Presence and device creation

| Popup field | Default | Effect when disabled |
|---|---|---|
| **Counts as present** | On | This import's rows no longer assert the device is currently online - only a real scan (e.g. ARPSCAN) decides that. Name, vendor and other mapped fields still update normally. Use this for an identity/inventory source (e.g. DHCP lease records) that can keep listing a device long after it actually left, so stale records don't suppress or delay real disconnect detection. |
| **Creates new devices** | On | This import can update an already-known device's fields but never originates a new `Devices` entry from this source. Useful for an enrichment-only import running alongside a plugin that does the actual discovery. |

Both default to on, matching today's behavior for every existing import definition - nothing changes until you explicitly turn one off. They're independent: disable either one alone, or both together for a purely passive, enrichment-only, never-asserts-presence import.

### Example: OPNsense Dnsmasq API

See the [OPNsense configuration guide](https://docs.netalertx.com/REST_IMPORT) for details. 

**Response:**
```json
{
  "rows": [
    {
      "hwaddr": "94:18:65:de:22:01",
      "address": "192.168.1.2",
      "hostname": "Orbi-Base-Station",
      "mac_info": "NETGEAR"
    }
  ]
}
```

**Configuration:**
```text
Name:              OPNsense DHCP
URL:               https://firewall/api/dnsmasq/leases/search
Method:            GET
Auth Type:         basic
Username:          admin
Device List Path:  rows
MAC Address:       hwaddr
IP Address:        address
Device Name:       hostname
Vendor:            mac_info
```

DHCP lease records can list a device long after it has actually left the network, and the same device can show up under more than one lease table (e.g. a LAN and a guest network). If that causes delayed/missed disconnects or duplicate-looking devices, turn off **Counts as present** (and **Creates new devices**, if another plugin already discovers these devices) for this import - names/vendors/etc. still update normally, only the presence/creation claim is dropped.

### Notes

- Version: 1.0.0
- Author: `jokob-sk`
- Records with missing or invalid MAC addresses are skipped unless **Generate Fake MAC** is enabled
- Each import definition executes independently; failed imports do not block others
