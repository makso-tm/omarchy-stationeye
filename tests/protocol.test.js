// Tests for Protocol.js: a daemon with another protocol keeps the restart prompt (#33).
// Run: node tests/protocol.test.js
"use strict"
const assert = require("assert")
const fs = require("fs")
const path = require("path")
const vm = require("vm")

const source = fs.readFileSync(path.join(__dirname, "..", "Protocol.js"), "utf8").replace(/^\.pragma library\s*$/m, "")
const Protocol = {}
vm.runInNewContext(source, Protocol)

const PANEL = 5

// The panel's handling of hello and status, as in Service.qml handleLine.
function panel() {
  const state = { mismatch: false, status: "starting", sent: [], setupOpen: false }
  state.line = (msg) => {
    if (!Protocol.accepts(state.mismatch, msg.t)) return
    if (msg.t === "hello") {
      state.mismatch = Protocol.mismatchAfterHello(PANEL, msg)
      if (state.mismatch) { state.setupOpen = false; state.status = "outdated"; return }
      state.send({ cmd: "alerts" })
    } else if (msg.t === "status") {
      state.status = msg.state
    }
  }
  // openSetup: the form only opens for a compatible daemon.
  state.openSetup = () => {
    if (!Protocol.opensSetup(state.mismatch)) return
    state.setupOpen = true
    state.send({ cmd: "setup.load" })
  }
  state.send = (cmd) => {
    if (!Protocol.canSend(true, state.mismatch)) return false
    state.sent.push(cmd.cmd)
    return true
  }
  // An IPC command such as reload or play, as in Service.qml ShellIpc.
  state.ipc = (cmd) => Protocol.commandResult(state.send({ cmd: cmd }), state.mismatch)
  return state
}

// Another protocol in hello: a later status does not clear the restart prompt.
let p = panel()
p.line({ t: "hello", protocol: 4 })
p.line({ t: "status", state: "online" })
assert.strictEqual(p.status, "outdated")
p.line({ t: "status", state: "connecting" })
assert.strictEqual(p.status, "outdated")
// Nothing is sent to it, neither settings nor commands.
p.send({ cmd: "live" })
assert.deepStrictEqual(p.sent, [])

// A compatible hello (a new daemon process) ends it; settings are sent again.
p.line({ t: "hello", protocol: PANEL })
assert.strictEqual(p.mismatch, false)
p.line({ t: "status", state: "online" })
assert.strictEqual(p.status, "online")
assert.deepStrictEqual(p.sent, ["alerts"])

// A compatible daemon from the start behaves as before.
p = panel()
p.line({ t: "hello", protocol: PANEL })
p.line({ t: "status", state: "online" })
assert.strictEqual(p.status, "online")

// A hello without a protocol is not compatible.
assert.strictEqual(Protocol.mismatchAfterHello(PANEL, { t: "hello" }), true)
assert.strictEqual(Protocol.mismatchAfterHello(PANEL, null), true)
assert.strictEqual(Protocol.mismatchAfterHello(PANEL, { t: "hello", protocol: "5" }), true)

// Only hello and log lines are read from an incompatible daemon.
for (const t of ["status", "cameras", "event", "events", "snapshot", "home", "live", "play", "setup"]) {
  assert.strictEqual(Protocol.accepts(true, t), false, t)
  assert.strictEqual(Protocol.accepts(false, t), true, t)
}
assert.strictEqual(Protocol.accepts(true, "hello"), true)
assert.strictEqual(Protocol.accepts(true, "log"), true)

// Commands need a running, compatible daemon.
assert.strictEqual(Protocol.canSend(true, false), true)
assert.strictEqual(Protocol.canSend(false, false), false)
assert.strictEqual(Protocol.canSend(true, true), false)

