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

console.log("connect-form.test.js: ok")
