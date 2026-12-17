// Standalone VM regression for the "Show client nodes" topology filter -
// see network-init.js's computeHasInfraDescendant() and friends. No
// browser/Playwright needed: all of these are pure data transforms over
// the already-fetched device list.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const initSource = fs.readFileSync(path.resolve(__dirname, '../../front/js/network-init.js'), 'utf8');

/** Extract a top-level `function name(...) { ... }` from `source` by brace matching. */
function extractFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `${name} not found`);
  let depth = 0;
  for (let i = source.indexOf('{', start); i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`unterminated function ${name}`);
}

/** Load the real computeHasInfraDescendant()/isClientDevice()/
 * isHiddenByClientFilter()/countVisibleClientNodes()/
 * countVisibleArchivedAndOfflineDevices() into a VM context. */
function createContext() {
  const context = { console };
  vm.createContext(context);
  vm.runInContext(extractFunction(initSource, 'computeHasInfraDescendant'), context);
  vm.runInContext(extractFunction(initSource, 'isClientDevice'), context);
  vm.runInContext(extractFunction(initSource, 'isHiddenByClientFilter'), context);
  vm.runInContext(extractFunction(initSource, 'countVisibleClientNodes'), context);
  vm.runInContext(extractFunction(initSource, 'countVisibleArchivedAndOfflineDevices'), context);
  return context;
}

const ctx = createContext();

function device(mac, parentMac, isInfra, extra = {}) {
  return { devMac: mac, devParentMAC: parentMac, devIsNetworkNodeDynamic: isInfra ? 1 : 0, ...extra };
}

// hasInfraDescendant means "descendant", not "self or descendant" - an
// infra device whose only child is a plain leaf has no infra descendant
// of its own; the filter checks devIsNetworkNodeDynamic separately for
// "is this device itself infra."
{
  const devices = [
    device('aa:aa:aa:aa:aa:01', '', true),           // root infra device, no infra children
    device('aa:aa:aa:aa:aa:02', 'aa:aa:aa:aa:aa:01', false), // plain client, no children
  ];
  const result = ctx.computeHasInfraDescendant(devices);
  assert.equal(result.get('aa:aa:aa:aa:aa:02'), false, 'leaf client with no children must be false');
  assert.equal(result.get('aa:aa:aa:aa:aa:01'), false, 'infra device with only a plain-client child has no infra descendant of its own');
}

// Client-typed device that has an infra-classified child two levels down -> true.
{
  const devices = [
    device('bb:bb:bb:bb:bb:01', '', false),                        // non-infra bridging device
    device('bb:bb:bb:bb:bb:02', 'bb:bb:bb:bb:bb:01', true),        // infra switch plugged into it
    device('bb:bb:bb:bb:bb:03', 'bb:bb:bb:bb:bb:02', false),       // plain client off the switch
  ];
  const result = ctx.computeHasInfraDescendant(devices);
  assert.equal(result.get('bb:bb:bb:bb:bb:01'), true, 'bridging device must report true - infra two levels down');
  assert.equal(result.get('bb:bb:bb:bb:bb:02'), false, 'the infra switch itself has no infra descendant of its own');
  assert.equal(result.get('bb:bb:bb:bb:bb:03'), false, 'leaf client under the infra switch has no descendant at all');
}

// Memoization correctness: a device with two siblings sharing a common infra
// descendant further down must not double-count or diverge per branch.
{
  const devices = [
    device('cc:cc:cc:cc:cc:01', '', false),
    device('cc:cc:cc:cc:cc:02', 'cc:cc:cc:cc:cc:01', false),
    device('cc:cc:cc:cc:cc:03', 'cc:cc:cc:cc:cc:01', false),
    device('cc:cc:cc:cc:cc:04', 'cc:cc:cc:cc:cc:02', true),
  ];
  const result = ctx.computeHasInfraDescendant(devices);
  assert.equal(result.get('cc:cc:cc:cc:cc:01'), true);
  assert.equal(result.get('cc:cc:cc:cc:cc:02'), true, 'branch with the infra descendant');
  assert.equal(result.get('cc:cc:cc:cc:cc:03'), false, 'sibling branch with no infra descendant of its own');
}

