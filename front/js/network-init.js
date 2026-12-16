// network-init.js
// Main initialization and data loading logic for network topology

// Global variables needed by other modules
var networkDeviceTypes = "";
var showArchived = false;
var showOffline = false;
var showClientNodes = true;

/**
 * For every device MAC, whether its own subtree (via devParentMAC) contains
 * at least one infrastructure-classified device (devIsNetworkNodeDynamic).
 * Used by the "Show client nodes" filter to keep a non-infrastructure device
 * visible when it's bridging to real infrastructure further down, rather
 * than hiding it and disconnecting that infrastructure from the root.
 * @param {Array} devices - Full device list (flat, devParentMAC-linked).
 * @returns {Map<string, boolean>} devMac (lowercased) -> has an infra descendant.
 */
function computeHasInfraDescendant(devices) {
  const childrenIndex = buildChildrenIndex(devices);
  const hasInfraDescendant = new Map();

  // onPath tracks ancestors currently being resolved on this specific walk
  // (not the same thing as hasInfraDescendant, which only gets a node
  // once ALL its children are done) - a cycle in devParentMAC (e.g. two
  // devices each configured as the other's parent; network-tree.js's own
  // getChildren() has a separate cycle guard for this exact, real
  // possibility) would otherwise revisit a node that's still mid-
  // resolution, before it's ever memoized, recursing until the JS engine
  // throws. Treating the back-edge as "no further information" breaks the
  // cycle deterministically without crashing, and never fires on a valid
  // (acyclic) tree, since no child there is ever its own ancestor.
  function walk(mac, onPath) {
    if (hasInfraDescendant.has(mac)) return hasInfraDescendant.get(mac);
    if (onPath.has(mac)) return false;
    onPath.add(mac);
    const children = childrenIndex.get(mac) || [];
    let result = false;
    for (const child of children) {
      const childMac = (child.devMac || "").toLowerCase();
      if (parseInt(child.devIsNetworkNodeDynamic) === 1 || walk(childMac, onPath)) {
        result = true;
      }
    }
    onPath.delete(mac);
    hasInfraDescendant.set(mac, result);
    return result;
  }

  devices.forEach(d => walk((d.devMac || "").toLowerCase(), new Set()));
  return hasInfraDescendant;
}

/**
 * Whether `device` is a plain client: not itself infrastructure-classified,
 * and with no infrastructure device anywhere in its own subtree.
 * @param {Object} device
 * @param {Map<string, boolean>} hasInfraDescendant - From computeHasInfraDescendant().
 * @returns {boolean}
 */
function isClientDevice(device, hasInfraDescendant) {
  const mac = (device.devMac || '').toLowerCase();
  const isInfra = parseInt(device.devIsNetworkNodeDynamic) === 1;
  return !isInfra && !hasInfraDescendant.get(mac);
}

/**
 * Whether `device` is currently hidden specifically because showClientNodes
 * is off - shared by all three filter-bar counts so a device already
 * invisible for this reason doesn't inflate a different toggle's count.
 * @param {Object} device
 * @param {Map<string, boolean>} hasInfraDescendant - From computeHasInfraDescendant().
 * @param {boolean} showClientNodes - Current state of the Show clients toggle.
 * @returns {boolean}
 */
function isHiddenByClientFilter(device, hasInfraDescendant, showClientNodes) {
  return !showClientNodes && isClientDevice(device, hasInfraDescendant);
}

/**
 * Count of devices that would disappear from the current view if
 * showClientNodes were turned off right now - excludes devices already
 * hidden because showArchived/showOffline are off, so the number reflects
 * this toggle's real effect on the current view rather than a static
 * total count of every client device in the network (unlike
 * archivedCount/offlineCount, which are always full-dataset totals).
 * @param {Array} devices - Full device list.
 * @param {Map<string, boolean>} hasInfraDescendant - From computeHasInfraDescendant().
 * @param {boolean} showArchived - Current state of the Show archived toggle.
 * @param {boolean} showOffline - Current state of the Show offline toggle.
 * @returns {number} Count of currently-visible, non-infrastructure devices.
 */
