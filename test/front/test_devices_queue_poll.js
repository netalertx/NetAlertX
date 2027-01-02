const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

/**
 * Create a promise paired with an external resolver for fake AJAX requests.
 * @returns {{ promise: Promise<*>, settle: Function }} Deferred handle.
 */
function deferred() {
  let settle
  const promise = new Promise((resolve) => {
    settle = resolve
  })
  return { promise, settle }
}

/**
 * Replace global timers and Date.now with a deterministic fake clock.
 * @returns {{ now: Function, reset: Function, advance: Function, restore: Function }} Fake clock controls.
 */
function useFakeClock() {
  const real = { now: Date.now, setTimeout, clearTimeout }
  let now = 0
  const timers = []
  let nextId = 1
  Date.now = () => now
  global.setTimeout = (callback, delay) => {
    const id = nextId
    nextId += 1
    timers.push({ id, at: now + delay, callback })
    return id
  }
  global.clearTimeout = (id) => {
    const index = timers.findIndex((timer) => timer.id === id)
    if (index >= 0) timers.splice(index, 1)
  }
  return {
    /** Return the current fake clock timestamp in milliseconds. */
    now() { return now },
    /** Reset the fake clock timestamp back to zero. */
    reset() { now = 0 },
    /**
     * Advance the fake clock and invoke any timers due at or before the new time.
     * @param {number} ms - Milliseconds to advance.
     */
    advance(ms) {
      now += ms
      const due = timers.filter((timer) => timer.at <= now)
      due.forEach((timer) => {
        const index = timers.indexOf(timer)
        if (index >= 0) timers.splice(index, 1)
        timer.callback()
      })
    },
    /** Restore the original Date.now and timer globals. */
    restore() {
      Date.now = real.now
      global.setTimeout = real.setTimeout
      global.clearTimeout = real.clearTimeout
    },
  }
}

/**
 * Create a minimal in-memory DOM stub sufficient for the persistent recovery notice.
 * @returns {{ document: Object, getNotice: Function }} DOM stub and notice accessor.
 */
function createFakeDocument() {
  const byId = new Map()
  const bodyChildren = []

  /**
   * Create a minimal DOM element with text, attributes, children, and click listeners.
   * @param {string} tagName - Element tag name.
   * @returns {Object} Fake element.
   */
  function createElement(tagName) {
    const attrs = {}
    const listeners = {}
    const children = []
    let id = ''
    const el = {
      tagName: tagName.toUpperCase(),
      type: '',
      className: '',
      textContent: '',
      children,
      parentNode: null,
      /** Return or assign the element id and keep the id lookup map in sync. */
      get id() { return id },
      set id(value) {
        if (id) byId.delete(id)
        id = value
        if (value) byId.set(value, el)
      },
      /** Store an element attribute. */
      setAttribute(name, value) { attrs[name] = value },
      /** Read an element attribute. */
      getAttribute(name) { return attrs[name] },
      /** Append a child element. */
      appendChild(child) {
        child.parentNode = el
        children.push(child)
        return child
      },
      /** Insert a child element before an existing child. */
      insertBefore(child, before) {
        child.parentNode = el
        const index = before ? children.indexOf(before) : -1
        if (index >= 0) children.splice(index, 0, child)
        else children.push(child)
        return child
      },
      /** Register an event listener for the given event name. */
      addEventListener(name, handler) {
        if (!listeners[name]) listeners[name] = []
        listeners[name].push(handler)
      },
      /** Invoke registered click handlers. */
      click() {
        (listeners.click || []).forEach((handler) => handler())
      },
      /** Detach the element from its parent and id map. */
      remove() {
        if (id) byId.delete(id)
        if (el.parentNode) {
          const index = el.parentNode.children.indexOf(el)
          if (index >= 0) el.parentNode.children.splice(index, 1)
          el.parentNode = null
        }
      },
    }
    return el
  }

  const body = createElement('body')
  body.children = bodyChildren
  const document = {
    body,
    createElement,
    /** Look up an element by id in the fake document. */
    getElementById(lookupId) { return byId.get(lookupId) || null },
  }

  return {
    document,
    /** Return the rendered recovery notice element, if present. */
    getNotice() { return byId.get('devices-queue-retry-notice') || null },
  }
}

/**
 * Collect all textContent values inside a fake DOM element tree.
 * @param {Object} element - Root fake element.
 * @returns {string} Combined text content.
 */
function collectText(element) {
  if (!element) return ''
  return [element.textContent, ...element.children.map(collectText)].join(' ')
}

const pollSource = fs.readFileSync(
  path.join(__dirname, '../../front/js/devices-table.js'),
  'utf8',
)
const pollStart = pollSource.indexOf('const DEVICES_QUEUE_POLL_MS')
const pollEnd = pollSource.indexOf('// Function collects selected devices')