/** Re-implements network-init.js's filter predicate against a fake toggle
 * state, mirroring the real composed condition exactly (see
 * initNetworkTopology()'s filteredDevices.filter() in network-init.js) -
 * there is no page/DOM to drive here, so this exercises the same logic
 * shape directly rather than loading the whole init function. showClientNodes
 * defaults to true (show everyone) - checked, not unchecked, is the
 * "preserve today's behavior" state, the inverse of showArchived/showOffline. */
function applyFilters(devices, { showArchived, showOffline, showClientNodes }) {
  const hasInfraDescendant = showClientNodes ? null : ctx.computeHasInfraDescendant(devices);
  return devices.filter(d => {
    const mac = (d.devMac || '').toLowerCase();
    if (mac === 'internet') return true;
    if (!showArchived && parseInt(d.devIsArchived) === 1) return false;
    if (!showOffline && parseInt(d.devPresentLastScan) === 0) return false;
    if (!showClientNodes) {
      const isInfra = parseInt(d.devIsNetworkNodeDynamic) === 1;
      if (!isInfra && !hasInfraDescendant.get(mac)) return false;
    }
    return true;
  });
}

// Composed filter: infra node, plain client (hidden), client with infra
// child (kept, since hiding it would disconnect the infra device below it).
{
  const devices = [
    device('dd:dd:dd:dd:dd:01', '', true),                   // infra
    device('dd:dd:dd:dd:dd:02', 'dd:dd:dd:dd:dd:01', false), // plain client, hidden
    device('dd:dd:dd:dd:dd:03', 'dd:dd:dd:dd:dd:01', false), // bridging client, kept
    device('dd:dd:dd:dd:dd:04', 'dd:dd:dd:dd:dd:03', true),  // infra under the bridge
  ];
  const visible = new Set(applyFilters(devices, { showArchived: false, showOffline: false, showClientNodes: false })
    .map(d => d.devMac));
  assert.ok(visible.has('dd:dd:dd:dd:dd:01'), 'infra node stays visible');
  assert.ok(!visible.has('dd:dd:dd:dd:dd:02'), 'plain client with no infra descendant is hidden');
  assert.ok(visible.has('dd:dd:dd:dd:dd:03'), 'bridging client with an infra descendant stays visible');
  assert.ok(visible.has('dd:dd:dd:dd:dd:04'), 'infra device itself stays visible regardless of ancestry');
}

// Backward compat: showClientNodes on (the default) must be a no-op on top
// of the existing showArchived/showOffline behavior - byte-identical device set.
{
  const devices = [
    device('ee:ee:ee:ee:ee:01', '', true),
    device('ee:ee:ee:ee:ee:02', 'ee:ee:ee:ee:ee:01', false),
  ];
  const withoutToggle = applyFilters(devices, { showArchived: true, showOffline: true, showClientNodes: true });
  assert.deepEqual(withoutToggle.map(d => d.devMac), devices.map(d => d.devMac),
    'showClientNodes=true (default) must not alter today\'s showArchived/showOffline-only filtering');
}