// Opening the setup form after a mismatch keeps the restart prompt.
p = panel()
p.line({ t: "hello", protocol: 4 })
p.openSetup()
assert.strictEqual(p.setupOpen, false)
assert.strictEqual(p.status, "outdated")
assert.deepStrictEqual(p.sent, [])
// A form already open when the mismatch shows up closes, so the restart action shows.
p = panel()
p.line({ t: "hello", protocol: PANEL })
p.openSetup()
assert.strictEqual(p.setupOpen, true)
p.line({ t: "hello", protocol: 4 })
assert.strictEqual(p.setupOpen, false)
assert.strictEqual(p.status, "outdated")
// A compatible daemon opens the form again.
p.line({ t: "hello", protocol: PANEL })
p.openSetup()
assert.strictEqual(p.setupOpen, true)
assert.strictEqual(Protocol.opensSetup(false), true)
assert.strictEqual(Protocol.opensSetup(true), false)

// A restart after a mismatch: the new process starts and exits before its hello.
// The panel keeps "outdated" (and so the restart action) throughout.
p = panel()
p.line({ t: "hello", protocol: 4 })
p.status = Protocol.startState(p.mismatch)        // probe ok, daemon starting
assert.strictEqual(p.status, "outdated")
if (p.status !== "outdated") p.status = "offline"  // daemonExited
assert.strictEqual(p.status, "outdated")
p.status = Protocol.startState(p.mismatch)        // automatic retry
p.line({ t: "hello", protocol: PANEL })
p.line({ t: "status", state: "online" })
assert.strictEqual(p.status, "online")
assert.strictEqual(Protocol.startState(false), "starting")
assert.strictEqual(Protocol.startState(true), "outdated")

// IPC commands report a dropped command instead of "ok".
p = panel()
p.line({ t: "hello", protocol: 4 })
assert.strictEqual(p.ipc("reload"), "outdated: restart needed")
assert.strictEqual(p.ipc("play"), "outdated: restart needed")
assert.deepStrictEqual(p.sent, [])
p.line({ t: "hello", protocol: PANEL })
assert.strictEqual(p.ipc("reload"), "ok")
assert.strictEqual(Protocol.commandResult(false, false), "not sent")
assert.strictEqual(Protocol.commandResult(undefined, false), "not sent")

// live and playLatest look up a camera or an event first. An incompatible daemon has sent
// neither, so the restart comes before "unknown camera" or "no events", as in Service.qml.
{
  const q = panel()
  q.cameras = []
  q.history = []
  q.live = (camera) => {
    const blocked = Protocol.ipcBlocked(q.mismatch)
    if (blocked !== "") return blocked
    const c = q.cameras.find((x) => x.name === camera)
    if (!c) return "unknown camera: " + camera
    return Protocol.commandResult(q.send({ cmd: "live" }), q.mismatch)
  }
  q.playLatest = () => {
    const blocked = Protocol.ipcBlocked(q.mismatch)
    if (blocked !== "") return blocked
    if (q.history.length === 0) return "no events"
    return Protocol.commandResult(q.send({ cmd: "play" }), q.mismatch)
  }
  q.line({ t: "hello", protocol: 4 })
  assert.strictEqual(q.live("Porch"), "outdated: restart needed")
  assert.strictEqual(q.playLatest(), "outdated: restart needed")
  assert.deepStrictEqual(q.sent, [])
  // After a compatible hello the lookups answer as before.
  q.line({ t: "hello", protocol: PANEL })
  assert.strictEqual(q.live("Porch"), "unknown camera: Porch")
  assert.strictEqual(q.playLatest(), "no events")
  q.cameras = [{ name: "Porch" }]
  q.history = [{ id: "7" }]
  assert.strictEqual(q.live("Porch"), "ok")
  assert.strictEqual(q.playLatest(), "ok")
}
assert.strictEqual(Protocol.ipcBlocked(true), "outdated: restart needed")
assert.strictEqual(Protocol.ipcBlocked(false), "")

console.log("protocol: ok")
