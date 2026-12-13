.pragma library
// When the connect form asks the daemon for the saved settings again. Plain functions so
// tests/connect-form.test.js can run them in node.

// Whether opening the form starts over: clears the NAS check and the last save answer and
// loads the saved settings again. Asked again while it is already open, it only comes
// forward, so what was found and typed stays (#34).
function startsOpening(setupOpen) {
  return setupOpen !== true
}

// The form is open and its settings never arrived: the daemon was restarting when it
// opened, or exited before answering. A new daemon's hello asks again.
function needsReload(setupOpen, loadPending) {
  return setupOpen === true && loadPending === true
}

// Whether a load answer replaces the form's fields. The first answer after the form opens
// always does, so edits discarded by closing it never come back and the saved address is
// probed again (#27). A repeated answer while it stays open keeps what was typed.
function replacesForm(firstOfOpening, current, next) {
  return firstOfOpening === true || !sameLoad(current, next)
}

// The same settings as already shown: keep the form, and anything typed into it, as it is.
function sameLoad(current, next) {
  if (!current || !next) return false
  var keys = ["configured", "host", "fallbacks", "user", "pin", "hasPassword", "hasDevice"]
  for (var i = 0; i < keys.length; i++) {
    if (JSON.stringify(current[keys[i]]) !== JSON.stringify(next[keys[i]])) return false
  }
  return true
}

// What a load answer does (#39): nothing once the form is closed (cancelled before the
// answer came); otherwise it replaces the fields when replacesForm says so, and the service,
// not each form bound to it, then checks the saved address once.
function loadOutcome(setupOpen, firstOfOpening, current, next) {
  if (setupOpen !== true) return { apply: false, probeHost: "" }
  var apply = replacesForm(firstOfOpening, current, next)
  var host = apply && next && next.host ? String(next.host).trim() : ""
  return { apply: apply, probeHost: host }
}

// Whether the form keeps its fields disabled: until the first load answer of this opening,
// whether or not a daemon is running. A daemon that exits before answering is restarted and
// asked again (needsReload), and that answer replaces the form (replacesForm), so input
// accepted in between would be lost (#27).
function waitsForSettings(firstOfOpening) {
  return firstOfOpening === true
}
