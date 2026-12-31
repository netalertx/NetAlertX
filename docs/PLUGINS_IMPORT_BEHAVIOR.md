# Plugin Import Behavior

Three optional `CurrentScan` columns, all independent of each other, control what happens once a row your plugin reports reaches the `CurrentScan` table: whether it can create a device, whether it counts as a live presence signal, and whether its notifications are suppressed. This only matters if your plugin maps to `mapped_to_table: "CurrentScan"` — see the [Data contract](PLUGINS_DEV_DATA_CONTRACT.md) for the base column spec these three sit alongside.

| Column | Type | Default | Meaning |
|---|---|---|---|
| `scanCreatesDevice` | boolean | `1` | Whether this row can originate a *new* `Devices` entry. `0` lets an enrich-only plugin (e.g. a hostname resolver) update an already-existing device's fields without ever being able to create one. |
| `scanNotificationMode` | text (`normal` \| `quiet`) | `normal` | Whether this row's notifications are suppressed. `quiet` always suppresses the outbound email/push; whether the `Events` row itself still gets written depends on the event. **Live** (per-cycle aggregate, reclassifying a row changes future events): `New Device`, `Connected`, `Down Reconnected`, `IP Changed` — audit trail always written. `New Device` isn't gated on `scanPresence = 1` like the other three (see flowcharts below). **Frozen** (`devAlertDown`/`devAlertEvents` seeded at device creation, reclassifying later has no retroactive effect): `Device Down`, `Disconnected` — not symmetric. `Disconnected` always writes its `Events` row (`evePendingAlertEmail = 0` when quiet). `Device Down` writes **no row at all** when `devAlertDown = 0`. |
| `scanPresence` | boolean | `1` | Whether this row asserts the device is *currently online*. `0` means "identity/inventory data, no presence claim" — not "offline". A reservation, a lease record, or a static IPAM entry are typical `0` cases. |

