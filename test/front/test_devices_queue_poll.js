const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

function deferred() {
  let settle
  const promise = new Promise((resolve) => {
    settle = resolve
  })
  return { promise, settle }
}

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
    now() { return now },
    reset() { now = 0 },
    advance(ms) {
      now += ms
      const due = timers.filter((timer) => timer.at <= now)
      due.forEach((timer) => {
        const index = timers.indexOf(timer)
        if (index >= 0) timers.splice(index, 1)
        timer.callback()
      })
    },
    restore() {
      Date.now = real.now
      global.setTimeout = real.setTimeout
      global.clearTimeout = real.clearTimeout
    },
  }
}

const pollSource = fs.readFileSync(
  path.join(__dirname, '../../front/js/devices-table.js'),
  'utf8',
)
const pollStart = pollSource.indexOf('const DEVICES_QUEUE_POLL_MS')
const pollEnd = pollSource.indexOf('// Function collects selected devices')

function loadPoll(clock) {
  const pending = []
  const state = {
    spinner: [],
    messages: [],
    reloads: 0,
    aborts: 0,
  }
  const ajax = (options) => {
    const request = deferred()
    const handle = {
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
    handle.done = (callback) => {
      doneCallbacks.push(callback)
      return handle
    }
    handle.fail = (callback) => {
      failCallbacks.push(callback)
      return handle
    }
    return handle
  }
  const context = {
    console,
    Date: { now: () => clock.now() },
    setTimeout: global.setTimeout,
    clearTimeout: global.clearTimeout,
    $: { ajax },
    showSpinner(key) { state.spinner.push(key) },
    hideSpinner() { state.spinner.push('hide') },
    showMessage(text) { state.messages.push(text) },
    getString(key) { return key },
    location: { reload() { state.reloads += 1 } },
  }
  vm.createContext(context)
  vm.runInContext(pollSource.slice(pollStart, pollEnd), context)

  return {
    context,
    state,
    start(needsReload = false) {
      context.handleLoadingDialog(needsReload)
    },
    requests: pending,
    answer(index, result) {
      pending[index].request.settle(result)
      return Promise.resolve()
    },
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
  assert.strictEqual(poll.state.messages.length, 1)
  assert.ok(poll.state.spinner.includes('hide'))
}

async function reloadsOnceTheQueueClears(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  await poll.answer(0, { status: 'ok', body: 'update_api|devices' })
  clock.advance(1000)
  assert.strictEqual(poll.requests.length, 2)
  await poll.answer(1, { status: 'ok', body: '' })
  assert.strictEqual(poll.state.reloads, 1)
  assert.strictEqual(poll.state.messages.length, 0)
}

async function stopsTheOverlayAfterOneMinute(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  assert.strictEqual(poll.requests.length, 1)
  clock.advance(60000)
  assert.strictEqual(poll.state.messages.length, 1)
  assert.ok(poll.state.messages[0].includes('Device_RefreshStillRunning'))
  assert.ok(poll.state.messages[0].includes('Gen_RefreshToRetry'))
  assert.ok(poll.state.spinner.includes('hide'))
  assert.strictEqual(poll.state.aborts, 1)
  await poll.answer(0, { status: 'ok', body: 'update_api|devices' })
  assert.strictEqual(poll.requests.length, 1)
  assert.strictEqual(poll.state.messages.length, 1)
}

async function keepsASinglePollingChain(clock) {
  clock.reset()
  const poll = loadPoll(clock)
  poll.start()
  poll.start()
  assert.strictEqual(poll.requests.length, 2)
  assert.strictEqual(poll.state.aborts, 1)
}

const clock = useFakeClock()
Promise.resolve()
  .then(() => warnsAfterRepeatedFailures(clock))
  .then(() => reloadsOnceTheQueueClears(clock))
  .then(() => stopsTheOverlayAfterOneMinute(clock))
  .then(() => keepsASinglePollingChain(clock))
  .finally(() => clock.restore())
  .then(() => {
    console.log('devices queue poll: 4 passed')
  })
  .catch((error) => {
    console.error(error)
    process.exit(1)
  })
