import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons

// The long-lived half of the plugin. Runs `stationeye watch` (Python, straight from this
// folder), mirrors its JSON-lines stream into bindable state, and passes the panel's
// requests back to it. One instance serves the widget on every monitor.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property string pluginId: "io.github.makso-tm.stationeye"
  readonly property int protocol: 1
  readonly property string home: Quickshell.env("HOME")
  readonly property string pluginDir: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "")).replace(/\/$/, "")
  readonly property string program: pluginDir + "/bin/stationeye"

  // ------------------------------------------------------------ settings
  // They live in this widget's entry in shell.json. Plugin services get a bar-config
  // snapshot that only refreshes on plugin rescans, so the file itself is the source.
  readonly property string shellConfigPath: (Quickshell.env("XDG_CONFIG_HOME") || home + "/.config") + "/omarchy/shell.json"
  property var shellConfig: ({})
  readonly property var settings: entryFor(shellConfig.bar)
  readonly property int snapshotInterval: Math.max(1, Math.min(60, Math.round(Number(settings.snapshotIntervalSec) || 3)))

  // ------------------------------------------------------------ daemon state
  // starting | missing | outdated | unconfigured | connecting | online | offline | auth | cert
  property string status: "starting"
  property string message: ""
  property string version: ""
  property string via: ""
  property var cameras: []
  property var snapshots: ({})   // camera id -> latest snapshot seq
  property string liveError: ""
  property var watchers: ({})

  // ------------------------------------------------------------ setup form
  property bool setupOpen: false
  property string setupBusy: ""     // "" | load | probe | save
  property var setupLoaded: null
  property var setupProbe: null
  property var setupSaved: null

  readonly property bool online: status === "online"
  readonly property bool watching: Object.keys(watchers).length > 0
  readonly property int onlineCount: {
    var n = 0
    for (var i = 0; i < cameras.length; i++) if (cameras[i].online) n++
    return n
  }

  property bool _restartPending: false
  property bool _stopping: false
  property int _backoff: 2000

  function entryFor(config) {
    var layout = config && config.layout ? config.layout : null
    if (!layout) return {}
    var sections = Util.barSections
    for (var s = 0; s < sections.length; s++) {
      var list = layout[sections[s]] || []
      for (var i = 0; i < list.length; i++) if (list[i] && list[i].id === pluginId) return list[i]
    }
    return {}
  }

  function camera(id) {
    for (var i = 0; i < cameras.length; i++) if (cameras[i].id === id) return cameras[i]
    return null
  }

  // Position (1-based), id, exact name, then a unique name prefix; case-insensitive.
  function findCamera(query) {
    var q = String(query || "").trim().toLowerCase()
    if (q === "") return null
    var n = Number(q)
    if (/^\d+$/.test(q) && n >= 1 && n <= cameras.length && !camera(q)) return cameras[n - 1]
    var prefix = []
    for (var i = 0; i < cameras.length; i++) {
      var c = cameras[i]
      var name = String(c.name).toLowerCase()
      if (c.id === q || name === q) return c
      if (name.indexOf(q) === 0) prefix.push(c)
    }
    return prefix.length === 1 ? prefix[0] : null
  }

  // ------------------------------------------------------------ commands

  function send(obj) {
    if (daemon.running) daemon.write(JSON.stringify(obj) + "\n")
  }

  function pushWatch() {
    send({ cmd: "watch", on: watching, interval: snapshotInterval })
  }

  function setWatching(key, on) {
    var next = {}
    for (var k in watchers) if (k !== key) next[k] = true
    if (on) next[key] = true
    var was = watching
    watchers = next
    if (watching !== was) pushWatch()
  }

  function openLive(id) {
    if (!id) return
    liveError = ""
    send({ cmd: "live", camera: id })
  }

  function reload() {
    send({ cmd: "reload" })
  }

  function setup() {
    openSetup()
    if (shell) shell.summon(pluginId, "{}")
  }

  function openSetup() {
    setupProbe = null
    setupSaved = null
    setupOpen = true
    setupStep("load", {})
  }

  function closeSetup() {
    setupOpen = false
    setupProbe = null
    setupSaved = null
  }

  function setupStep(op, fields) {
    if (!daemon.running) return
    var command = { cmd: "setup." + op }
    for (var k in fields) command[k] = fields[k]
    setupBusy = op
    send(command)
  }

  function probeHost(host) {
    setupSaved = null
    setupStep("probe", { host: host })
  }

  // fields: host, pin, fallbacks, user, password, otp
  function saveSetup(fields) {
    setupStep("save", fields)
  }

  function handleSetup(msg) {
    if (setupBusy === msg.op) setupBusy = ""
    if (msg.op === "load") setupLoaded = msg
    else if (msg.op === "probe") setupProbe = msg
    else if (msg.op === "save") {
      setupSaved = msg
      if (msg.ok) setupOpen = false
    }
  }

  function restart() {
    _backoff = 2000
    if (daemon.running) {
      _restartPending = true
      daemon.running = false
    } else {
      probe.running = true
    }
  }

  // ------------------------------------------------------------ daemon stream

  function setState(next, text) {
    status = next
    message = text || ""
  }

  function handleLine(line) {
    var msg
    try { msg = JSON.parse(line) } catch (e) { return }
    if (!msg || typeof msg !== "object") return
    switch (msg.t) {
    case "hello":
      if (msg.protocol !== protocol) {
        setState("outdated", "")
        return
      }
      if (watching) pushWatch()
      break
    case "status":
      version = msg.version ? String(msg.version) : version
      via = msg.via ? String(msg.via) : ""
      setState(String(msg.state), msg.message ? String(msg.message) : "")
      if (msg.state === "online") _backoff = 2000
      if (msg.state === "unconfigured" && !setupOpen) openSetup()
      break
    case "setup":
      handleSetup(msg)
      break
    case "cameras":
      handleCameras(msg.cameras instanceof Array ? msg.cameras : [])
      break
    case "snapshot":
      var snaps = {}
      for (var k in snapshots) snaps[k] = snapshots[k]
      snaps[String(msg.camera)] = Number(msg.seq) || 0
      snapshots = snaps
      break
    case "live":
      liveError = msg.ok ? "" : String(msg.message || "")
      break
    case "log":
      console.warn("stationeye: " + msg.message)
      break
    }
  }

  function handleCameras(list) {
    var clean = []
    var snaps = {}
    for (var i = 0; i < list.length && i < 64; i++) {
      var c = list[i]
      if (!c || typeof c !== "object") continue
      var id = String(c.id || "")
      if (!/^\d{1,9}$/.test(id)) continue
      clean.push({
        id: id,
        name: String(c.name || "").slice(0, 64),
        online: c.online === true,
        enabled: c.enabled !== false,
        model: String(c.model || "").slice(0, 64),
        snapshot: String(c.snapshot || "")
      })
      snaps[id] = Math.max(Number(c.seq) || 0, snapshots[id] || 0)
    }
    snapshots = snaps
    cameras = clean
  }

  function daemonExited(code) {
    if (_stopping) return
    if (_restartPending) {
      _restartPending = false
      probe.running = true
      return
    }
    if (status !== "outdated") setState("offline", "The stationeye daemon exited (" + code + "); restarting")
    retryTimer.interval = _backoff
    _backoff = Math.min(_backoff * 2, 30000)
    retryTimer.restart()
  }

  onSnapshotIntervalChanged: if (watching) Qt.callLater(pushWatch)

  // ------------------------------------------------------------ processes

  Process {
    id: probe
    command: ["python3", "-c", "import sys; sys.exit(sys.version_info < (3, 11))"]
    onExited: function(code) {
      if (code === 0) {
        root.setState("starting", "")
        daemon.running = true
        return
      }
      root.setState("missing", "")
      retryTimer.interval = 10000
      retryTimer.restart()
    }
  }

  Process {
    id: daemon
    command: ["python3", root.program, "watch"]
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.handleLine(line) } }
    stderr: SplitParser { onRead: function(line) { console.warn("stationeye: " + line) } }
    onExited: function(code) { root.setupBusy = ""; root.daemonExited(code) }
  }

  Timer {
    id: retryTimer
    repeat: false
    onTriggered: probe.running = true
  }

  FileView {
    path: root.shellConfigPath
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      // A half-written file keeps the previous settings until the next change.
      try { root.shellConfig = JSON.parse(text()) || {} } catch (e) {}
    }
  }

  ShellIpc {
    target: "io.github.makso-tm.stationeye"

    function toggle(): void { if (root.shell) root.shell.toggle(root.pluginId, "{}") }
    function live(camera: string): string {
      var c = root.findCamera(camera)
      if (!c) return "unknown camera: " + camera
      root.openLive(c.id)
      return "ok"
    }
    function reload(): string { root.reload(); return "ok" }
    function restart(): string { root.restart(); return "ok" }
    function setup(): string { root.setup(); return "ok" }
    function status(): string { return root.status + (root.message !== "" ? ": " + root.message : "") }
    function cameras(): string {
      return root.cameras.map(function(c, i) { return (i + 1) + ". " + c.name + (c.online ? "" : " (offline)") }).join("\n")
    }
  }

  Component.onCompleted: probe.running = true
  Component.onDestruction: {
    _stopping = true
    daemon.running = false
  }
}
