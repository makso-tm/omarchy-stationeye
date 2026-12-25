.pragma library
// Which cameras make the bar light up. Plain functions so tests/alerts.test.js can run
// them in node.

// Camera id -> true for every camera with an event still recording.
function activeCameras(active) {
  var map = {}
  for (var id in active) map[active[id].camera] = true
  return map
}

// The same, without muted cameras: they stay in the history and keep their tile badge,
// but never light up the bar.
function alertingCameras(active, muted) {
  var map = {}
  for (var id in active) {
    var cam = active[id].camera
    if (muted.indexOf(cam) < 0) map[cam] = true
  }
  return map
}

// The saved mute list after muting or unmuting one camera. Every other saved id stays,
// also for a camera the NAS does not list right now, so it is still muted when it
// returns (#46).
function toggledMutes(muted, id) {
  var key = String(id)
  var list = []
  var was = false
  for (var i = 0; i < muted.length; i++) {
    var m = String(muted[i])
    if (m === key) was = true
    else if (list.indexOf(m) < 0) list.push(m)
  }
  if (!was) list.push(key)
  return list
}

// The mute list as the daemon gets it: the listed cameras' mutes first, then the rest
// in saved order. The daemon reads only the first 64, so mutes of cameras no longer
// listed must never push out a listed camera's (#51); a returning camera moves up.
function daemonMutes(muted, cameras) {
  var listed = {}
  for (var i = 0; i < cameras.length; i++) listed[String(cameras[i].id)] = true
  var first = [], rest = []
  for (var j = 0; j < muted.length; j++) {
    var id = String(muted[j])
    if (first.indexOf(id) >= 0 || rest.indexOf(id) >= 0) continue
    if (listed[id]) first.push(id)
    else rest.push(id)
  }
  return first.concat(rest)
}

function firstCamera(map) {
  for (var id in map) return id
  return ""
}

// The bar icon's tooltip, as parts joined by " · ". label(key) gives the translated
// text for a part: "status" (not online), "alert" (motion right now), "online",
// "unseen", "silenced", "home", "noAlerts". An event outage is reported in every
// online state, also during an alert, whose end it may never hear about (#26).
function tooltip(state, label) {
  if (!state.online) return label("status")
  var parts = []
  if (state.alerting) {
    parts.push(label("alert"))
  } else {
    parts.push(label("online"))
    if (state.unseen > 0) parts.push(label("unseen"))
    if (state.silenced) parts.push(label("silenced"))
    if (state.homeOn) parts.push(label("home"))
  }
  if (state.eventError) parts.push(label("noAlerts"))
  return parts.join(" · ")
}
