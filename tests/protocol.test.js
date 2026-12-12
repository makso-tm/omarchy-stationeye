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
  const state = { mismatch: false, status: "starting", sent: [] }
  state.line = (msg) => {
    if (!Protocol.accepts(state.mismatch, msg.t)) return
    if (msg.t === "hello") {
      state.mismatch = Protocol.mismatchAfterHello(PANEL, msg)
      if (state.mismatch) { state.status = "outdated"; return }
      state.send({ cmd: "alerts" })
    } else if (msg.t === "status") {
      state.status = msg.state
    }
  }
  state.send = (cmd) => { if (Protocol.canSend(true, state.mismatch)) state.sent.push(cmd.cmd) }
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

console.log("protocol: ok")