function countVisibleClientNodes(devices, hasInfraDescendant, showArchived, showOffline) {
  let count = 0;
  devices.forEach(device => {
    const mac = (device.devMac || '').toLowerCase();
    if (mac === 'internet') return;
    if (!showArchived && parseInt(device.devIsArchived) === 1) return;
    if (!showOffline && parseInt(device.devPresentLastScan) === 0) return;
    if (isClientDevice(device, hasInfraDescendant)) count++;
  });
  return count;
}

/**
 * Counts of archived and offline-and-not-archived devices currently in
 * view - each excludes a device already hidden because showClientNodes is
 * off, mirroring countVisibleClientNodes()'s reasoning in the other
 * direction: a device invisible for one toggle's reason shouldn't inflate
 * a different toggle's count. Deliberately does NOT also gate the
 * existing archived-vs-offline cross-exclusion on showArchived's current
 * state - that disambiguation predates this toggle and is out of scope
 * here; changing it would alter behavior for users who never touch
 * showClientNodes at all.
 * @param {Array} devices - Full device list.
 * @param {Map<string, boolean>} hasInfraDescendant - From computeHasInfraDescendant().
 * @param {boolean} showClientNodes - Current state of the Show clients toggle.
 * @returns {{archivedCount: number, offlineCount: number}}
 */
function countVisibleArchivedAndOfflineDevices(devices, hasInfraDescendant, showClientNodes) {
  let archivedCount = 0;
  let offlineCount = 0;
  devices.forEach(device => {
    const mac = (device.devMac || '').toLowerCase();
    if (mac === 'internet') return;
    if (isHiddenByClientFilter(device, hasInfraDescendant, showClientNodes)) return;
    if (parseInt(device.devIsArchived) === 1) archivedCount++;
    if (parseInt(device.devPresentLastScan) === 0 && parseInt(device.devIsArchived) === 0) offlineCount++;
  });
  return { archivedCount, offlineCount };
}

/**
 * Initialize network topology on page load
 * Fetches all devices and sets up the tree visualization
 */