**Setting them from a plugin.** The recommended way is the dedicated scan fields `createsDevice`, `notificationMode` and `presence` (see [Dedicated Scan Fields](PLUGINS_DEV_DATA_CONTRACT.md#dedicated-scan-fields-1330)): pass them in `ScanFields(...)` and declare `scanCreatesDevice` / `scanNotificationMode` / `scanPresence` in `database_column_definitions`; no `mapped_to_column` is needed, and `True`/`False` are written as `1`/`0`. A row that leaves one of them unset (`null`) gets the default from the table above, so a plugin can set `presence` for only some rows without losing the others. Mapping a `helpVal`/`watchedValue` slot with `mapped_to_column` still works and is the legacy way; if both feed the same column, the dedicated value wins for the rows that supply it.

**Creation-time flags.** The dedicated scan fields `favorite`, `staticIP`, `isNew` and `isArchived` work alongside these columns but are independent of them: they seed the new `Devices` row only when the device is first created, and `null` means "use the matching `NEWDEV_*` setting". They never gate the `New Device` event, which is always recorded; `notificationMode` controls only whether it is sent as a notification. See [Dedicated Scan Fields](PLUGINS_DEV_DATA_CONTRACT.md#dedicated-scan-fields-1330).

**This defaulting only applies when the column has no legacy mapping at all.** If a legacy `mapped_to_column` entry is *also* declared for the same column - e.g. mid-migration, before the plugin's script is updated to actually populate the dedicated field - an unset row falls through to the legacy value exactly as it would without any dedicated field present. This is deliberate: simply adding a dedicated `database_column_definitions` entry alongside an existing legacy mapping must not silently change that still-legacy-only producer's own behavior. What "falls through unchanged" means differs per column, matching each one's own constraint (see the missing-vs-invalid table below): for `scanPresence`/`scanCreatesDevice`, an empty/`"null"` legacy value fails the `CHECK` and that row is dropped from `CurrentScan` entirely, exactly as it always has been for a legacy-only plugin. `scanNotificationMode` has no `CHECK` at all, so there's no row to drop either way - an unset legacy value there is stored as the literal text `"null"`/`""` rather than `"normal"`, which is functionally identical (every consumer only ever compares against the literal string `'quiet'`), just a cosmetic difference in what's stored.

**Missing vs. invalid values — these behave differently, not interchangeably:**

| Column | Column never mapped (missing) | Mapped but sent an unexpected value (invalid) |
|---|---|---|
| `scanCreatesDevice` | `1` (schema `DEFAULT`) | `CHECK (scanCreatesDevice IN (0, 1))` — anything else fails the `INSERT` outright, it does not silently fall back to `1` |
| `scanNotificationMode` | `normal` (schema `DEFAULT`) | No `CHECK` constraint — any string other than the literal `'quiet'` is treated as `normal`, since the SQL only special-cases that exact value |
| `scanPresence` | `1` (schema `DEFAULT`) | `CHECK (scanPresence IN (0, 1))` — same as `scanCreatesDevice`, invalid values fail the `INSERT`, they don't default |

**Multiple plugins reporting the same MAC in the same scan cycle** (the normal case, not an edge case — see the `scan-pipeline` skill) resolve per column, not uniformly: `scanCreatesDevice` and `scanPresence` are most-permissive-wins (any row saying `1` wins), while `scanNotificationMode` is most-*restrictive*-wins (any row saying `quiet` suppresses the notification, even if a sibling row says `normal`) — erring toward under-notifying rather than spamming.

**Combination matrix** — not every combination is meaningful for every plugin; pick the one that matches what your plugin actually knows:

| `scanCreatesDevice` | `scanPresence` | Meaning |
|---|---|---|
| 1 | 1 | Normal discovery (the default) |
| 1 | 0 | Inventory/identity import — create the device, but don't claim it's online right now |
| 0 | 1 | Presence-confirming enrichment — never originate a device, but assert presence for one that exists |
| 0 | 0 | Silent enrichment — never originate a device, no presence claim either |

`scanNotificationMode` is orthogonal to both of the above and can be combined with any row in the table (e.g. inventory import + quiet, for a fully silent bulk import of known-offline devices).

**Decision: does this row create a device?**

```mermaid
flowchart TD
    A[Row reaches CurrentScan] --> B{scanMac blank or<br/>null-equivalent?}
    B -- yes --> Z[Never creates a device]
    B -- no --> C{Any row this cycle for this<br/>MAC has scanCreatesDevice = 1?}
    C -- no, all say 0 --> Y[No device created<br/>enrich-only]
    C -- yes, at least one --> D{Devices row already<br/>exists for this MAC?}
    D -- yes --> E[No-op - existing device untouched<br/>by this check]
    D -- no --> F[New Devices row created<br/>+ New Device event]
```

**Decision: is this event's notification suppressed?**

```mermaid
flowchart TD
    A[Event about to fire] --> B{Fired from a row that exists in<br/>CurrentScan this cycle? New Device /<br/>Connected / Down Reconnected / IP Changed}
    B -- yes --> C{Live aggregate: any CurrentScan row<br/>for this MAC says<br/>scanNotificationMode = quiet?}
    C -- yes --> S[Suppressed<br/>evePendingAlertEmail = 0]
    C -- no --> N[Notified<br/>evePendingAlertEmail = 1]
    B -- no, fired from row ABSENCE<br/>Device Down / Disconnected --> D{Frozen device setting:<br/>devAlertDown / devAlertEvents,<br/>seeded at creation time}
    D -- off --> S
    D -- on --> N
```

**Decision: does this row count as a live presence sighting?**

```mermaid
flowchart TD
    A[Row reaches CurrentScan this cycle] --> B{scanPresence = 1?}
    B -- yes --> C[Counts as a live sighting:<br/>devPresentLastScan = 1,<br/>Connected/Down Reconnected event fires,<br/>Sessions marked still-connected]
    B -- no, scanPresence = 0 --> D[Abstains - NOT an offline claim.<br/>This row alone proves nothing either way.]
    D --> E{Any OTHER row this cycle for the<br/>same MAC says scanPresence = 1?<br/>another plugin, or a NIC child<br/>per devReqNicsOnline}
    E -- yes --> C
    E -- no --> F[devPresentLastScan = 0.<br/>No Connected event this cycle;<br/>Device Down/Disconnected can fire.]
```

`devForceStatus`, when set on the device, overrides this whole decision unconditionally and is checked last - a manual override always wins regardless of what any row reports this cycle.

**Worked scenarios:**

| Scenario | `scanCreatesDevice` | `scanPresence` | `scanNotificationMode` | `scanMac` | Outcome |
|---|---|---|---|---|---|
| Normal discovery (default plugin behavior) | `1` (default) | `1` (default) | `normal` (default) | real MAC | Device created if new, notified normally, presence tracked live. |
| Enrich-only plugin (e.g. a hostname resolver) | `0` | `1` (default) | `normal` (default) | real MAC | Never originates a device; still updates an existing device's fields via `FIELD_SPECS`. If another plugin reports the same MAC with `scanCreatesDevice = 1`, the device still gets created (most-permissive-wins) — this plugin's `0` doesn't block it. |
| Bulk inventory import of known-offline devices | `1` | `0` | `quiet` | real MAC | Creates devices without claiming they're online, and without a wave of "New Device" notifications for a large batch import. |
| Presence-confirming enrichment (e.g. a DHCP lease scanner) | `0` | `1` | `normal` | real MAC | Confirms an *existing* device is online without ever being the plugin that creates it. |
| Row with no usable device identity (e.g. an object with no routable MAC available) | `0` | irrelevant | irrelevant | blank / null-equivalent | Never creates a device — but not for symmetric reasons. The blank-MAC guard blocks the whole aggregated group by its shared `scanMac` value, regardless of any individual row's `scanCreatesDevice` (even a stray `1` from an unrelated plugin sharing the same blank `scanMac` can't override it). Setting `scanCreatesDevice = 0` here is still correct practice, but on its own is only this row's vote — most-permissive-wins means a sibling row for the same `scanMac` asserting `1` would still win. The blank-MAC guard is what actually guarantees safety regardless of what other contributors do. |
