import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "Alerts.js" as Alerts
import "SetupLoad.js" as SetupLoad
import "Protocol.js" as Protocol
import "Settings.js" as Settings

// The long-lived half of the plugin. Runs `stationeye watch` (Python, straight from this
// folder), mirrors its JSON-lines stream into bindable state, and passes the panel's
// requests back to it. One instance serves the widget on every monitor.
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property string pluginId: "io.github.makso-tm.stationeye"
  readonly property int protocol: 6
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
  readonly property bool desktop: settings.desktop !== false
  readonly property var muted: settings.muted instanceof Array ? settings.muted.map(String) : []
  // How many events the panel lists; 0 hides the section.
  readonly property int recentLimit: settings.recentEvents === undefined || settings.recentEvents === null
    ? 5 : Math.max(0, Math.min(20, Math.round(Number(settings.recentEvents) || 0)))
  // Epoch ms; -1 silences until woken, anything in the past is inactive.
  readonly property real silencedUntil: Number(settings.silencedUntil) || 0
  property real now: Date.now()
  readonly property bool silenced: silencedUntil < 0 || silencedUntil > now

  // Omarchy's Do Not Disturb. Its notification server already files our notifications
  // straight into history while it is on; the icon stays calm too.
  property bool dnd: false

  // Surveillance Station's Home Mode, as the daemon last read it.
  property bool homeAvailable: false
  property bool homeOn: false
  property bool homeBusy: false
  property string homeError: ""
  property string eventError: ""    // why motion alerts are not coming, while online
  readonly property bool homeSilences: settings.homeModeSilences !== false
  readonly property bool homeQuiet: homeAvailable && homeOn && homeSilences
  readonly property bool eventLog: settings.eventLog === true
  // The camera wall (#61, #62): its grid, linger, and a monitor to pin it to.
  // "3x3": columns x rows, each 1–5.
  readonly property var wallGrid: {
    var m = /^\s*([1-5])\s*[x×]\s*([1-5])\s*$/.exec(String(settings.wallGrid || ""))
    return m ? [Number(m[1]), Number(m[2])] : [2, 2]
  }
  readonly property int wallLinger: settings.wallLingerSec === undefined || settings.wallLingerSec === null
    ? 30 : Math.max(0, Math.min(600, Math.round(Number(settings.wallLingerSec) || 0)))
  readonly property string wallMonitor: typeof settings.wallMonitor === "string" ? settings.wallMonitor.trim() : ""

  readonly property bool quiet: silenced || dnd || homeQuiet

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // ------------------------------------------------------------ daemon state
  // starting | missing | outdated | unconfigured | connecting | online | offline | auth | cert
  property string status: "starting"
  property string message: ""
  property string version: ""
  property string via: ""
  property var cameras: []
  property var snapshots: ({})   // camera id -> latest snapshot seq
  property string liveError: ""
  signal recordingOpened()
  // Recordings being downloaded: event id -> percent (-1 when the size is unknown).
  property var loading: ({})
  property var watchers: ({})

  // ------------------------------------------------------------ events
  property var active: ({})      // event id -> event still recording
  property var history: []      // events, newest first (at most 20)
  property int unseen: 0         // events since the panel was last open
  property string lastAlertCamera: ""
  readonly property var recent: history.slice(0, recentLimit)
  // Camera id -> true while something is happening there (tile badges).
  readonly property var activeCameras: Alerts.activeCameras(active)
  // The same without muted cameras: these light up the bar.
  readonly property var alertingCameras: Alerts.alertingCameras(active, muted)
  readonly property bool alerting: Object.keys(alertingCameras).length > 0
  readonly property string alertCamera: Alerts.firstCamera(alertingCameras)

  // ------------------------------------------------------------ setup form
  property bool setupOpen: false
  property string setupBusy: ""     // "" | load | probe | save
  property var setupLoaded: null
  // The form asked for the saved settings and has not had them yet.
  property bool setupLoadPending: false
  property bool setupFirstLoad: false   // no load answer yet since the form opened
  // The form waits for the saved settings before taking input, so nothing typed is
  // replaced when they arrive, also while the daemon restarts: a new daemon's hello asks
  // for them again, and without a daemon the form could not find or save anything anyway.
  readonly property bool setupLoading: SetupLoad.waitsForSettings(setupFirstLoad)
  property var setupProbe: null
  property var setupSaved: null

  readonly property bool online: status === "online"
  readonly property bool watching: Object.keys(watchers).length > 0
  readonly property int onlineCount: {
    var n = 0
    for (var i = 0; i < cameras.length; i++) if (cameras[i].online) n++
    return n
  }

  // The running daemon's hello named another protocol; cleared by a compatible hello.
  property bool _protocolMismatch: false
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

  // Returns whether the command was written, so IPC can report a dropped one.
  function send(obj) {
    if (!Protocol.canSend(daemon.running, _protocolMismatch)) return false
    daemon.write(JSON.stringify(obj) + "\n")
    return true
  }

  // What an IPC command reports after asking the daemon for something.
  function ipcResult(sent) {
    return Protocol.commandResult(sent, _protocolMismatch)
  }

  function isMuted(id) {
    return muted.indexOf(String(id)) >= 0
  }

  function kindLabel(kind) {
    return strings.t(kind === "motion" ? "kind.motion" : "kind.event")
  }

  function pushAlerts() {
    send({
      cmd: "alerts",
      desktop: desktop,
      silenced: silenced || homeQuiet,
      muted: daemonMutes,
      camerasRev: camerasRev,
      log: eventLog,
      labels: { motion: strings.t("kind.motion"), event: strings.t("kind.event") }
    })
  }

  function updateSettings(patch) {
    if (!shell) return
    var next = {}
    for (var k in settings) if (k !== "id") next[k] = settings[k]
    for (var p in patch) next[p] = patch[p]
    shell.updateEntryInline(pluginId, next)
  }

  // One setting from the panel's settings view (#67), within the schema's limits.
  function setSetting(key, value) {
    var c = Settings.clean(key, value)
    if (!c.ok) return false
    var patch = {}
    patch[key] = c.value
    updateSettings(patch)
    return true
  }

  function toggleMuted(id) {
    updateSettings({ muted: Alerts.toggledMutes(muted, id) })
  }

  // minutes <= 0 silences until woken.
  function silence(minutes) {
    now = Date.now()
    var m = Number(minutes) || 0
    updateSettings({ silencedUntil: m > 0 ? now + m * 60000 : -1 })
  }

  function resume() {
    now = Date.now()
    updateSettings({ silencedUntil: 0 })
  }

  function toggleSilence() {
    if (silenced) resume()
    else silence(0)
  }

  function setHome(on) {
    if (!homeAvailable || homeBusy) return
    homeBusy = true
    homeError = ""
    send({ cmd: "home", on: on === true })
  }

  function toggleHome() {
    setHome(!homeOn)
  }

  function setLoading(id, percent) {
    var next = {}
    for (var k in loading) if (k !== id) next[k] = loading[k]
    if (percent !== undefined) next[id] = percent
    loading = next
  }

  // A finished event plays its recording; one still recording opens the live feed.
  function play(eventId) {
    var id = String(eventId || "")
    if (!/^\d{1,12}$/.test(id)) return false
    liveError = ""
    return send({ cmd: "play", event: id })
  }

  function playCamera(cameraId) {
    var id = String(cameraId || "")
    if (!/^\d{1,9}$/.test(id)) return
    liveError = ""
    send({ cmd: "play", camera: id })
  }

  function playLatest() {
    if (history.length > 0) play(history[0].id)
  }

  function openLatest() {
    var id = alertCamera || lastAlertCamera || (history.length > 0 ? history[0].camera : "")
    if (id === "" && cameras.length > 0) id = cameras[0].id
    return openLive(id)
  }

  function pushWatch() {
    var msg = { cmd: "watch", on: watching, interval: snapshotInterval }
    // Only the stills an open panel shows are refreshed (#60); until a panel has said
    // which, the daemon refreshes all of them.
    if (Object.keys(shownBy).length > 0) msg.cameras = shownCameras
    send(msg)
  }

  function setWatching(key, on) {
    var next = {}
    for (var k in watchers) if (k !== key) next[k] = true
    if (on) next[key] = true
    var was = watching
    watchers = next
    if (!on && shownBy[key] !== undefined) setShown(key, null)
    // A panel that opens shows nothing yet as far as the daemon knows: until it reports
    // its tiles (a moment later), no still of a hidden camera is fetched (#73).
    if (on && shownBy[key] === undefined) {
      var shown = {}
      for (var s in shownBy) shown[s] = shownBy[s]
      shown[key] = []
      shownBy = shown
    }
    if (watching) unseen = 0
    if (watching !== was) pushWatch()
  }

  // The cameras whose tiles each open panel shows (one panel per bar), keyed like watchers;
  // null forgets a panel.
  property var shownBy: ({})
  readonly property var shownCameras: {
    var all = []
    for (var k in shownBy)
      for (var i = 0; i < shownBy[k].length; i++)
        if (all.indexOf(shownBy[k][i]) < 0) all.push(shownBy[k][i])
    return all
  }
  function setShown(key, ids) {
    var next = {}
    for (var k in shownBy) if (k !== key) next[k] = shownBy[k]
    if (ids) next[key] = ids.map(String)
    if (JSON.stringify(next) === JSON.stringify(shownBy)) return
    shownBy = next
    if (watching) pushWatch()
  }

  // ------------------------------------------------------------ camera wall
  // What the daemon last said about the wall of live feeds.
  property bool wallOpen: false
  property string wallMode: ""      // all | motion while open
  property bool wallBusy: false
  property int wallPage: 0
  property int wallPages: 1
  property string wallError: ""

  // `screenName` is the monitor of the bar whose panel asked; a pinned monitor that is
  // connected wins, else that one, else the daemon takes the focused monitor.
  function wallCommand(action, screenName) {
    var monitors = []
    if (wallMonitor !== "") monitors.push(wallMonitor)
    if (screenName) monitors.push(String(screenName))
    wallError = ""
    if (action !== "close" && action !== "update") wallBusy = true
    if (action !== "close") _wallSentKey = _wallSettingsKey
    var sent = send({ cmd: "wall", action: action, grid: wallGrid, monitors: monitors,
                      linger: wallLinger, waiting: strings.t("wall.waiting") })
    if (!sent) wallBusy = false
    return sent
  }
  function openWall(screenName) { return wallCommand("open", screenName) }
  // An open wall takes new settings in place (#75).
  readonly property string _wallSettingsKey: wallGrid.join("x") + "/" + wallLinger
  property string _wallSentKey: ""      // the settings the last wall command carried
  on_WallSettingsKeyChanged: if (wallOpen) wallCommand("update", "")
  function openMotionWall(screenName) { return wallCommand("motion", screenName) }
  function closeWall() { return wallCommand("close", "") }
  function toggleWall(screenName) { return wallOpen ? closeWall() : openWall(screenName) }
  function stepWall(delta, screenName) { return wallCommand(delta < 0 ? "prev" : "next", screenName) }

  function openLive(id) {
    if (!id) return false
    liveError = ""
    return send({ cmd: "live", camera: id })
  }

  function reload() {
    return send({ cmd: "reload" })
  }

  function setup() {
    openSetup()
    if (shell) shell.summon(pluginId, "{}")
  }

  function openSetup() {
    // The restart prompt comes first: an incompatible daemon cannot load the form.
    if (!Protocol.opensSetup(_protocolMismatch)) return
    // Asked again while open (#34): only bring it forward, keeping the NAS check and the edits.
    if (!SetupLoad.startsOpening(setupOpen)) return
    setupProbe = null
    setupSaved = null
    setupFirstLoad = true
    setupOpen = true
    setupLoadPending = true
    setupStep("load", {})
  }

  function closeSetup() {
    setupOpen = false
    setupLoadPending = false
    setupProbe = null
    setupSaved = null
  }

  function setupStep(op, fields) {
    if (!Protocol.canSend(daemon.running, _protocolMismatch)) return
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
    if (msg.op === "load") {
      // A late answer after the form was closed changes nothing (#39).
      var outcome = SetupLoad.loadOutcome(setupOpen, setupFirstLoad, setupLoaded, msg)
      if (!setupOpen) return
      setupLoadPending = false
      setupFirstLoad = false
      // A new object, so every form restores its fields; the saved address is checked once
      // here rather than by each form bound to the service (#39).
      if (outcome.apply) setupLoaded = msg
      if (outcome.probeHost !== "") probeHost(outcome.probeHost)
    }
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
    if (!Protocol.accepts(_protocolMismatch, msg.t)) return
    switch (msg.t) {
    case "hello":
      _protocolMismatch = Protocol.mismatchAfterHello(protocol, msg)
      if (_protocolMismatch) {
        closeSetup()   // the form would hide the restart prompt
        setupBusy = ""
        setState("outdated", "")
        return
      }
      if (status === "outdated") setState("starting", "")   // until its first status
      wallOpen = false     // a new daemon has no wall; the old one closed its own
      wallBusy = false
      pushAlerts()
      if (watching) pushWatch()
      if (SetupLoad.needsReload(setupOpen, setupLoadPending)) setupStep("load", {})
      break
    case "status":
      version = msg.version ? String(msg.version) : version
      via = msg.via ? String(msg.via) : ""
      // A new connection sends its event history afresh; drop what came before,
      // which may be from another NAS or still marked as recording.
      if (msg.state === "connecting") {
        active = ({})
        history = []
        eventError = ""
      }
      setState(String(msg.state), msg.message ? String(msg.message) : "")
      if (msg.state === "online") _backoff = 2000
      else { homeAvailable = false; homeBusy = false }
      if (msg.state === "unconfigured" && !setupOpen) openSetup()
      break
    case "setup":
      handleSetup(msg)
      break
    case "cameras":
      handleCameras(msg.cameras instanceof Array ? msg.cameras : [])
      // Always answer a new list with the mutes for it: the daemon holds alerts of cameras
      // new to the list until then (#56).
      camerasRev = Math.max(0, Math.round(Number(msg.rev) || 0))
      Qt.callLater(pushAlerts)
      break
    case "snapshot":
      var snaps = {}
      for (var k in snapshots) snaps[k] = snapshots[k]
      snaps[String(msg.camera)] = Number(msg.seq) || 0
      snapshots = snaps
      break
    case "event":
      handleEvent(msg)
      break
    case "home":
      homeAvailable = msg.available === true
      homeOn = msg.on === true
      homeBusy = false
      homeError = typeof msg.message === "string" ? msg.message.slice(0, 300) : ""
      break
    case "events":
      eventError = msg.ok === true ? "" : String(msg.message || "unknown error").slice(0, 300)
      break
    case "live":
      liveError = msg.ok ? "" : String(msg.message || "")
      break
    case "wall":
      wallBusy = false
      wallOpen = msg.open === true
      wallMode = wallOpen && msg.mode === "motion" ? "motion" : (wallOpen ? "all" : "")
      wallPage = Math.max(0, Math.round(Number(msg.page) || 0))
      wallPages = Math.max(1, Math.round(Number(msg.pages) || 1))
      wallError = typeof msg.message === "string" ? msg.message.slice(0, 300) : ""
      // Settings changed while the wall was opening went out with nothing to apply them
      // to: send them once now (#79).
      if (wallOpen && _wallSentKey !== _wallSettingsKey) wallCommand("update", "")
      break
    case "play":
      var pid = /^\d{1,12}$/.test(String(msg.id || "")) ? String(msg.id) : ""
      if (msg.phase === "loading" && pid !== "") {
        setLoading(pid, Math.max(-1, Math.min(100, Math.round(Number(msg.percent)))))
      } else {
        if (pid !== "") setLoading(pid)
        if (msg.phase === "open") recordingOpened()
        liveError = msg.phase === "error" ? String(msg.message || "").slice(0, 300) : ""
      }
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

  // Newest first by start time, one entry per event, at most 20.
  function remember(ev) {
    var list = history.filter(function(e) { return e.id !== ev.id })
    var i = 0
    while (i < list.length && list[i].start > ev.start) i++
    list.splice(i, 0, ev)
    if (list.length > 20) list.length = 20
    history = list
  }

  function handleEvent(msg) {
    var id = String(msg.id || "")
    var cam = String(msg.camera || "")
    if (!/^\d{1,12}$/.test(id) || !/^\d{1,9}$/.test(cam)) return
    var ev = {
      id: id,
      camera: cam,
      kind: msg.kind === "motion" ? "motion" : "event",
      start: Number(msg.start) || 0,
      end: msg.end ? Number(msg.end) || 0 : 0
    }
    var next = {}
    for (var k in active) if (k !== id) next[k] = active[k]
    if (msg.phase === "start") next[id] = ev
    active = next
    remember(ev)
    if (msg.phase !== "start" || msg.seed === true) return
    if (isMuted(cam)) return
    lastAlertCamera = cam
    if (!watching && !quiet) unseen++
  }

  function daemonExited(code) {
    active = ({})
    loading = ({})
    homeAvailable = false
    homeBusy = false
    wallOpen = false
    wallBusy = false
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
  onDesktopChanged: Qt.callLater(pushAlerts)
  // Sent again when a mute or the listed cameras change what the daemon must apply (#51).
  property int camerasRev: 0     // the daemon's camera list the mutes below are for
  readonly property var daemonMutes: Alerts.daemonMutes(muted, cameras)
  readonly property string _daemonMutesKey: daemonMutes.join(",")
  on_DaemonMutesKeyChanged: Qt.callLater(pushAlerts)
  onSilencedChanged: Qt.callLater(pushAlerts)
  onHomeQuietChanged: Qt.callLater(pushAlerts)
  onEventLogChanged: Qt.callLater(pushAlerts)

  // ------------------------------------------------------------ processes

  Process {
    id: probe
    command: ["python3", "-c", "import sys; sys.exit(sys.version_info < (3, 11))"]
    onExited: function(code) {
      if (code === 0) {
        // Still "outdated" until the new process sends a compatible hello.
        root.setState(Protocol.startState(root._protocolMismatch), "")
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

  // Wakes at the end of a timed silence so `silenced` flips back on its own.
  Timer {
    running: root.silencedUntil > root.now
    interval: Math.max(1000, Math.min(60000, root.silencedUntil - root.now))
    repeat: true
    onTriggered: root.now = Date.now()
  }

  FileView {
    path: root.home + "/.local/state/omarchy/notifications/quiet.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.dnd = JSON.parse(text()).dnd === true } catch (e) { root.dnd = false }
    }
    onLoadFailed: root.dnd = false
  }

  ShellIpc {
    target: "io.github.makso-tm.stationeye"

    function toggle(): void {
      if (!root.shell) return
      if (root.shell.isPluginOpen(root.pluginId)) root.shell.hide(root.pluginId)
      else root.shell.summon(root.pluginId, "{}")
    }
    function live(camera: string): string {
      var blocked = Protocol.ipcBlocked(root._protocolMismatch)
      if (blocked !== "") return blocked
      var c = root.findCamera(camera)
      if (!c) return "unknown camera: " + camera
      return root.ipcResult(root.openLive(c.id))
    }
    // open | motion | close | toggle (the default) | next | prev | status
    function wall(action: string): string {
      var blocked = Protocol.ipcBlocked(root._protocolMismatch)
      if (blocked !== "") return blocked
      if (action === "status")
        return !root.wallOpen ? "closed" : root.wallMode === "motion" ? "motion" : "page " + (root.wallPage + 1) + "/" + root.wallPages
      if (action === "open") return root.ipcResult(root.openWall(""))
      if (action === "motion") return root.ipcResult(root.openMotionWall(""))
      if (action === "close") return root.ipcResult(root.closeWall())
      if (action === "next" || action === "prev") {
        if (!root.wallOpen) return "closed"
        return root.ipcResult(root.stepWall(action === "prev" ? -1 : 1, ""))
      }
      if (action === "toggle" || action === "") return root.ipcResult(root.toggleWall(""))
      return "unknown action: " + action
    }
    // For key bindings, which call without arguments.
    function toggleWall(): string { return wall("toggle") }
    function nextWallPage(): string { return wall("next") }
    function toggleMotionWall(): string { return root.wallOpen && root.wallMode === "motion" ? wall("close") : wall("motion") }
    function reload(): string { return root.ipcResult(root.reload()) }
    function latest(): string { return root.ipcResult(root.openLatest()) }
    function play(event: string): string { return root.ipcResult(root.play(event)) }
    function playLatest(): string {
      var blocked = Protocol.ipcBlocked(root._protocolMismatch)
      if (blocked !== "") return blocked
      if (root.history.length === 0) return "no events"
      return root.ipcResult(root.play(root.history[0].id))
    }
    function silence(minutes: string): string { root.silence(minutes); return "ok" }
    function resume(): string { root.resume(); return "ok" }
    function homeMode(state: string): string {
      if (!root.homeAvailable) return "unavailable"
      if (state === "on") root.setHome(true)
      else if (state === "off") root.setHome(false)
      else if (state === "toggle" || state === "") root.toggleHome()
      else return root.homeOn ? "on" : "off"
      return "ok"
    }
    function toggleHome(): string { return homeMode("toggle") }
    function toggleSilence(): string { root.toggleSilence(); return root.silenced ? "silenced" : "alerting" }
    function restart(): string { root.restart(); return "ok" }
    function setup(): string { root.setup(); return root.ipcResult(root.setupOpen) }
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
