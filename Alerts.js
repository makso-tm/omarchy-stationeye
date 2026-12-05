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

function firstCamera(map) {
  for (var id in map) return id
  return ""
}
