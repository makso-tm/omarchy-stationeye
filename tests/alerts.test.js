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

console.log("alerts.test.js: ok")