function initNetworkTopology() {
  networkDeviceTypes = getSetting("NETWORK_DEVICE_TYPES").replace("[", "").replace("]", "");
  showArchived = getCache(CACHE_KEYS.SHOW_ARCHIVED) === "true";
  showOffline = getCache(CACHE_KEYS.SHOW_OFFLINE) === "true";
  // Defaults to true (show everyone, today's existing behavior) when never
  // cached - unlike showArchived/showOffline, which default to false/off,
  // this toggle's default-on state means a plain `=== "true"` check (which
  // treats an empty/never-set cache the same as an explicit "false") would
  // wrongly apply the restrictive filter for every user who's never
  // touched this checkbox. Only an explicit "false" turns it off.
  const cachedShowClientNodes = getCache(CACHE_KEYS.SHOW_CLIENT_NODES);
  showClientNodes = cachedShowClientNodes !== "false";

  console.log('showArchived:', showArchived);
  console.log('showOffline:', showOffline);
  console.log('showClientNodes:', showClientNodes);

  // Always get all devices
  const rawSql = `
    SELECT *,
      LOWER(devMac) AS devMac,
      LOWER(devParentMAC) AS devParentMAC,
      CASE
        WHEN devPresentLastScan = 1 THEN 'On-line'
        WHEN devIsSleeping = 1 THEN 'Sleeping'
        WHEN devAlertDown != 0 AND devPresentLastScan = 0 THEN 'Down'
        ELSE 'Off-line'
      END AS devStatus,
      CASE
        WHEN devType IN (${networkDeviceTypes}) THEN 1
        ELSE 0
      END AS devIsNetworkNodeDynamic
    FROM DevicesView a
  `;


  const { token: apiToken, apiBase, authHeader } = getAuthContext();

  // Verify token is available before making API call
  if (!apiToken || apiToken.trim() === '') {
    console.error("API_TOKEN not available. Settings may not be loaded yet. Retrying in 500ms...");
    // Retry after a short delay to allow settings to load
    setTimeout(() => {
      initNetworkTopology();
    }, 500);
    return;
  }

  const url = `${apiBase}/dbquery/read`;

  $.ajax({
    url,
    method: "POST",
    headers: { ...authHeader, "Content-Type": "application/json" },
    data: JSON.stringify({ rawSql: btoa(unescape(encodeURIComponent(rawSql))) }),
    contentType: "application/json",
    success: function(data) {
      console.log(data);

      const allDevices = data.results || [];

      console.log(allDevices);

      if (!allDevices || allDevices.length === 0) {
        showModalOK(getString('Gen_Warning'), getString('Network_NoDevices'));
        return;
      }

      // Subtree-aware: a non-infrastructure device still passes if something
      // infrastructure-classified hangs off it further down, so hiding it
      // doesn't disconnect that infrastructure from the root. A structural
      // property of the topology, so computed unconditionally rather than
      // gated on showClientNodes - needed by all three counts below and
      // by the filter predicate further down, computed once and reused.
      const hasInfraDescendant = computeHasInfraDescendant(allDevices);

      // Count totals for UI. Each count means "how many additional devices
      // would appear if I turned ON only this one toggle, given the other
      // two's current state" - not a static total - so a device already
      // hidden by a different active filter doesn't inflate a count whose
      // own toggle wouldn't actually reveal it. The page does a full
      // reload on every toggle change, so these naturally recompute fresh
      // against this load's current toggle state each time.
      const { archivedCount, offlineCount } = countVisibleArchivedAndOfflineDevices(allDevices, hasInfraDescendant, showClientNodes);

      if(archivedCount > 0)
      {
        $('#showArchivedNumber').text(`(${archivedCount})`);
      }

      if(offlineCount > 0)
      {
        $('#showOfflineNumber').text(`(${offlineCount})`);
      }

      const clientCount = countVisibleClientNodes(allDevices, hasInfraDescendant, showArchived, showOffline);

      if(clientCount > 0)
      {
        $('#showClientNodesNumber').text(`(${clientCount})`);
      }

      // Now apply UI filter based on toggles (always keep root)
      const filteredDevices = allDevices.filter(device => {
        const isRoot = (device.devMac || '').toLowerCase() === 'internet';

        if (isRoot) return true;
        if (!showArchived && parseInt(device.devIsArchived) === 1) return false;
        if (!showOffline && parseInt(device.devPresentLastScan) === 0) return false;
        if (!showClientNodes) {
          const mac = (device.devMac || '').toLowerCase();
          const isInfra = parseInt(device.devIsNetworkNodeDynamic) === 1;
          if (!isInfra && !hasInfraDescendant.get(mac)) return false;
        }
        return true;
      });

      // Sort filtered devices
      const orderTopologyBy = createArray(getSetting("UI_TOPOLOGY_ORDER"));
      const devicesSorted = filteredDevices.sort((a, b) => {
        const parsePort = (port) => {
          const parsed = parseInt(port, 10);
          return isNaN(parsed) ? Infinity : parsed;
        };

        switch (orderTopologyBy[0]) {
          case "Name":
            // ensuring string
            const nameA = (a.devName ?? "").toString();
            const nameB = (b.devName ?? "").toString();
            const nameCompare = nameA.localeCompare(nameB);
            return nameCompare !== 0
              ? nameCompare
              : parsePort(a.devParentPort) - parsePort(b.devParentPort);

          case "Port":
            return parsePort(a.devParentPort) - parsePort(b.devParentPort);

          default:
            return a.rowid - b.rowid;
        }
      });

      setCache(CACHE_KEYS.DEVICES_TOPOLOGY, JSON.stringify(devicesSorted));
      deviceListGlobal = devicesSorted;

      // Render filtered result
      initTree(getHierarchy());
      loadNetworkNodes();
      attachTreeEvents();
    },
    error: function(xhr, status, error) {
      console.error("Error loading topology data:", status, error);
      if (xhr.status === 401) {
        console.error("Authorization failed! API_TOKEN may be invalid. Check that API_TOKEN setting is correct and not empty.");
        showMessage("Authorization Failed: API_TOKEN setting may be invalid or not loaded. Please refresh the page.");
      }
    }
  });
}

// Initialize on page load
$(document).ready(function () {
  // show spinning icon
  showSpinner();

  // Start loading the network topology
  initNetworkTopology();
});
