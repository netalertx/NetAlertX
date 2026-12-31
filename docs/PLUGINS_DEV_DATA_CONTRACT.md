# Plugin Data Contract

This document specifies the exact interface between plugins and the NetAlertX core.

> [!IMPORTANT]
> Every plugin must output data in this exact format to be recognized and processed correctly.

## Overview

Plugins communicate with NetAlertX by writing results to a **pipe-delimited log file**. The core reads this file, parses the data, and processes it for notifications, device discovery, and data integration.

**File Location:** `/tmp/log/plugins/last_result.<PREFIX>.log`

**Format:** Pipe-delimited (`|`), one record per line. Values cannot contain `|`, carriage returns, or newlines; `Plugin_Objects` replaces these delimiter characters with spaces when serializing rows.

**Columns:** 9 (mandatory), or 13 (+ 4 optional helper columns), or 27 (+ 14 optional dedicated scan fields), or 31 (+ 4 more creation-time flags). No other column count is accepted.


## Using `plugin_helper.py`

The easiest way to ensure correct output is to use the [`plugin_helper.py`](https://github.com/netalertx/NetAlertX/blob/main/server/plugins/plugin_helper.py) library:

```python
from plugin_helper import Plugin_Objects

# Initialize with your plugin's prefix
plugin_objects = Plugin_Objects("YOURPREFIX")

# Add objects
plugin_objects.add_object(
    objectPrimaryId="device_id",
    objectSecondaryId="192.168.1.1",
    DateTime="2023-01-02 15:56:30",
    watchedValue1="online",
    watchedValue2="null",
    watchedValue3="null",
    watchedValue4="null",
    Extra="Additional data",
    ForeignKey="aa:bb:cc:dd:ee:ff",
    helpVal1="null",
    helpVal2="null",
    helpVal3="null",
    helpVal4="null"
)

Please note unavailable values need to be set to `"null"` 

# Write results (handles formatting, sanitization, and file creation)
plugin_objects.write_result_file()
```

The library automatically:

- Validates data types
- Sanitizes string values
- Normalizes MAC addresses
- Writes to the correct file location
- Creates the file in `/tmp/log/plugins/last_result.<PREFIX>.log`

## Column Specification

> [!NOTE]
> The order of columns is **FIXED** and cannot be changed. All 9 mandatory columns must be provided. Optional columns are all-or-nothing per group: if you use any helper column (`helpVal1`), supply `helpVal1` through `helpVal4`; if you use any dedicated scan field, supply the 4 helpers before them and either the first 14 (27 columns) or all 18 (31 columns). A line with any other column count (e.g. 10, 12, 14, 26 or 30) is rejected.

### Mandatory Columns (0–8)

| Order | Column Name | Type | Required | Description |
|-------|-------------|------|----------|-------------|
| 0 | `objectPrimaryId` | string | **YES** | The primary identifier for grouping. Examples: device MAC, hostname, service name, or any unique ID |
| 1 | `objectSecondaryId` | string | no | Secondary identifier for relationships (e.g., IP address, port, sub-ID). Use `null` if not needed |
| 2 | `DateTime` | string | **YES** | Timestamp when the event/data was collected. Format: `YYYY-MM-DD HH:MM:SS` |
| 3 | `watchedValue1` | string | **YES** | Primary watched value. Changes trigger notifications. Examples: IP address, status, version |
| 4 | `watchedValue2` | string | no | Secondary watched value. Use `null` if not needed |
| 5 | `watchedValue3` | string | no | Tertiary watched value. Use `null` if not needed |
| 6 | `watchedValue4` | string | no | Quaternary watched value. Use `null` if not needed |
| 7 | `Extra` | string | no | Any additional metadata to display in UI and notifications. Use `null` if not needed |
| 8 | `ForeignKey` | string | no | Foreign key linking to parent object (usually MAC address for device relationship). Use `null` if not needed |

### Optional Columns (9–12)

| Order | Column Name | Type | Required | Description |
|-------|-------------|------|----------|-------------|
| 9 | `helpVal1` | string | *conditional* | Helper value 1. If used, all help values must be supplied |
| 10 | `helpVal2` | string | *conditional* | Helper value 2. If used, all help values must be supplied |
| 11 | `helpVal3` | string | *conditional* | Helper value 3. If used, all help values must be supplied |
| 12 | `helpVal4` | string | *conditional* | Helper value 4. If used, all help values must be supplied |

> **Note:** `plugin_helper.py`'s `Plugin_Object.__init__` defaults an omitted/`None` `helpVal1-4` to `""` - a real `0` or `False` you pass explicitly is preserved as-is (checked via `is not None`, not truthiness), same as `watchedValue1-4`.

### Dedicated Scan Fields (13–30)

Eighteen optional columns let a plugin fill a named `CurrentScan` column directly, instead of squatting on a generic `helpVal1-4` / `watchedValue1-4` slot and mapping it with `mapped_to_column`. They follow `helpVal4` in this fixed order:

| Order | `ScanFields` attribute | Stored in column | Feeds `CurrentScan` column | Wire values |
|-------|------------------------|------------------|----------------------------|-------------|
| 13 | `presence` | `scanPresence` | `scanPresence` | `1`, `0`, `null` |
| 14 | `createsDevice` | `scanCreatesDevice` | `scanCreatesDevice` | `1`, `0`, `null` |
| 15 | `notificationMode` | `scanNotificationMode` | `scanNotificationMode` | text, `null` |
| 16 | `site` | `scanSite` | `scanSite` | text, `null` |
| 17 | `parentMAC` | `scanParentMAC` | `scanParentMAC` | text, `null` |
| 18 | `parentPort` | `scanParentPort` | `scanParentPort` | text, `null` |
| 19 | `vendor` | `scanVendor` | `scanVendor` | text, `null` |
| 20 | `name` | `scanName` | `scanName` | text, `null` |
| 21 | `type` | `scanType` | `scanType` | text, `null` |
| 22 | `ssid` | `scanSSID` | `scanSSID` | text, `null` |
| 23 | `vlan` | `scanVlan` | `scanVlan` | text, `null` |
| 24 | `lastConnection` | `scanLastConnection` | `scanLastConnection` | text, `null` |
| 25 | `lastQuery` | `scanLastQuery` | `scanLastQuery` | text, `null` |
| 26 | `syncHubNode` | `scanSyncHubNode` | `scanSyncHubNode` | text, `null` |
| 27 | `favorite` | `scanFavorite` | `scanFavorite` | `1`, `0`, `null` |
| 28 | `staticIP` | `scanStaticIP` | `scanStaticIP` | `1`, `0`, `null` |
| 29 | `isNew` | `scanIsNew` | `scanIsNew` | `1`, `0`, `null` |
| 30 | `isArchived` | `scanIsArchived` | `scanIsArchived` | `1`, `0`, `null` |

The last four (`favorite`, `staticIP`, `isNew`, `isArchived`) are **creation-time flags**: they seed the matching `Devices` column (`devFavorite`, `devStaticIP`, `devIsNew`, `devIsArchived`) only when a device is first created from the row, and are never applied to a device that already exists. `null` (not supplied) means "use the `NEWDEV_*` setting" (`NEWDEV_devFavorite`, `NEWDEV_devStaticIP`, `NEWDEV_devIsNew`, `NEWDEV_devIsArchived`). An explicit `0` is a real value and overrides a `NEWDEV_*` default of `1`. When several plugins report the same new MAC in one scan cycle, only the rows with `createsDevice` set are combined: any `1` wins, `null` is ignored, and a flag no creating row supplied falls back to the setting. Rows that cannot create the device (`createsDevice=0`) do not contribute. `isNew` and `isArchived` never suppress the `New Device` event, which is always recorded; `notificationMode` (`quiet`) only stops it from being sent as a notification. The two are independent, so both can apply to the same device.

> [!NOTE]
> A line may be 27 columns (the first 14 scan fields only) or 31 columns; a 27-column line is read as if the four creation-time flags were `null`. A hub receiving results from nodes must be upgraded before its nodes, because an older hub rejects a 31-column line.

With `plugin_helper.py` you never build the line by hand - pass a `ScanFields` and leave out what you don't have:

```python
from plugin_helper import Plugin_Objects, ScanFields

plugin_objects.add_object(
    primaryId='aa:bb:cc:dd:ee:ff',
    secondaryId='192.168.1.20',
    watched1='online',
    watched2='null',
    watched3='null',
    watched4='null',
    extra='',
    foreignKey='aa:bb:cc:dd:ee:ff',
    scan_fields=ScanFields(name='Living room TV', vendor='Samsung', presence=True),
)
```

`presence=True` is written as `1` and `False` as `0`; every attribute left out is written as `null`. Passing `scan_fields` at all makes the line 31 columns (any unused helper is written as empty, every unset scan attribute as `null`). When reading, a 27-column line is also valid and treats `favorite`, `staticIP`, `isNew` and `isArchived` as `null`.

See [Recommended pattern](#recommended-pattern) for when to use these instead of a helper slot.

## Usage Guide

### Empty/Null Values

- Represent empty values as the literal string `null` (not Python `None`, SQL `NULL`, or empty string)
- Example: `device_id|null|2023-01-02 15:56:30|status|null|null|null|null|null`
- `null` is a reserved sentinel meaning *not supplied*. A dedicated scan field can't carry the literal text `null` as a real value; an empty string (`""`) *is* a real value there, unlike for the legacy slots where `""` and `null` both mean unset.

### Watched Values

**What are Watched Values?**

Watched values are fields that the NetAlertX core monitors for **changes between scans**. When a watched value differs from the previous scan, it can trigger notifications.

**How to use them:**

- `watchedValue1`: Always required; primary indicator of status/state
- `watchedValue2–4`: Optional; use for secondary/tertiary state information
- Leave unused ones as `null`

**Example:**

- Device scanner: `watchedValue1 = "online"` or `"offline"`
- Port scanner: `watchedValue1 = "80"` (port number), `watchedValue2 = "open"` (state)
- Service monitor: `watchedValue1 = "200"` (HTTP status), `watchedValue2 = "0.45"` (response time)

### Foreign Key

Use the `ForeignKey` column to link objects to a parent device by MAC address:

```
device_name|192.168.1.100|2023-01-02 15:56:30|online|null|null|null|Found on network|aa:bb:cc:dd:ee:ff
                                                                                              ↑
                                                                                        ForeignKey (MAC)
```

This allows NetAlertX to:

- Display the object on the device details page
- Send notifications when the parent device is involved
- Link events across plugins


### Target columns for config.json

Typically, target columns would be pointing to the `CurrentScan` table, so, e.g. `scanSite` or `scanLastIP`. This mapping is defined in the `config.json` of the given plugin. As of writing this article, the `CurrentScan` table is defined as follows:

```sql
CREATE TABLE CurrentScan (
                                scanMac STRING(50) NOT NULL COLLATE NOCASE,
                                scanLastIP STRING(50) NOT NULL COLLATE NOCASE,
                                scanVendor STRING(250),
                                scanSourcePlugin STRING(10),
                                scanName STRING(250),
                                scanLastQuery STRING(250),
                                scanLastConnection STRING(250),
                                scanSyncHubNode STRING(50),
                                scanSite STRING(250),
                                scanSSID STRING(250),
                                scanVlan STRING(250),
                                scanParentMAC STRING(250),
                                scanParentPort STRING(250),
                                scanType STRING(250),
                                scanCreatesDevice BOOLEAN NOT NULL DEFAULT (1) CHECK (scanCreatesDevice IN (0, 1)),
                                scanNotificationMode STRING(10) NOT NULL DEFAULT ('normal'),
                                scanPresence BOOLEAN NOT NULL DEFAULT (1) CHECK (scanPresence IN (0, 1)),
                                scanFavorite BOOLEAN CHECK (scanFavorite IN (0, 1)),
                                scanStaticIP BOOLEAN CHECK (scanStaticIP IN (0, 1)),
                                scanIsNew BOOLEAN CHECK (scanIsNew IN (0, 1)),
                                scanIsArchived BOOLEAN CHECK (scanIsArchived IN (0, 1))
)
```

As the documentation might become outdated, it's good practice to check the latest definition of the `CurrentScan` table in `server/db/db_upgrade.py`'s `ensure_CurrentScan()` (the version that actually runs) in the code base. `app.sql` bootstraps the schema for every fresh install, but `CurrentScan` is one of the few tables `ensure_CurrentScan()` unconditionally drops and recreates on every startup, so `app.sql`'s copy of it never actually persists.

### Import Behavior Columns

Three optional `CurrentScan` columns — `scanCreatesDevice`, `scanNotificationMode`, `scanPresence` — control whether a row can create a device, whether it counts as a live presence signal, and whether its notifications are suppressed. Only relevant if your plugin maps to `mapped_to_table: "CurrentScan"`; all three default to today's behavior if never mapped. The recommended way to set them is the dedicated `createsDevice`, `notificationMode` and `presence` scan fields. See **[Plugin Import Behavior](PLUGINS_IMPORT_BEHAVIOR.md)** for the full contract — value tables, precedence rules, decision flowcharts, and worked scenarios.

### Dedicated scan fields in `config.json`

A dedicated scan field is declared in `database_column_definitions` by the name of the column it is stored in (`scanName`, `scanPresence`, ...), exactly like `objectPrimaryId` or `watchedValue1`. That one entry does both jobs:

- With `mapped_to_table: "CurrentScan"` it feeds the `CurrentScan` column of the same name - no `mapped_to_column` needed.
- With `"show": true` it shows the value in the Plugin View for the Objects, Events and History tables.

```json
{
  "column": "scanName",
  "css_classes": "col-sm-2",
  "show": true,
  "type": "label",
  "default_value": "",
  "options": [],
  "localized": ["name"],
  "name": [{"language_code": "en_us", "string": "Name"}]
}
```

If the same `CurrentScan` column is also fed by a legacy slot (e.g. `watchedValue1` with `"mapped_to_column": "scanName"`), the dedicated value wins for any row that supplies it (not `null`); otherwise the legacy value is used. When both are supplied and differ, a warning is logged once per plugin and column - remove the legacy `mapped_to_column` entry to resolve it.

**Decision: which value does this column's `CurrentScan` INSERT actually use?**

```mermaid
flowchart TD
    A[CurrentScan target column] --> B{Dedicated ScanFields<br/>field declared for it?}
    B -- no --> L[Legacy value used unchanged<br/>never defaulted]
    B -- yes --> C{Legacy helpVal/watchedValue<br/>slot ALSO declared for it?}
    C -- no, dedicated only --> D{Row supplied the<br/>dedicated value?<br/>value != 'null'}
    D -- yes --> E[Dedicated value used]
    D -- no --> F{scanPresence / scanCreatesDevice /<br/>scanNotificationMode?}
    F -- yes --> G[CurrentScan schema default used]
    F -- no --> H[Literal 'null' reaches the INSERT as-is]
    C -- yes, both declared --> I{Row supplied the<br/>dedicated value?}
    I -- no --> L
    I -- yes --> J{Legacy value also supplied<br/>and differs?}
    J -- yes --> K[Dedicated value wins<br/>+ warning logged once<br/>per plugin and column]
    J -- no --> E
```

The "no legacy slot at all" and "legacy slot also declared" paths deliberately diverge once the dedicated value is unset (`D -- no` vs `I -- no`): a dedicated-only column gets the `CurrentScan` schema default so one unset row doesn't silently drop (see [Plugin Import Behavior](PLUGINS_IMPORT_BEHAVIOR.md)), but a column that also has a legacy mapping falls through to that legacy value completely unchanged, with no defaulting at all - adding a dedicated field alongside an existing legacy mapping must never silently change what that still-legacy-only producer's own rows already did.

### Recommended pattern

| Goal | Plugin config | Where to put the value |
|------|---------------|------------------------|
| Collect data and show it in the Plugin View only (e.g. a port scan, a health check) | No `mapped_to_table`; `show: true` on the columns to display | `objectPrimaryId`, `objectSecondaryId`, `watchedValue1-4`, `extra` |
| Same, and notify when a value changes | As above, plus the `WATCH` setting | `watchedValue1-4` |
| Feed discovered devices into the scan pipeline (`CurrentScan`) | `mapped_to_table: "CurrentScan"`; `objectPrimaryId` mapped to `scanMac` | Dedicated scan fields (`name`, `vendor`, `type`, `presence`, ...) with their `scan*` column declared |
| Feed `CurrentScan` and also show/notify on a value | As above | The dedicated field, plus a watched slot holding the same value if it should drive change detection |

- A dedicated scan field with `"show": true` is displayed even without `mapped_to_table`, so it can also carry extra per-object data for the UI only.
- `helpVal1-4` with `mapped_to_column` still works and stays supported, but is the legacy way to do the mapping.

## Examples

### Valid Data (9 columns, minimal)

```csv
https://example.com|null|2023-01-02 15:56:30|200|null|null|null|null|null
printer-hp-1|192.168.1.50|2023-01-02 15:56:30|online|50%|null|null|Last seen in office|aa:11:22:33:44:55
gateway.local|null|2023-01-02 15:56:30|active|v2.1.5|null|null|Firmware version|null
```

### Valid Data (13 columns, with helpers)

```csv
service-api|192.168.1.100:8080|2023-01-02 15:56:30|200|45ms|true|null|Responding normally|aa:bb:cc:dd:ee:ff|extra1|extra2|extra3|extra4
host-web-1|10.0.0.20|2023-01-02 15:56:30|active|256GB|online|ok|Production server|null|cpu:80|mem:92|disk:45|alerts:0
```

### Valid Data (27 columns, with helpers and the first 14 dedicated scan fields)

```csv
samsung-tv|192.168.1.20|2023-01-02 15:56:30|online|null|null|null|null|aa:bb:cc:dd:ee:ff|null|null|null|null|1|null|null|null|null|null|Samsung|Living room TV|null|null|null|null|null|null
```

The 14 values after the helpers are `presence`, `createsDevice`, `notificationMode`, `site`, `parentMAC`, `parentPort`, `vendor`, `name`, `type`, `ssid`, `vlan`, `lastConnection`, `lastQuery`, `syncHubNode`. A 31-column line appends `favorite`, `staticIP`, `isNew`, `isArchived` after them.

### Invalid Data (Common Errors)

❌ **Missing required column** (only 8 separators instead of 8):
```csv
https://google.com|null|2023-01-02 15:56:30|200|0.7898||null|null
                                                      ↑
                                                  Missing pipe
```

❌ **Missing mandatory watchedValue1** (column 3):
```csv
https://duckduckgo.com|192.168.1.1|2023-01-02 15:56:30|null|0.9898|null|null|Best|null
                                                         ↑
                                          Must not be null
```

❌ **Incomplete optional columns** (has helpVal1 but missing helpVal2–4):
```csv
device|null|2023-01-02 15:56:30|status|null|null|null|null|null|helper1
                                                                    ↑
                                                    Has helper but incomplete
```

✅ **Complete with helpers** (all 4 helpers provided):
```csv
device|null|2023-01-02 15:56:30|status|null|null|null|null|null|h1|h2|h3|h4
```

✅ **Complete without helpers** (9 columns exactly):
```csv
device|null|2023-01-02 15:56:30|status|null|null|null|null|null
```

## De-duplication

The core runs **de-duplication once per hour** on the `Plugins_Objects` table:

- **Duplicate Detection Key:** Combination of `objectPrimaryId`, `objectSecondaryId`, `Plugin` (auto-filled from `unique_prefix`), and `UserData`
- **Resolution:** Oldest duplicate entries are removed, newest are kept
- **Use Case:** Prevents duplicate notifications when the same object is detected multiple times

## DateTime Format

**Required Format:** `YYYY-MM-DD HH:MM:SS`

**Examples:**

- `2023-01-02 15:56:30` ✅
- `2023-1-2 15:56:30` ❌ (missing leading zeros)
- `2023-01-02T15:56:30` ❌ (wrong separator)
- `15:56:30 2023-01-02` ❌ (wrong order)

**Python Helper:**
```python
from datetime import datetime

# Current time in correct format
now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
# Output: "2023-01-02 15:56:30"
```

**Bash Helper:**
```bash
# Current time in correct format
date '+%Y-%m-%d %H:%M:%S'
# Output: 2023-01-02 15:56:30
```

## Validation Checklist

Before writing your plugin's `script.py`, ensure:

- [ ] **9, 13, 27 or 31 columns** in each output line (8, 12, 26 or 30 pipe separators)
- [ ] **Mandatory columns filled:**
  - Column 0: `objectPrimaryId` (not null)
  - Column 2: `DateTime` in `YYYY-MM-DD HH:MM:SS` format
  - Column 3: `watchedValue1` (not null)
- [ ] **Null values as literal string** `null` (not empty string or special chars)
- [ ] **No extra pipes or misaligned columns**
- [ ] **If using optional helpers** (columns 9–12), all 4 must be present
- [ ] **If using dedicated scan fields** (columns 13–30), `Plugin_Object.write()` emits all 18 (`null` for the ones you don't have); a hand-written line must carry either the first 14 (27 columns) or all 18 (31 columns)
- [ ] **File written to** `/tmp/log/plugins/last_result.<PREFIX>.log`
- [ ] **One record per line** (newline-delimited)
- [ ] **No header row** (data only)

## Debugging

**View raw plugin output:**
```bash
cat /tmp/log/plugins/last_result.YOURPREFIX.log
```

**Check line count:**
```bash
wc -l /tmp/log/plugins/last_result.YOURPREFIX.log
```

**Validate column count (should be 8, 12, 26 or 30 pipes per line):**
```bash
cat /tmp/log/plugins/last_result.YOURPREFIX.log | awk -F'|' '{print NF}' | sort | uniq
# Output: 9 (minimal), 13 (with helpers), 27 (with helpers and scan fields) or 31 (also with the creation-time flags)
```

**Check core processing in logs:**
```bash
tail -f /tmp/log/app.log | grep -i "YOURPREFIX\|Plugins_Objects"
```

## See Also

- [Plugin Import Behavior](PLUGINS_IMPORT_BEHAVIOR.md) - `scanCreatesDevice`/`scanNotificationMode`/`scanPresence`, for plugins mapping to `CurrentScan`
- [Plugin Settings System](PLUGINS_DEV_SETTINGS.md) - How to accept user input
- [Data Sources](PLUGINS_DEV_DATASOURCES.md) - Different data source types
- [Debugging Plugins](DEBUG_PLUGINS.md) - Troubleshooting plugin issues