/**
 * Load the devices queue polling helpers into an isolated VM context.
 * @param {Object} clock - Fake clock returned by useFakeClock.
 * @returns {Object} Polling test harness.
 */
function loadPoll(clock) {
  const pending = []
  const dom = createFakeDocument()
  const state = {
    spinner: [],
    reloads: 0,
    aborts: 0,
  }
  /**
   * Simulate $.ajax by returning a controllable deferred request handle.
   * @param {Object} options - Request options passed by the poller.
   * @returns {Object} Fake jqXHR handle.
   */
  const ajax = (options) => {
    const request = deferred()
    const handle = {
      /** Mark the fake request as aborted and settle it with an abort status. */
      abort() {
        state.aborts += 1
        request.settle({ status: 'abort' })
      },
    }
    const doneCallbacks = []
    const failCallbacks = []
    pending.push({ options, request })
    request.promise.then((result) => {
      if (result.status === 'ok') {
        doneCallbacks.forEach((callback) => callback(result.body))
        return
      }
      failCallbacks.forEach((callback) => callback({}, result.status))
    })
    /**
     * Register a success callback on the fake request.
     * @param {Function} callback - Success handler.
     * @returns {Object} The fake request handle.
     */
    handle.done = (callback) => {
      doneCallbacks.push(callback)
      return handle
    }
    /**
     * Register a failure callback on the fake request.
     * @param {Function} callback - Failure handler.
     * @returns {Object} The fake request handle.
     */
    handle.fail = (callback) => {
      failCallbacks.push(callback)
      return handle
    }
    return handle
  }
  const context = {
    console,
    document: dom.document,
    Date: { now: () => clock.now() },
    setTimeout: global.setTimeout,
    clearTimeout: global.clearTimeout,
    $: { ajax },
    /** Record a spinner show call for the given translation key. */
    showSpinner(key) { state.spinner.push(key) },
    /** Record a spinner hide call. */
    hideSpinner() { state.spinner.push('hide') },
    /** Return the translation key verbatim for deterministic assertions. */
    getString(key) { return key },
    location: {
      /** Increment the reload counter when the poller triggers a page reload. */
      reload() { state.reloads += 1 },
    },
  }
  vm.createContext(context)
  vm.runInContext(pollSource.slice(pollStart, pollEnd), context)

  return {
    context,
    state,
    getNotice: dom.getNotice,
    /**
     * Start a devices queue poll cycle.
     * @param {boolean} [needsReload=false] - Whether clearing should reload the page.
     */
    start(needsReload = false) {
      context.handleLoadingDialog(needsReload)
    },
    requests: pending,
    /**
     * Settle a queued fake AJAX request and wait one microtask turn.
     * @param {number} index - Request index.
     * @param {Object} result - Settlement payload ({ status, body }).
     * @returns {Promise<void>} Resolved after settlement is queued.
     */
    answer(index, result) {
      pending[index].request.settle(result)
      return Promise.resolve()
    },
    /** Clear active timers and reset the poller state inside the VM context. */
    reset() {
      vm.runInContext(`
clearTimeout(devicesQueuePoll.timer)
clearTimeout(devicesQueuePoll.deadlineTimer)
devicesQueuePoll.timer = null
devicesQueuePoll.deadlineTimer = null
devicesQueuePoll.request = null
devicesQueuePoll.startedAt = 0
devicesQueuePoll.failures = 0
`, context)
    },
  }
}

/**
 * Verify that four consecutive poll failures stop polling and show a persistent notice.
 * @param {Object} clock - Fake clock instance.
 */
async function warnsAfterRepeatedFailures(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  for (let i = 0; i < 4; i += 1) {
    assert.strictEqual(poll.requests.length, i + 1)
    await poll.answer(i, { status: 'error' })
    if (i < 3) clock.advance((i + 1) * 1000)
  }
  assert.strictEqual(poll.state.reloads, 0)
  assert.ok(poll.getNotice())
  assert.ok(poll.state.spinner.includes('hide'))
}

/**
 * Verify that clearing the queue reloads the page without showing the recovery notice.
 * @param {Object} clock - Fake clock instance.
 */
async function reloadsOnceTheQueueClears(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  await poll.answer(0, { status: 'ok', body: 'update_api|devices' })
  clock.advance(1000)
  assert.strictEqual(poll.requests.length, 2)
  await poll.answer(1, { status: 'ok', body: '' })
  assert.strictEqual(poll.state.reloads, 1)
  assert.strictEqual(poll.getNotice(), null)
}

