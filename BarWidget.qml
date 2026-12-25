import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Alerts.js" as Alerts
import "CameraGrid.js" as CameraGrid
import "ShownTiles.js" as ShownTiles

// The bar half of the plugin: the camera icon, and the panel it opens with a grid of
// camera stills, the connection state, and the connect form. All state lives in
// Service.qml; each monitor's copy of this widget reads it.
Panel {
  id: root
  moduleName: "io.github.makso-tm.stationeye"
  manageIpc: false

  readonly property string pluginId: "io.github.makso-tm.stationeye"
  readonly property var service: bar && bar.shell ? bar.shell.serviceFor(pluginId) : null
  readonly property string watchKey: "panel-" + Math.random().toString(36).slice(2)

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // ------------------------------------------------------------ service mirror
  readonly property string status: service ? service.status : "starting"
  readonly property bool online: status === "online"
  readonly property var cameras: service ? service.cameras : []
  readonly property var snapshots: service ? service.snapshots : ({})
  readonly property bool setupOpen: service ? service.setupOpen : false
  // The settings view (#67), per panel; the connect form opens over it.
  property bool settingsOpen: false
  readonly property bool formOpen: setupOpen || settingsOpen
  readonly property int onlineCount: service ? service.onlineCount : 0
  readonly property bool problem: ["missing", "outdated", "offline", "auth", "cert"].indexOf(status) >= 0
  readonly property var recent: service ? service.recent : []
  readonly property var activeCameras: service ? service.activeCameras : ({})
  readonly property bool alerting: service ? service.alerting : false
  readonly property bool silenced: service ? service.silenced : false
  readonly property bool dnd: service ? service.dnd : false
  readonly property bool homeAvailable: service ? service.homeAvailable : false
  readonly property bool homeOn: service ? service.homeOn : false
  readonly property bool homeQuiet: service ? service.homeQuiet : false
  readonly property bool quiet: silenced || dnd || homeQuiet
  readonly property int unseen: service ? service.unseen : 0
  // Something is happening right now and nothing asks for quiet.
  readonly property bool hot: online && alerting && !quiet

  readonly property string silenceUntilText: service && silenced && service.silencedUntil > 0
    ? clock(service.silencedUntil) : ""

  function clock(ms) {
    if (!ms) return ""
    return new Date(ms).toLocaleTimeString(Qt.locale(Commons.I18n.formatLocale), "HH:mm")
  }

  function cameraName(id) {
    var c = service ? service.camera(id) : null
    return c ? c.name : ""
  }

  function kindLabel(kind) {
    return strings.t(kind === "motion" ? "kind.motion" : "kind.event")
  }

  readonly property string alertText: {
    if (!service || !alerting) return ""
    var cams = []
    for (var id in service.alertingCameras) cams.push(cameraName(id))
    return strings.t("kind.motion") + " · " + cams.join(", ")
  }

  readonly property string statusTitle: online ? "" : strings.t("status." + status)

  readonly property string actionLabel: {
    if (formOpen) return ""
    switch (status) {
    case "outdated":
    case "missing": return strings.t("action.restart")
    case "unconfigured":
    case "auth":
    case "cert": return strings.t("action.setup")
    case "offline": return strings.t("action.retry")
    default: return ""
    }
  }

  // The daemon's own words (English diagnostics) where they add something to the title.
  readonly property string statusDetail: service && problem ? service.message : ""

  readonly property string heroMeta: {
    if (!online) return statusTitle
    if (alerting) return alertText
    if (dnd) return strings.t("hero.dnd")
    if (homeOn) return strings.t("hero.home")
    var parts = []
    if (service && service.version !== "") parts.push(strings.t("hero.version").arg(service.version))
    if (service && service.via !== "") parts.push(strings.t("hero.via").arg(service.via))
    return parts.join(" · ")
  }

  readonly property string tooltip: Alerts.tooltip({
    online: online,
    alerting: alerting,
    unseen: unseen,
    silenced: silenced,
    homeOn: homeOn,
    eventError: service ? service.eventError : ""
  }, function(key) {
    switch (key) {
    case "status": return strings.t("tooltip.status").arg(statusTitle)
    case "alert": return strings.t("tooltip.status").arg(alertText)
    case "online": return strings.tn("tooltip.online", cameras.length).arg(Commons.I18n.formatNumber(onlineCount)).arg(Commons.I18n.formatNumber(cameras.length))
    case "unseen": return strings.tn("tooltip.unseen", unseen).arg(Commons.I18n.formatNumber(unseen))
    default: return strings.t("tooltip." + key)
    }
  })

  function runAction() {
    if (!service || actionLabel === "") return
    if (status === "offline") service.reload()
    else if (status === "outdated" || status === "missing") service.restart()
    else service.openSetup()
  }

  // ------------------------------------------------------------ grid geometry
  // Fewer, larger tiles when they fit; up to five columns of smaller ones when the grid
  // would not fit the bar's monitor (#59). Beyond that the panel scrolls.
  readonly property int gridGap: Style.space(8)
  readonly property var tileWidths: ({ 2: Style.space(232), 3: Style.space(196), 4: Style.space(172), 5: Style.space(150) })
  readonly property real panelChrome: panel.padding * 2 + Border.left(panel.borderSpec) + Border.right(panel.borderSpec)
  readonly property real gridMaxWidth: panel.availableCardWidth - panelChrome
  readonly property real gridMaxHeight: panel.availableCardHeight - panel.verticalContentInset - nonGridHeight
  readonly property int columns: CameraGrid.columns(cameras.length, gridMaxWidth, gridMaxHeight, tileWidths, gridGap)
  readonly property int panelWidth: CameraGrid.width(columns, tileWidths, gridGap)
  // The height of everything in the panel but the grid. Measured after layout rather than
  // bound, since the grid's width changes the other sections' wrapping. While the panel is
  // open it only grows, so a column change can never flip back and forth.
  property real nonGridHeight: 0
  function measureNonGrid() {
    var h = column.implicitHeight - (tileGrid.visible ? tileGrid.height : 0)
    if (h - nonGridHeight >= 1 || (!opened && nonGridHeight - h >= 1)) nonGridHeight = h
  }
  readonly property real tileWidth: Math.floor((column.width - (columns - 1) * gridGap) / columns)

  // ------------------------------------------------------------ shown tiles
  // The cameras whose tiles are in view, so the daemon refreshes only those (#60). Sent a
  // moment after scrolling settles; nothing while the tiles are hidden.
  function shownCameraIds() {
    if (!opened || formOpen || sections.indexOf("tiles") < 0 || !panelFlick || panelFlick.height <= 0) return []
    var shown = ShownTiles.indices(cameras.length, columns, tileGrid.y, Math.round(tileWidth * 9 / 16),
                                   gridGap, panelFlick.contentY, panelFlick.contentY + panelFlick.height)
    return shown.map(function(i) { return cameras[i].id })
  }
  function scheduleShown() { if (opened) shownTimer.restart() }

  Timer {
    id: shownTimer
    interval: 300
    onTriggered: if (root.service && root.opened) root.service.setShown(root.watchKey, root.shownCameraIds())
  }
  Connections {
    target: panelFlick
    function onContentYChanged() { root.scheduleShown() }
    function onHeightChanged() { root.scheduleShown() }
  }
  onColumnsChanged: scheduleShown()
  onCamerasChanged: scheduleShown()

  // ------------------------------------------------------------ keyboard cursor
  readonly property var silenceOptions: [
    { key: "silence.30", minutes: 30 },
    { key: "silence.60", minutes: 60 },
    { key: "silence.480", minutes: 480 },
    { key: "silence.0", minutes: 0 }
  ]

  readonly property var sections: {
    var list = []
    if (formOpen) return list
    if (actionLabel !== "") list.push("action")
    if (online && homeAvailable) list.push("home")
    if (online) list.push("silence")
    // An open wall can always be closed from here, also while the NAS is away (#74).
    if ((online && onlineCount > 0) || wallOpen) list.push("wall")
    if (online && cameras.length > 0) list.push("tiles")
    if (recent.length > 0) list.push("events")
    if (status !== "starting") list.push("settings")
    return list
  }
  property bool cursorActive: false
  property string section: "tiles"
  property int tileIndex: 0
  property int silenceIndex: 0
  property int eventIndex: 0
  property int wallIndex: 0

  // ------------------------------------------------------------ camera wall
  readonly property bool wallOpen: service ? service.wallOpen : false
  readonly property bool motionWall: wallOpen && service !== null && service.wallMode === "motion"
  readonly property var wallActions: !wallOpen ? ["open", "motion"]
    : (online && !motionWall && service && service.wallPages > 1 ? ["prev", "next", "close"] : ["close"])
  readonly property string screenName: panel.screen ? String(panel.screen.name || "") : ""

  // Opening or paging closes the panel so the wall shows.
  function runWall(action) {
    if (!service) return
    if (action === "close") { service.closeWall(); return }
    if (!online) return
    close()
    if (action === "open") service.openWall(screenName)
    else if (action === "motion") service.openMotionWall(screenName)
    else service.stepWall(action === "prev" ? -1 : 1, screenName)
  }

  function clampIndexes() {
    tileIndex = Math.max(0, Math.min(cameras.length - 1, tileIndex))
    silenceIndex = Math.max(0, Math.min(silenceOptions.length - 1, silenceIndex))
    eventIndex = Math.max(0, Math.min(recent.length - 1, eventIndex))
    wallIndex = Math.max(0, Math.min(wallActions.length - 1, wallIndex))
  }

  function ensureCursor() {
    if (sections.length === 0) { cursorActive = false; return }
    if (sections.indexOf(section) < 0) section = sections.indexOf("tiles") >= 0 ? "tiles" : sections[0]
    clampIndexes()
  }

  function setCursor(name, i) {
    cursorActive = true
    section = name
    if (name === "tiles") tileIndex = i
    else if (name === "silence") silenceIndex = i
    else if (name === "events") eventIndex = i
    else if (name === "wall") wallIndex = i
  }

  function moveSection(delta) {
    var i = sections.indexOf(section) + delta
    if (i < 0 || i >= sections.length) return
    var from = section
    section = sections[i]
    if (section === "tiles" && from !== "tiles") tileIndex = delta > 0 ? 0 : cameras.length - 1
    if (section === "events" && from !== "events") eventIndex = delta > 0 ? 0 : recent.length - 1
    clampIndexes()
  }

  function moveCursor(dx, dy) {
    ensureCursor()
    if (!cursorActive) { cursorActive = true; return }
    if (section === "silence") {
      if (dx !== 0) silenceIndex = Math.max(0, Math.min(silenceOptions.length - 1, silenceIndex + dx))
      else moveSection(dy)
      return
    }
    if (section === "wall") {
      if (dx !== 0) wallIndex = Math.max(0, Math.min(wallActions.length - 1, wallIndex + dx))
      else moveSection(dy)
      return
    }
    if (section === "events") {
      if (dy === 0) return
      var ne = eventIndex + dy
      if (ne >= 0 && ne < recent.length) eventIndex = ne
      else moveSection(dy)
      return
    }
    if (section !== "tiles") { if (dy !== 0) moveSection(dy); return }
    var i = tileIndex
    var n = cameras.length
    if (dx !== 0) {
      var nx = i + dx
      if (nx >= 0 && nx < n && Math.floor(nx / columns) === Math.floor(i / columns)) tileIndex = nx
      return
    }
    var ny = i + dy * columns
    if (ny >= 0 && ny < n) { tileIndex = ny; return }
    if (dy > 0 && Math.floor(i / columns) < Math.floor((n - 1) / columns)) { tileIndex = n - 1; return }
    moveSection(dy)
  }

  function activateCursor() {
    if (!service) return
    if (section === "action") runAction()
    else if (section === "home") { if (service) service.toggleHome() }
    else if (section === "silence") chooseSilence(silenceOptions[silenceIndex])
    else if (section === "wall") runWall(wallActions[wallIndex])
    else if (section === "tiles") openCamera(tileIndex)
    else if (section === "events" && recent[eventIndex]) openEvent(recent[eventIndex])
    else if (section === "settings") settingsOpen = true
  }

  function chooseSilence(option) {
    if (!service || !option) return
    if (option.minutes === 0 && silenced && service.silencedUntil < 0) service.resume()
    else service.silence(option.minutes)
  }

  function muteCursorCamera() {
    if (service && cursorActive && section === "tiles" && cameras[tileIndex]) service.toggleMuted(cameras[tileIndex].id)
  }

  function openCamera(i) {
    if (cameras[i]) showCamera(cameras[i].id)
  }

  // The panel holds keyboard focus while open, and Hyprland won't hand focus to a window
  // that maps underneath it. Close first so the player gets focus.
  // A finished event plays its recording (the panel closes once mpv opens); one still
  // recording opens the live feed.
  function openEvent(ev) {
    if (!service || !ev || !online) return
    if (!ev.end) showCamera(ev.camera)
    else service.play(ev.id)
  }

  function playCursor() {
    if (!service || !online || !cursorActive) return
    if (section === "events" && recent[eventIndex]) openEvent(recent[eventIndex])
    else if (section === "tiles" && cameras[tileIndex]) service.playCamera(cameras[tileIndex].id)
  }

  Connections {
    target: root.service
    function onRecordingOpened() { root.close() }
  }

  function showCamera(id) {
    if (!service || !id || !online) return
    close()
    service.openLive(id)
  }

  function scrollIntoView(item) {
    if (!item || !panelFlick) return
    var p = item.mapToItem(panelFlick.contentItem, 0, 0)
    if (p.y < panelFlick.contentY) panelFlick.contentY = p.y
    else if (p.y + item.height > panelFlick.contentY + panelFlick.height)
      panelFlick.contentY = Math.min(panelFlick.contentHeight - panelFlick.height, p.y + item.height - panelFlick.height)
  }

  readonly property Item focusItem: setupOpen ? setupForm.initialFocusItem
    : (settingsOpen ? settingsForm.initialFocusItem : keyCatcher)

  function focusContent() {
    Qt.callLater(function() { root.focusItem.forceActiveFocus() })
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onOpenedChanged: {
    if (service) service.setWatching(watchKey, opened)
    scheduleShown()
    Qt.callLater(measureNonGrid)
    if (!opened) { settingsOpen = false; return }
    cursorActive = false
    if (panelFlick) panelFlick.contentY = 0
    focusContent()
  }
  onSettingsOpenChanged: {
    if (opened) focusContent()
    if (panelFlick) panelFlick.contentY = 0
    scheduleShown()
  }
  onSetupOpenChanged: {
    if (opened) focusContent()
    scheduleShown()
  }
  onSectionsChanged: {
    if (cursorActive) ensureCursor()
    scheduleShown()
  }
  Component.onDestruction: if (service) service.setWatching(watchKey, false)

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // md-motion_sensor while something moves, md-motion_sensor_off when silenced,
    // md-home while Home Mode keeps alerts quiet, md-cctv while connected or connecting,
    // md-cctv_off otherwise.
    text: root.hot ? "\u{F0D91}"
      : (root.online && root.silenced ? "\u{F1435}"
      : (root.online && root.homeQuiet ? "\u{F02DC}"
      : (root.online || root.status === "connecting" || root.status === "starting" ? "\u{F07AE}" : "\u{F185F}")))
    labelText: root.online && root.unseen > 0 && !root.hot ? Commons.I18n.formatNumber(root.unseen) : ""
    dimmed: !root.online
    active: root.problem || root.hot
    tooltipText: root.tooltip
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) { if (root.service) root.service.openLatest() }
      else if (buttonCode === Qt.MiddleButton) { if (root.service) root.service.toggleSilence() }
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: root.focusItem
    contentWidth: panel.fittedContentWidth(root.panelWidth + root.panelChrome)
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: root.formOpen
      onMoveRequested: function(dx, dy) { root.moveCursor(dx, dy) }
      // Enter with no cursor yet goes straight to the fix when there is one.
      onActivateRequested: {
        if (root.cursorActive) root.activateCursor()
        else root.runAction()
      }
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t) {
        if (!root.service) return
        if (t >= "1" && t <= "9") root.openCamera(Number(t) - 1)
        else if (t === "r" || t === "R") root.service.reload()
        else if (t === "s" || t === "S") root.service.toggleSilence()
        else if (t === "m" || t === "M") root.muteCursorCamera()
        else if (t === "h" || t === "H") root.service.toggleHome()
        else if (t === "p" || t === "P") root.playCursor()
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: panelFlick.width
          spacing: Style.space(12)
          onImplicitHeightChanged: Qt.callLater(root.measureNonGrid)

          PanelHero {
            width: parent.width
            title: strings.t("title")
            meta: root.heroMeta
            detail: root.online && root.cameras.length > 0
              ? Commons.I18n.formatNumber(root.onlineCount) + "/" + Commons.I18n.formatNumber(root.cameras.length) : ""
            foreground: root.foreground
            fontFamily: root.fontFamily
            iconComponent: Component {
              Text {
                textFormat: Text.PlainText
                text: root.hot ? "\u{F0D91}" : (root.online && root.silenced ? "\u{F1435}" : (root.online ? "\u{F07AE}" : "\u{F185F}"))
                color: root.hot ? root.urgent : (root.online ? root.foreground : root.dim)
                font.family: root.fontFamily
                font.pixelSize: Style.space(30)
              }
            }
            trailingControl: Component {
              ToggleSwitch {
                visible: root.online
                checked: !root.silenced
                foreground: root.foreground
                hasCursor: false
                onToggled: if (root.service) root.service.toggleSilence()
              }
            }
          }

          SetupForm {
            id: setupForm
            visible: root.setupOpen
            width: parent.width
            service: root.service
            strings: strings
            foreground: root.foreground
            dim: root.dim
            urgent: root.urgent
            fontFamily: root.fontFamily
            onCloseRequested: root.close()
          }

          SettingsForm {
            id: settingsForm
            visible: root.settingsOpen && !root.setupOpen
            width: parent.width
            service: root.service
            strings: strings
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            onCloseRequested: root.settingsOpen = false
          }

          // ---------- Not connected: what's wrong and the one thing that fixes it ----------
          Column {
            visible: root.actionLabel !== ""
            width: parent.width
            spacing: Style.spacing.lg

            Text {
              visible: root.statusDetail !== ""
              width: parent.width
              textFormat: Text.PlainText
              text: root.statusDetail
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            }

            Button {
              text: root.actionLabel
              selected: true
              bordered: true
              hasCursor: root.cursorActive && root.section === "action"
              foreground: root.foreground
              fontFamily: root.fontFamily
              fontSize: Style.font.bodySmall
              horizontalPadding: Style.space(18)
              onClicked: root.runAction()
              onHovered: function(isHovered) { if (isHovered) root.setCursor("action", 0) }
            }
          }

          // ---------- Home Mode ----------
          CursorSurface {
            id: homeRow
            visible: root.sections.indexOf("home") >= 0
            width: parent.width
            implicitHeight: Style.spacing.popupRowHeight
            hasCursor: root.cursorActive && root.section === "home"
            foreground: root.foreground

            Text {
              id: homeGlyph
              anchors.left: parent.left
              anchors.leftMargin: Style.spacing.rowPaddingX
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: "\u{F02DC}"
              color: root.homeOn ? root.foreground : root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
            }

            Column {
              anchors.left: homeGlyph.right
              anchors.leftMargin: Style.space(10)
              anchors.right: homeSwitch.left
              anchors.rightMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter

              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: strings.t("home")
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                font.bold: root.homeOn
                elide: Text.ElideRight
              }

              Text {
                width: parent.width
                visible: text !== ""
                textFormat: Text.PlainText
                text: root.service && root.service.homeError !== "" ? root.service.homeError
                  : (root.homeOn && root.homeQuiet ? strings.t("home.quiet") : "")
                color: root.service && root.service.homeError !== "" ? root.urgent : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                wrapMode: Text.Wrap
              }
            }

            ToggleSwitch {
              id: homeSwitch
              anchors.right: parent.right
              anchors.rightMargin: Style.spacing.rowPaddingX
              anchors.verticalCenter: parent.verticalCenter
              checked: root.homeOn
              enabled: root.service !== null && !root.service.homeBusy
              foreground: root.foreground
              hasCursor: false
              onToggled: if (root.service) root.service.toggleHome()
            }

            MouseArea {
              anchors.fill: parent
              anchors.rightMargin: homeSwitch.width + Style.spacing.rowPaddingX
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onEntered: root.setCursor("home", 0)
              onClicked: if (root.service) root.service.toggleHome()
            }
          }

          // ---------- Silence ----------
          Column {
            visible: root.sections.indexOf("silence") >= 0
            width: parent.width
            spacing: Style.spacing.lg

            PanelSectionHeader {
              text: root.silenced
                ? (root.silenceUntilText !== "" ? strings.t("silencedUntil").arg(root.silenceUntilText) : strings.t("silenced"))
                : strings.t("silence")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Row {
              id: silenceRow
              width: parent.width
              spacing: Style.spacing.md
              readonly property real cellWidth: (width - spacing * (root.silenceOptions.length - 1)) / root.silenceOptions.length

              Repeater {
                model: root.silenceOptions

                Button {
                  required property var modelData
                  required property int index
                  width: silenceRow.cellWidth
                  text: strings.t(modelData.key)
                  selected: root.silenced && modelData.minutes === 0 && root.service !== null && root.service.silencedUntil < 0
                  hasCursor: root.cursorActive && root.section === "silence" && root.silenceIndex === index
                  bordered: true
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  fontSize: Style.font.bodySmall
                  onClicked: {
                    root.setCursor("silence", index)
                    root.chooseSilence(modelData)
                  }
                  onHovered: function(isHovered) { if (isHovered) root.setCursor("silence", index) }
                }
              }
            }
          }

          // ---------- Camera wall ----------
          Column {
            visible: root.sections.indexOf("wall") >= 0
            width: parent.width
            spacing: Style.spacing.lg

            PanelSectionHeader {
              text: root.motionWall ? strings.t("wall.motionOpen")
                : root.wallOpen && root.service
                ? strings.t("wall.page").arg(root.service.wallPage + 1).arg(root.service.wallPages)
                : strings.t("wall")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Row {
              width: parent.width
              spacing: Style.spacing.md
              readonly property real cellWidth: (width - spacing * (root.wallActions.length - 1)) / root.wallActions.length

              Repeater {
                model: root.wallActions
                delegate: Button {
                  required property var modelData
                  required property int index
                  width: parent.cellWidth
                  text: strings.t("wall." + modelData)
                  bordered: true
                  enabled: root.service !== null && !root.service.wallBusy
                  hasCursor: root.cursorActive && root.section === "wall" && root.wallIndex === index
                  foreground: root.foreground
                  fontFamily: root.fontFamily
                  fontSize: Style.font.bodySmall
                  onClicked: root.runWall(modelData)
                  onHovered: function(isHovered) { if (isHovered) root.setCursor("wall", index) }
                }
              }
            }

            Text {
              visible: text !== ""
              width: parent.width
              textFormat: Text.PlainText
              text: root.service ? root.service.wallError : ""
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
            }
          }

          // ---------- Cameras ----------
          PanelSeparator {
            visible: root.sections.indexOf("tiles") >= 0
            foreground: root.foreground
          }

          Grid {
            id: tileGrid
            visible: root.sections.indexOf("tiles") >= 0
            columns: root.columns
            spacing: root.gridGap

            Repeater {
              model: root.cameras
              delegate: CameraTile {}
            }
          }

          Text {
            visible: !root.formOpen && root.online && root.cameras.length === 0
            width: parent.width
            textFormat: Text.PlainText
            text: strings.t("cameras.none")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          Text {
            visible: !root.formOpen && root.service !== null && root.service.liveError !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: root.service ? root.service.liveError : ""
            color: root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          // Outside the events section: it shows even when no event has been read yet.
          Text {
            visible: !root.formOpen && root.online && root.service !== null && root.service.eventError !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: root.service ? strings.t("events.unavailable").arg(root.service.eventError) : ""
            color: root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          // ---------- Recent events ----------
          PanelSeparator {
            visible: root.sections.indexOf("events") >= 0
            foreground: root.foreground
          }

          Column {
            visible: root.sections.indexOf("events") >= 0
            width: parent.width
            spacing: Style.spacing.xs

            PanelSectionHeader {
              text: strings.t("events")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Repeater {
              model: root.recent
              delegate: EventRow {}
            }
          }

          Button {
            visible: root.sections.indexOf("settings") >= 0
            text: strings.t("settings")
            bordered: true
            hasCursor: root.cursorActive && root.section === "settings"
            foreground: root.dim
            fontFamily: root.fontFamily
            fontSize: Style.font.caption
            onClicked: root.settingsOpen = true
            onHovered: function(isHovered) { if (isHovered) root.setCursor("settings", 0) }
          }
        }
      }
    }
  }

  // A camera's latest still with its name and state.
  component CameraTile: Item {
    id: tile
    required property var modelData
    required property int index

    readonly property bool hasCursor: root.cursorActive && root.section === "tiles" && root.tileIndex === index
    readonly property bool moving: root.activeCameras[modelData.id] === true
    readonly property bool muted: root.service ? root.service.isMuted(modelData.id) : false

    width: root.tileWidth
    height: Math.round(root.tileWidth * 9 / 16)
    onHasCursorChanged: if (hasCursor) root.scrollIntoView(tile)

    SnapshotImage {
      anchors.fill: parent
      path: tile.modelData.snapshot
      seq: root.snapshots[tile.modelData.id] || 0
      opacity: tile.modelData.online ? 1 : 0.45
    }

    Rectangle {
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.bottom: parent.bottom
      height: parent.height * 0.42
      radius: Style.cornerRadius
      gradient: Gradient {
        GradientStop { position: 0.0; color: Util.alpha(Commons.Color.popups.background, 0) }
        GradientStop { position: 1.0; color: Util.alpha(Commons.Color.popups.background, 0.88) }
      }
    }

    Text {
      id: nameLabel
      anchors.left: parent.left
      anchors.bottom: parent.bottom
      anchors.leftMargin: Style.space(8)
      anchors.bottomMargin: Style.space(6)
      width: Math.min(implicitWidth, parent.width - Style.space(22) - stateLabel.implicitWidth)
      textFormat: Text.PlainText
      text: tile.modelData.name
      color: Commons.Color.popups.text
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: true
      elide: Text.ElideRight
    }

    Text {
      id: stateLabel
      anchors.left: nameLabel.right
      anchors.leftMargin: Style.space(6)
      anchors.baseline: nameLabel.baseline
      textFormat: Text.PlainText
      text: !tile.modelData.enabled ? strings.t("camera.disabled")
        : (!tile.modelData.online ? strings.t("camera.offline") : (tile.muted ? strings.t("camera.muted") : ""))
      color: Util.alpha(Commons.Color.popups.text, 0.7)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      font.letterSpacing: 1
    }

    Text {
      visible: tile.index < 9
      anchors.top: parent.top
      anchors.right: parent.right
      anchors.margins: Style.space(8)
      textFormat: Text.PlainText
      text: Commons.I18n.formatNumber(tile.index + 1)
      color: Util.alpha(Commons.Color.popups.text, 0.55)
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
    }

    BorderSurface {
      visible: tile.moving
      anchors.top: parent.top
      anchors.left: parent.left
      anchors.margins: Style.space(8)
      implicitWidth: badge.implicitWidth + Style.space(12)
      implicitHeight: badge.implicitHeight + Style.space(4)
      radius: Style.cornerRadius
      color: root.urgent
      borderSpec: Border.none()

      Text {
        id: badge
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: strings.t("kind.motion").toUpperCase()
        color: Commons.Color.popups.background
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
        font.letterSpacing: 1
      }
    }

    BorderSurface {
      anchors.fill: parent
      color: "transparent"
      radius: Style.cornerRadius
      borderSpec: tile.moving
        ? Border.flat(root.urgent, Math.max(2, Style.space(2)))
        : Border.controlSpec("normal", root.foreground, Commons.Color.accent)
    }

    // Photos swallow the kit's subtle hover border, so the cursor gets a solid accent
    // ring inset over the still.
    Rectangle {
      visible: tile.hasCursor
      anchors.fill: parent
      anchors.margins: tile.moving ? Math.max(2, Style.space(2)) : 0
      radius: Style.cornerRadius
      color: "transparent"
      border.width: Math.max(2, Style.space(2))
      border.color: Commons.Color.accent
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      onEntered: root.setCursor("tiles", tile.index)
      onClicked: function(mouse) {
        if (mouse.button === Qt.RightButton) { if (root.service) root.service.toggleMuted(tile.modelData.id) }
        else root.showCamera(tile.modelData.id)
      }
    }
  }

  // One event: when, what, where. Click opens that camera live.
  component EventRow: CursorSurface {
    id: row
    required property var modelData
    required property int index

    readonly property bool ongoing: !modelData.end
    readonly property var percent: root.service ? root.service.loading[modelData.id] : undefined
    readonly property bool loading: percent !== undefined

    width: parent ? parent.width : 0
    implicitHeight: Style.spacing.popupRowHeight
    hasCursor: root.cursorActive && root.section === "events" && root.eventIndex === index
    foreground: root.foreground
    onHasCursorChanged: if (hasCursor) root.scrollIntoView(row)

    Rectangle {
      id: dot
      anchors.left: parent.left
      anchors.leftMargin: Style.spacing.rowPaddingX
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(6)
      height: width
      radius: width / 2
      color: row.ongoing ? root.urgent : root.dim
    }

    Text {
      id: when
      anchors.left: dot.right
      anchors.leftMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.clock(row.modelData.start)
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }

    Text {
      anchors.left: when.right
      anchors.leftMargin: Style.space(10)
      anchors.right: where.left
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.kindLabel(row.modelData.kind)
        + (row.ongoing ? " · " + strings.t("events.ongoing")
        : (row.loading ? " · " + (row.percent >= 0 ? strings.t("events.loadingPercent").arg(Commons.I18n.formatNumber(row.percent)) : strings.t("events.loading"))
        : ""))
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: row.ongoing
      elide: Text.ElideRight
    }

    Text {
      id: where
      anchors.right: parent.right
      anchors.rightMargin: Style.spacing.rowPaddingX
      anchors.verticalCenter: parent.verticalCenter
      width: Math.min(implicitWidth, row.width * 0.5)
      textFormat: Text.PlainText
      text: root.cameraName(row.modelData.camera)
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.setCursor("events", row.index)
      onClicked: root.openEvent(row.modelData)
    }
  }
}
