.pragma library
// When the connect form asks the daemon for the saved settings again. Plain functions so
// tests/connect-form.test.js can run them in node.

// The form is open and its settings never arrived: the daemon was restarting when it
// opened, or exited before answering. A new daemon's hello asks again.
function needsReload(setupOpen, loadPending) {
  return setupOpen === true && loadPending === true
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
