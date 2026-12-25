// Tests for Settings.js, the settings the panel edits (#67). Run: node tests/settings.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const root = path.join(__dirname, "..")
const source = fs.readFileSync(path.join(root, "Settings.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const S = {}
vm.runInNewContext(source, S)
const same = (a, b) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b))

// The limits agree with the manifest's schema, setting by setting.
const widget = JSON.parse(fs.readFileSync(path.join(root, "manifest.json"), "utf8")).barWidget
const schema = widget.schema
same(schema.map((f) => f.key).sort(), Object.keys(S.SPEC).sort())
for (const field of schema) {
  const spec = S.SPEC[field.key]
  assert.strictEqual(spec.type, field.type, field.key)
  assert.strictEqual(spec.defaultValue, field.defaultValue, field.key)
  assert.strictEqual(spec.defaultValue, widget.defaults[field.key], field.key + " default")
  if (field.type === "integer") same([spec.min, spec.max], [field.min, field.max])
  if (field.type === "enum") same(spec.options, field.options)
}

// Integers: rounded, kept within limits, nothing else.
same(S.clean("snapshotIntervalSec", 10), { ok: true, value: 10 })
same(S.clean("snapshotIntervalSec", 0), { ok: true, value: 1 })
same(S.clean("snapshotIntervalSec", 99), { ok: true, value: 60 })
same(S.clean("wallLingerSec", 12.6), { ok: true, value: 13 })
same(S.clean("recentEvents", "7"), { ok: true, value: 7 })
assert.strictEqual(S.clean("recentEvents", "").ok, false)
assert.strictEqual(S.clean("recentEvents", "x").ok, false)
assert.strictEqual(S.clean("recentEvents", NaN).ok, false)
assert.strictEqual(S.clean("recentEvents", true).ok, false)

// Booleans and options.
same(S.clean("desktop", false), { ok: true, value: false })
assert.strictEqual(S.clean("desktop", "false").ok, false)
same(S.clean("wallGrid", "3x3"), { ok: true, value: "3x3" })
assert.strictEqual(S.clean("wallGrid", "5x5").ok, false)

// Monitor names: trimmed, short, no control characters.
same(S.clean("wallMonitor", " DP-1 "), { ok: true, value: "DP-1" })
same(S.clean("wallMonitor", ""), { ok: true, value: "" })
assert.strictEqual(S.clean("wallMonitor", "x".repeat(65)).ok, false)
assert.strictEqual(S.clean("wallMonitor", "DP\n1").ok, false)
assert.strictEqual(S.clean("muted", []).ok, false)          // not edited here
assert.strictEqual(S.clean("nope", 1).ok, false)

// The value in effect: saved when valid, else the default.
assert.strictEqual(S.current({}, "wallGrid"), "2x2")
assert.strictEqual(S.current({ wallGrid: "4x3" }, "wallGrid"), "4x3")
assert.strictEqual(S.current({ wallGrid: "9x9" }, "wallGrid"), "2x2")
assert.strictEqual(S.current({ snapshotIntervalSec: 500 }, "snapshotIntervalSec"), 60)
assert.strictEqual(S.current({ desktop: false }, "desktop"), false)
assert.strictEqual(S.current(null, "recentEvents"), 5)

// Monitor choices: the bar's first, connected ones once each, a saved missing one kept.
same(S.monitorOptions(["eDP-1", "DP-1", "DP-1"], "", "Bar", "%1 (gone)"),
  [{ value: "", label: "Bar" }, { value: "eDP-1", label: "eDP-1" }, { value: "DP-1", label: "DP-1" }])
same(S.monitorOptions(["eDP-1"], "HDMI-A-1", "Bar", "%1 (gone)").map((o) => o.label), ["Bar", "eDP-1", "HDMI-A-1 (gone)"])

console.log("settings: ok")
