.pragma library
// Whether the panel can talk to the running daemon. Plain functions so
// tests/protocol.test.js can run them in node.
//
// A daemon whose hello names another protocol is incompatible until a hello with the
// panel's protocol arrives, which only a new daemon process sends (#33). Until then the
// panel keeps asking for a restart and does not talk to it at all: it sends no commands
// or settings, and reads only hello (a new process) and log lines.

// The mismatch after a hello: set by another protocol, cleared by the panel's own.
function mismatchAfterHello(expected, msg) {
  return !msg || msg.protocol !== expected
}

// Whether the panel acts on a daemon message of this type.
function accepts(mismatch, type) {
  return mismatch !== true || type === "hello" || type === "log"
}

// Whether the panel sends commands and settings to the daemon.
function canSend(running, mismatch) {
  return running === true && mismatch !== true
}

// Whether the setup form opens. It talks to the daemon and hides the restart action
// in the panel, so an incompatible daemon keeps the restart prompt instead.
function opensSetup(mismatch) {
  return mismatch !== true
}

// The panel state while a new daemon process starts. A mismatch lasts until that
// process sends a compatible hello, so the restart prompt stays up even if it exits
// before saying hello.
function startState(mismatch) {
  return mismatch === true ? "outdated" : "starting"
}

// What an IPC command reports before looking anything up: an incompatible daemon has
// sent no cameras or events, so "unknown camera" or "no events" would hide the restart
// it needs. Empty when the command can go ahead.
function ipcBlocked(mismatch) {
  return mismatch === true ? "outdated: restart needed" : ""
}

// What an IPC command that asks the daemon for something reports: "ok" when the
// command went out, otherwise why not, so a script can ask for a restart.
function commandResult(sent, mismatch) {
  if (sent === true) return "ok"
  return mismatch === true ? "outdated: restart needed" : "not sent"
}