// countVisibleClientNodes(): excludes archived/offline clients when the
// corresponding toggle is off, matching the actual filter's own gating -
// "how many would disappear right now", not a static total.
{
  const devices = [
    device('ff:ff:ff:ff:ff:01', '', true),                                          // infra
    device('ff:ff:ff:ff:ff:02', 'ff:ff:ff:ff:ff:01', false),                         // plain client, visible
    device('ff:ff:ff:ff:ff:03', 'ff:ff:ff:ff:ff:01', false, { devIsArchived: 1 }),    // archived client, hidden by showArchived=false
    device('ff:ff:ff:ff:ff:04', 'ff:ff:ff:ff:ff:01', false, { devPresentLastScan: 0 }), // offline client, hidden by showOffline=false
  ];
  const hasInfraDescendant = ctx.computeHasInfraDescendant(devices);

  const countWithBothOff = ctx.countVisibleClientNodes(devices, hasInfraDescendant, false, false);
  assert.equal(countWithBothOff, 1, 'archived and offline clients excluded when their toggles are off');

  const countWithArchivedOn = ctx.countVisibleClientNodes(devices, hasInfraDescendant, true, false);
  assert.equal(countWithArchivedOn, 2, 'archived client now counted once showArchived is on');

  const countWithBothOn = ctx.countVisibleClientNodes(devices, hasInfraDescendant, true, true);
  assert.equal(countWithBothOn, 3, 'all three non-infra devices counted once both toggles are on');
}

// The root Internet node must never be counted as a client.
{
  const devices = [device('internet', '', false), device('aa:bb:cc:dd:ee:01', 'internet', false)];
  const hasInfraDescendant = ctx.computeHasInfraDescendant(devices);
  assert.equal(ctx.countVisibleClientNodes(devices, hasInfraDescendant, true, true), 1, 'root excluded, only the one real client counted');
}

// countVisibleArchivedAndOfflineDevices(): a plain client that's also
// archived/offline must not be counted toward either total once
// showClientNodes is off - it's already hidden for an unrelated reason,
// so checking "Show archived"/"Show offline" wouldn't actually reveal it.
// An infra device (or one with an infra descendant) always counts
// regardless of showClientNodes, since it's never hidden by that toggle.
{
  const devices = [
    device('gg:gg:gg:gg:gg:01', '', true, { devIsArchived: 1 }),                      // infra, archived - always counts
    device('gg:gg:gg:gg:gg:02', 'gg:gg:gg:gg:gg:01', false, { devIsArchived: 1 }),     // plain client, archived
    device('gg:gg:gg:gg:gg:03', 'gg:gg:gg:gg:gg:01', false, { devPresentLastScan: 0, devIsArchived: 0 }), // plain client, offline
  ];
  const hasInfraDescendant = ctx.computeHasInfraDescendant(devices);

  const withClientsOff = ctx.countVisibleArchivedAndOfflineDevices(devices, hasInfraDescendant, false);
  assert.equal(withClientsOff.archivedCount, 1, 'the archived plain client is hidden by showClientNodes=false, only the infra device counts');
  assert.equal(withClientsOff.offlineCount, 0, 'the offline plain client is hidden by showClientNodes=false');

  const withClientsOn = ctx.countVisibleArchivedAndOfflineDevices(devices, hasInfraDescendant, true);
  assert.equal(withClientsOn.archivedCount, 2, 'both archived devices count once showClientNodes is on');
  assert.equal(withClientsOn.offlineCount, 1, 'the offline plain client counts once showClientNodes is on');
}

// computeHasInfraDescendant() must not hang/crash on a cycle in
// devParentMAC (e.g. two devices each configured as the other's parent) -
// malformed data network-tree.js's own getChildren() already has a
// separate cycle guard for, confirming this is a real, known-possible
// shape, not a hypothetical. Memoization alone doesn't prevent this: a
// node only gets memoized AFTER its children finish resolving, so a
// cycle revisits a node that's still mid-resolution, before it's ever in
// the memo - recursing until the JS engine throws RangeError (stack
// overflow), not a clean/handled failure.
{
  const devices = [
    device('hh:hh:hh:hh:hh:01', 'hh:hh:hh:hh:hh:02', false), // parent is :02
    device('hh:hh:hh:hh:hh:02', 'hh:hh:hh:hh:hh:01', false), // parent is :01 - cycle
  ];
  assert.doesNotThrow(() => ctx.computeHasInfraDescendant(devices), 'a 2-node parent cycle must not hang or stack-overflow');
}

