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

// The daemon reads only the first 64 mutes: the listed cameras' mutes go first, so 64
// mutes of cameras no longer listed never hide a listed camera's (#51).
const absent = Array.from({ length: 64 }, (_, i) => String(1000 + i))
const cams = (...ids) => ids.map((id) => ({ id: id }))
const sent = Alerts.daemonMutes(Alerts.toggledMutes(absent, "7"), cams("7", "8"))
assert.strictEqual(sent[0], "7")
assert.strictEqual(sent.slice(0, 64).indexOf("7"), 0)
assert.strictEqual(sent.length, 65)                      // nothing saved is dropped
// A returning camera moves up and is applied again.
const returned = Alerts.daemonMutes(Alerts.toggledMutes(absent, "7"), cams("7", "1063"))
assert.strictEqual(list(returned.slice(0, 2)), list(["1063", "7"]))
// At most DAEMON_MUTES go out, listed cameras first, however many are saved.
const many = Array.from({ length: 3000 }, (_, i) => String(5000 + i))
const capped = Alerts.daemonMutes(many.concat(["7"]), cams("7"))
assert.strictEqual(capped.length, Alerts.DAEMON_MUTES)
assert.strictEqual(capped[0], "7")
assert.ok(JSON.stringify({ cmd: "alerts", muted: capped }).length < 64 * 1024)
// Saved order within each group, numbers as strings, duplicates once.
assert.strictEqual(list(Alerts.daemonMutes(["9", 8, "7", "8"], cams("7", 8))), list(["8", "7", "9"]))
assert.strictEqual(list(Alerts.daemonMutes([], cams("7"))), list([]))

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

// #56: thousands of saved mutes are deduplicated in linear time, in the same order.
{
  const saved = []
  for (let i = 0; i < 3000; i++) saved.push(String(i % 2 === 0 ? i : i - 1))   // every id twice
  const cams = [{ id: "2998" }, { id: "4" }]
  const quadratic = (muted, cameras) => {                                     // the old way
    const listed = {}
    cameras.forEach((c) => { listed[String(c.id)] = true })
    const first = [], rest = []
    muted.forEach((m) => {
      const id = String(m)
      if (first.indexOf(id) >= 0 || rest.indexOf(id) >= 0) return
      if (listed[id]) first.push(id); else rest.push(id)
    })
    return first.concat(rest).slice(0, 1000)
  }
  assert.strictEqual(JSON.stringify(Alerts.daemonMutes(saved, cams)), JSON.stringify(quadratic(saved, cams)))
  const big = []
  for (let i = 0; i < 200000; i++) big.push(String(i))
  const t0 = Date.now()
  assert.strictEqual(Alerts.daemonMutes(big, cams).length, 1000)
  assert.ok(Date.now() - t0 < 1000, "200 000 saved ids take well under a second")
  // Ids that look like object properties are still ids.
  assert.strictEqual(JSON.stringify(Alerts.daemonMutes(["constructor", "toString", "7"], [])), JSON.stringify(["constructor", "toString", "7"]))
}

console.log("alerts.test.js: ok")
