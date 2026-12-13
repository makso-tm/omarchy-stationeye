// Tests for SetupLoad.js: the connect form gets its saved settings after a daemon restart (#19).
// Run: node tests/connect-form.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const source = fs.readFileSync(path.join(__dirname, "..", "SetupLoad.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const SetupLoad = {}
vm.runInNewContext(source, SetupLoad)

// Opened during the restart backoff, or the daemon exited before answering: ask again.
assert.strictEqual(SetupLoad.needsReload(true, true), true)
// Already populated, or closed: leave it.
assert.strictEqual(SetupLoad.needsReload(true, false), false)
assert.strictEqual(SetupLoad.needsReload(false, true), false)

const saved = { op: "load", configured: true, host: "nas.lan", fallbacks: ["nas.vpn"], user: "viewer",
                pin: "AA", hasPassword: true, hasDevice: false }
// The same settings again do not replace the form (and its unsaved edits)...
assert.strictEqual(SetupLoad.sameLoad(saved, Object.assign({}, saved)), true)
// ...different ones, or the first ones, do.
assert.strictEqual(SetupLoad.sameLoad(saved, Object.assign({}, saved, { user: "other" })), false)
assert.strictEqual(SetupLoad.sameLoad(saved, Object.assign({}, saved, { fallbacks: [] })), false)
assert.strictEqual(SetupLoad.sameLoad(null, saved), false)

// #27: the first answer after opening the form replaces it even when the settings are
// unchanged, so discarded edits are gone; later answers while open keep the edits.
assert.strictEqual(SetupLoad.replacesForm(true, saved, Object.assign({}, saved)), true)
assert.strictEqual(SetupLoad.replacesForm(false, saved, Object.assign({}, saved)), false)
assert.strictEqual(SetupLoad.replacesForm(false, saved, Object.assign({}, saved, { host: "x" })), true)
assert.strictEqual(SetupLoad.replacesForm(false, null, saved), true)

// #27: the form, as Service.qml drives it, takes input only once no answer can replace it.
function formModel() {
  const m = { open: false, pending: false, first: false, running: true, loaded: null, probe: null, loads: 0 }
  m.waits = () => SetupLoad.waitsForSettings(m.first)
  m.openForm = () => {
    if (!SetupLoad.startsOpening(m.open)) return
    m.probe = null; m.first = true; m.open = true; m.pending = true; m.loads++
  }
  m.hello = () => SetupLoad.needsReload(m.open, m.pending)   // a new daemon asks again
  m.answer = (msg) => {
    m.pending = false
    const replaced = SetupLoad.replacesForm(m.first, m.loaded, msg)
    if (replaced) m.loaded = msg
    m.first = false
    return replaced
  }
  return m
}
{
  // The daemon exits before its first answer: the form keeps waiting through the restart,
  // so nothing can be typed that the answer after the restart would replace.
  const m = formModel()
  m.openForm()
  assert.strictEqual(m.waits(), true)
  m.running = false
  assert.strictEqual(m.waits(), true)
  m.running = true
  assert.strictEqual(m.hello(), true)
  assert.strictEqual(m.waits(), true)
  assert.strictEqual(m.answer(Object.assign({}, saved)), true)
  assert.strictEqual(m.waits(), false)
  // Input is accepted from here on; the same settings again (another restart) keep it.
  assert.strictEqual(m.hello(), false)
  assert.strictEqual(m.answer(Object.assign({}, saved)), false)
  assert.strictEqual(m.waits(), false)
}
{
  // Opened while no daemon runs (restart backoff): it waits too, until the new daemon answers.
  const m = formModel()
  m.running = false
  m.openForm()
  assert.strictEqual(m.waits(), true)
  m.running = true
  assert.strictEqual(m.hello(), true)
  m.answer(Object.assign({}, saved))
  assert.strictEqual(m.waits(), false)
}

{
  // #34: setup invoked again after a successful NAS check only brings the form forward:
  // the check result stays (account fields and Save available), nothing is reloaded,
  // and the input stays enabled.
  const m = formModel()
  m.openForm()
  m.answer(Object.assign({}, saved))
  m.probe = { op: "probe", ok: true, host: "nas.lan" }
  m.openForm()
  m.openForm()
  assert.deepStrictEqual(m.probe, { op: "probe", ok: true, host: "nas.lan" })
  assert.strictEqual(m.loads, 1)
  assert.strictEqual(m.pending, false)
  assert.strictEqual(m.waits(), false)
  // Closed and opened again, it starts over (#27).
  m.open = false
  m.openForm()
  assert.strictEqual(m.probe, null)
  assert.strictEqual(m.waits(), true)
}
assert.strictEqual(SetupLoad.startsOpening(false), true)
assert.strictEqual(SetupLoad.startsOpening(true), false)

console.log("connect-form.test.js: ok")