// A cycle in one part of the tree must not corrupt results for an
// unaffected device elsewhere, and a device archived/offline (still
// present in the full device list passed in - filtering happens later,
// in the caller) must resolve the same as any other non-infra device.
{
  const devices = [
    device('ii:ii:ii:ii:ii:01', 'ii:ii:ii:ii:ii:02', false), // cyclic pair
    device('ii:ii:ii:ii:ii:02', 'ii:ii:ii:ii:ii:01', false), // cyclic pair
    device('ii:ii:ii:ii:ii:03', '', true),                                              // unrelated infra root
    device('ii:ii:ii:ii:ii:04', 'ii:ii:ii:ii:ii:03', false, { devIsArchived: 1 }),       // unrelated, archived client
  ];
  const result = ctx.computeHasInfraDescendant(devices);
  assert.equal(result.get('ii:ii:ii:ii:ii:04'), false, 'archived device elsewhere in the tree resolves normally, unaffected by the cycle');
  assert.equal(result.get('ii:ii:ii:ii:ii:03'), false, 'unrelated infra root (no infra descendant of its own) resolves normally, unaffected by the cycle');
}

// A 3-node cycle (A -> B -> C -> A) must also terminate, not just the
// simplest 2-node case.
{
  const devices = [
    device('jj:jj:jj:jj:jj:01', 'jj:jj:jj:jj:jj:03', false),
    device('jj:jj:jj:jj:jj:02', 'jj:jj:jj:jj:jj:01', false),
    device('jj:jj:jj:jj:jj:03', 'jj:jj:jj:jj:jj:02', false),
  ];
  assert.doesNotThrow(() => ctx.computeHasInfraDescendant(devices), 'a 3-node cycle must not hang or stack-overflow');
}

// Real bug, caught in review: a two-member cycle that DOES reach real
// infrastructure (through one member's other, non-cyclic child) must
// resolve the SAME way for both cycle members, regardless of which one
// the device list happens to list first. A DFS-with-active-path-cycle-
// detection approach is order-dependent here - whichever member is
// visited first finishes its own cycle-back-edge check (returning false
// for "no further information yet") before the other member has had a
// chance to reach the real infrastructure, caching a wrong, order-
// dependent false for whichever one loses the race. A(parent B) and
// B(parent A) are both non-infra and mutually cyclic; C(parent A) is
// infra - so both A and B must resolve true (B reaches C through A),
// independent of array order.
{
  const kk01 = device('kk:kk:kk:kk:kk:01', 'kk:kk:kk:kk:kk:02', false); // A, parent B
  const kk02 = device('kk:kk:kk:kk:kk:02', 'kk:kk:kk:kk:kk:01', false); // B, parent A
  const kk03 = device('kk:kk:kk:kk:kk:03', 'kk:kk:kk:kk:kk:01', true);  // C, infra, parent A

  const resultOrderA = ctx.computeHasInfraDescendant([kk01, kk02, kk03]);
  assert.equal(resultOrderA.get('kk:kk:kk:kk:kk:01'), true, 'A must resolve true regardless of visit order');
  assert.equal(resultOrderA.get('kk:kk:kk:kk:kk:02'), true, 'B must resolve true - it reaches infra C through A, even though A is on B\'s own active path');

  const resultOrderB = ctx.computeHasInfraDescendant([kk02, kk01, kk03]);
  assert.equal(resultOrderB.get('kk:kk:kk:kk:kk:01'), true, 'order must not change A\'s result');
  assert.equal(resultOrderB.get('kk:kk:kk:kk:kk:02'), true, 'order must not change B\'s result - this is the exact case that broke under DFS-with-onPath');

  assert.deepEqual(
    [...resultOrderA.entries()].sort(),
    [...resultOrderB.entries()].sort(),
    'the full result must be identical regardless of device list order'
  );
}

console.log('network topology "Show client nodes" filter regression: ok');
