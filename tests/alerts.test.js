// Tests for Alerts.js, the logic behind the bar's motion indicator (#9). Run: node tests/alerts.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const source = fs.readFileSync(path.join(__dirname, "..", "Alerts.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const Alerts = {}
vm.runInNewContext(source, Alerts)

const active = {
  "101": { camera: "8", kind: "motion" },
  "102": { camera: "7", kind: "motion" },
}

// A muted camera alone does not light the bar, but keeps its tile badge.
const mutedOnly = { "101": { camera: "8" } }
assert.strictEqual(JSON.stringify(Object.keys(Alerts.alertingCameras(mutedOnly, ["8"]))), JSON.stringify([]))
assert.strictEqual(JSON.stringify(Alerts.activeCameras(mutedOnly)), JSON.stringify({ "8": true }))
assert.strictEqual(Alerts.firstCamera(Alerts.alertingCameras(mutedOnly, ["8"])), "")

// An unmuted camera still lights it, next to a muted one.
assert.strictEqual(JSON.stringify(Alerts.alertingCameras(active, ["8"])), JSON.stringify({ "7": true }))
assert.strictEqual(Alerts.firstCamera(Alerts.alertingCameras(active, ["8"])), "7")
assert.strictEqual(JSON.stringify(Alerts.alertingCameras(active, [])), JSON.stringify({ "8": true, "7": true }))
assert.strictEqual(JSON.stringify(Alerts.alertingCameras({}, [])), JSON.stringify({}))

// The tooltip reports an event outage in every online state, also during an alert (#26).
const label = (key) => "<" + key + ">"
const base = { online: true, alerting: false, unseen: 0, silenced: false, homeOn: false, eventError: "" }
const tip = (over) => Alerts.tooltip(Object.assign({}, base, over), label)
assert.strictEqual(tip({}), "<online>")
assert.strictEqual(tip({ unseen: 2, silenced: true, homeOn: true }), "<online> · <unseen> · <silenced> · <home>")
assert.strictEqual(tip({ eventError: "timeout" }), "<online> · <noAlerts>")
assert.strictEqual(tip({ alerting: true }), "<alert>")
assert.strictEqual(tip({ alerting: true, unseen: 2, eventError: "timeout" }), "<alert> · <noAlerts>")
assert.strictEqual(tip({ online: false, alerting: true, eventError: "timeout" }), "<status>")

console.log("alerts.test.js: ok")
