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

// Muting or unmuting one camera keeps every other saved id, also for camera "8" that the
// NAS does not list right now (#46).
const list = (a) => JSON.stringify(a)
assert.strictEqual(list(Alerts.toggledMutes(["8"], "7")), list(["8", "7"]))
assert.strictEqual(list(Alerts.toggledMutes(["8", "7"], "7")), list(["8"]))
assert.strictEqual(list(Alerts.toggledMutes(["8", "7"], 7)), list(["8"]))
assert.strictEqual(list(Alerts.toggledMutes([], "7")), list(["7"]))
assert.strictEqual(list(Alerts.toggledMutes(["7"], "7")), list([]))
// A duplicate in hand-edited settings does not survive a toggle.
assert.strictEqual(list(Alerts.toggledMutes(["8", "8"], "7")), list(["8", "7"]))
// Camera "8" keeps its mute when it returns: it never left the list.
const back = Alerts.toggledMutes(Alerts.toggledMutes(["8"], "7"), "7")
assert.strictEqual(list(back), list(["8"]))
assert.strictEqual(JSON.stringify(Alerts.alertingCameras({ "201": { camera: "8" } }, back)), JSON.stringify({}))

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