/**
 * Verify that the 60-second deadline hides the spinner, aborts polling, and keeps
 * the recovery notice visible with working Refresh and dismiss actions.
 * @param {Object} clock - Fake clock instance.
 */
async function stopsTheOverlayAfterOneMinute(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  assert.strictEqual(poll.requests.length, 1)
  clock.advance(60000)
  const notice = poll.getNotice()
  assert.ok(notice)
  const text = collectText(notice)
  assert.ok(text.includes('Device_RefreshStillRunning'))
  assert.ok(text.includes('Gen_RefreshToRetry'))
  assert.ok(poll.state.spinner.includes('hide'))
  assert.strictEqual(poll.state.aborts, 1)

  // Notice stays visible past the old 3-second showMessage timeout.
  clock.advance(10000)
  assert.strictEqual(poll.getNotice(), notice)

  // Refresh button reloads the page.
  const refreshButton = notice.children.find((child) => child.textContent === 'Gen_Refresh')
  assert.ok(refreshButton)
  refreshButton.click()
  assert.strictEqual(poll.state.reloads, 1)

  // Dismiss button removes the notice.
  const closeButton = notice.children.find((child) => child.getAttribute('aria-label') === 'Gen_Close')
  assert.ok(closeButton)
  closeButton.click()
  assert.strictEqual(poll.getNotice(), null)

  await poll.answer(0, { status: 'ok', body: 'update_api|devices' })
  assert.strictEqual(poll.requests.length, 1)
}

/**
 * Verify that starting a second poll aborts the previous in-flight request.
 * @param {Object} clock - Fake clock instance.
 */
async function keepsASinglePollingChain(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  poll.start()
  assert.strictEqual(poll.requests.length, 2)
  assert.strictEqual(poll.state.aborts, 1)
}

/**
 * Verify that hideSpinner cancels a queued showSpinner animation frame.
 */
function cancelsPendingSpinnerFrameOnHide() {
  const commonSource = fs.readFileSync(
    path.join(__dirname, '../../front/js/common.js'),
    'utf8',
  )
  const start = commonSource.indexOf('let spinnerTimeout = null;')
  const end = commonSource.indexOf('function resolveSpinnerTarget(')
  const showStart = commonSource.indexOf('function showSpinner(')
  const hideEnd = commonSource.indexOf('spinner.removeClass("visible").fadeOut(')
  const snippet = [
    commonSource.slice(start, end),
    commonSource.slice(showStart, hideEnd),
    '}',
  ].join('\n')

  const frames = new Map()
  let nextFrameId = 1
  const actions = []
  const fakeSpinner = {
    length: 1,
    /** Record CSS updates applied to the spinner. */
    css() {},
    /** Record when the spinner is made visible. */
    addClass(name) { actions.push('addClass:' + name) },
    /** Record fade-in calls on the spinner. */
    fadeIn() { actions.push('fadeIn') },
  }
  /** Minimal jQuery stub for the spinner helpers. */
  const jq = (selector) => (selector === '#loadingSpinner' ? fakeSpinner : { length: 0, text() {}, on() {} })
  const context = {
    console,
    location: { origin: 'http://localhost', pathname: '/', search: '' },
    $: jq,
    /** Stub document for delegated click handler registration. */
    document: {},
    /** Always report strings as non-empty. */
    isEmpty() { return false },
    /** Return the key as the translated string. */
    getString(key) { return key },
    /** Return an empty jQuery target for fullscreen fallback. */
    resolveSpinnerTarget() { return { length: 0 } },
    clearTimeout() {},
    /** Record a scheduled animation frame callback. */
    requestAnimationFrame(cb) {
      const id = nextFrameId
      nextFrameId += 1
      frames.set(id, cb)
      return id
    },
    /** Remove a scheduled animation frame callback if still pending. */
    cancelAnimationFrame(id) {
      frames.delete(id)
    },
  }
  vm.createContext(context)
  vm.runInContext(snippet, context)

  context.showSpinner('devices_old')
  assert.strictEqual(frames.size, 1)
  context.hideSpinner()
  assert.strictEqual(frames.size, 0)
  frames.forEach((cb) => cb())
  assert.deepStrictEqual(actions, [])
}

const clock = useFakeClock()
Promise.resolve()
  .then(() => warnsAfterRepeatedFailures(clock))
  .then(() => reloadsOnceTheQueueClears(clock))
  .then(() => stopsTheOverlayAfterOneMinute(clock))
  .then(() => keepsASinglePollingChain(clock))
  .then(() => cancelsPendingSpinnerFrameOnHide())
  .finally(() => clock.restore())
  .then(() => {
    console.log('devices queue poll: 5 passed')
  })
  .catch((error) => {
    console.error(error)
    process.exit(1)
  })
