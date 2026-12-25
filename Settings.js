.pragma library
// The widget's settings as the panel edits them (#67): their limits, mirroring the
// schema in manifest.json (tests/settings.test.js checks they agree), and cleaning a value
// before it is saved. Plain functions so the tests can run them in node.

var SPEC = {
  snapshotIntervalSec: { type: "integer", min: 1, max: 60, defaultValue: 3 },
  desktop: { type: "boolean", defaultValue: true },
  recentEvents: { type: "integer", min: 0, max: 20, defaultValue: 5 },
  homeModeSilences: { type: "boolean", defaultValue: true },
  eventLog: { type: "boolean", defaultValue: false },
  wallGrid: { type: "enum", options: ["2x2", "3x2", "3x3", "4x3", "4x4"], defaultValue: "2x2" },
  wallMonitor: { type: "string", maxLength: 64, defaultValue: "" },
  wallLingerSec: { type: "integer", min: 0, max: 600, defaultValue: 30 }
}

// { ok, value }: integers are rounded and kept within their limits; anything of the wrong
// kind, an unknown key or an option the setting does not offer is refused.
function clean(key, value) {
  var spec = SPEC[key]
  if (!spec) return { ok: false }
  switch (spec.type) {
  case "integer":
    var n = typeof value === "number" ? value : (typeof value === "string" && value.trim() !== "" ? Number(value) : NaN)
    if (!isFinite(n)) return { ok: false }
    return { ok: true, value: Math.max(spec.min, Math.min(spec.max, Math.round(n))) }
  case "boolean":
    return typeof value === "boolean" ? { ok: true, value: value } : { ok: false }
  case "enum":
    return spec.options.indexOf(value) >= 0 ? { ok: true, value: value } : { ok: false }
  case "string":
    if (typeof value !== "string") return { ok: false }
    var s = value.trim()
    return s.length <= spec.maxLength && !/[\u0000-\u001f]/.test(s) ? { ok: true, value: s } : { ok: false }
  }
  return { ok: false }
}

// The value a setting has now: the saved one when it is valid, else its default.
function current(settings, key) {
  var saved = settings ? settings[key] : undefined
  if (saved === undefined || saved === null) return SPEC[key].defaultValue
  var c = clean(key, saved)
  return c.ok ? c.value : SPEC[key].defaultValue
}

// Choices for the wall's monitor: the bar's monitor (""), every connected monitor, and the
// saved one even when it is not connected now, so it stays visible and can be changed.
function monitorOptions(screenNames, saved, barLabel, missingLabel) {
  var out = [{ value: "", label: barLabel }]
  var seen = {}
  for (var i = 0; i < screenNames.length; i++) {
    var name = String(screenNames[i] || "")
    if (name === "" || seen[name]) continue
    seen[name] = true
    out.push({ value: name, label: name })
  }
  if (saved && !seen[saved]) out.push({ value: saved, label: missingLabel.arg ? missingLabel.arg(saved) : missingLabel.replace("%1", saved) })
  return out
}
