import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import qs.Ui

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
  readonly property int onlineCount: service ? service.onlineCount : 0
  readonly property bool problem: ["missing", "outdated", "offline", "auth", "cert"].indexOf(status) >= 0

  readonly property string statusTitle: online ? "" : strings.t("status." + status)

  readonly property string actionLabel: {
    if (setupOpen) return ""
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
    var parts = []
    if (service && service.version !== "") parts.push(strings.t("hero.version").arg(service.version))
    if (service && service.via !== "") parts.push(strings.t("hero.via").arg(service.via))
    return parts.join(" · ")
  }

  readonly property string tooltip: online
    ? strings.tn("tooltip.online", cameras.length).arg(Commons.I18n.formatNumber(onlineCount)).arg(Commons.I18n.formatNumber(cameras.length))
    : strings.t("tooltip.status").arg(statusTitle)

  function runAction() {
    if (!service || actionLabel === "") return
    if (status === "offline") service.reload()
    else if (status === "outdated" || status === "missing") service.restart()
    else service.openSetup()
  }

  // ------------------------------------------------------------ grid geometry
  readonly property int columns: cameras.length > 4 ? 3 : 2
  readonly property int gridGap: Style.space(8)
  readonly property int panelWidth: columns * Style.space(columns === 3 ? 196 : 232) + (columns - 1) * gridGap
  readonly property real tileWidth: Math.floor((column.width - (columns - 1) * gridGap) / columns)

  // ------------------------------------------------------------ keyboard cursor
  readonly property var sections: {
    var list = []
    if (setupOpen) return list
    if (actionLabel !== "") list.push("action")
    if (online && cameras.length > 0) list.push("tiles")
    if (online) list.push("settings")
    return list
  }
  property bool cursorActive: false
  property string section: "tiles"
  property int tileIndex: 0

  function ensureCursor() {
    if (sections.length === 0) { cursorActive = false; return }
    if (sections.indexOf(section) < 0) section = sections.indexOf("tiles") >= 0 ? "tiles" : sections[0]
    tileIndex = Math.max(0, Math.min(cameras.length - 1, tileIndex))
  }

  function setCursor(name, i) {
    cursorActive = true
    section = name
    if (name === "tiles") tileIndex = i
  }

  function moveSection(delta) {
    var i = sections.indexOf(section) + delta
    if (i < 0 || i >= sections.length) return
    var from = section
    section = sections[i]
    if (section === "tiles" && from !== "tiles") tileIndex = delta > 0 ? 0 : cameras.length - 1
  }

  function moveCursor(dx, dy) {
    ensureCursor()
    if (!cursorActive) { cursorActive = true; return }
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
    else if (section === "tiles") openCamera(tileIndex)
    else if (section === "settings") service.openSetup()
  }

  function openCamera(i) {
    if (cameras[i]) showCamera(cameras[i].id)
  }

  // The panel holds keyboard focus while open, and Hyprland won't hand focus to a window
  // that maps underneath it. Close first so the player gets focus.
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

  function focusContent() {
    Qt.callLater(function() { (setupOpen ? setupForm.initialFocusItem : keyCatcher).forceActiveFocus() })
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onOpenedChanged: {
    if (service) service.setWatching(watchKey, opened)
    if (!opened) return
    cursorActive = false
    if (panelFlick) panelFlick.contentY = 0
    focusContent()
  }
  onSetupOpenChanged: if (opened) focusContent()
  onSectionsChanged: if (cursorActive) ensureCursor()
  Component.onDestruction: if (service) service.setWatching(watchKey, false)

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // md-cctv while connected or connecting, md-cctv_off otherwise
    text: root.online || root.status === "connecting" || root.status === "starting" ? "\u{F07AE}" : "\u{F185F}"
    dimmed: !root.online
    active: root.problem
    tooltipText: root.tooltip
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.MiddleButton) { if (root.service) root.service.reload() }
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: root.setupOpen ? setupForm.initialFocusItem : keyCatcher
    contentWidth: panel.fittedContentWidth(root.panelWidth + panel.padding * 2 + Border.left(panel.borderSpec) + Border.right(panel.borderSpec))
    contentHeight: panel.fittedContentHeight(column.implicitHeight, Style.space(900))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      blocked: root.setupOpen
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
                text: root.online ? "\u{F07AE}" : "\u{F185F}"
                color: root.online ? root.foreground : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.space(30)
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

          // ---------- Cameras ----------
          Grid {
            visible: root.sections.indexOf("tiles") >= 0
            columns: root.columns
            spacing: root.gridGap

            Repeater {
              model: root.cameras
              delegate: CameraTile {}
            }
          }

          Text {
            visible: !root.setupOpen && root.online && root.cameras.length === 0
            width: parent.width
            textFormat: Text.PlainText
            text: strings.t("cameras.none")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          Text {
            visible: !root.setupOpen && root.service !== null && root.service.liveError !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: root.service ? root.service.liveError : ""
            color: root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          Button {
            visible: root.sections.indexOf("settings") >= 0
            text: strings.t("settings")
            bordered: true
            hasCursor: root.cursorActive && root.section === "settings"
            foreground: root.dim
            fontFamily: root.fontFamily
            fontSize: Style.font.caption
            onClicked: if (root.service) root.service.openSetup()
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
        : (!tile.modelData.online ? strings.t("camera.offline") : "")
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
      anchors.fill: parent
      color: "transparent"
      radius: Style.cornerRadius
      borderSpec: Border.controlSpec("normal", root.foreground, Commons.Color.accent)
    }

    // Photos swallow the kit's subtle hover border, so the cursor gets a solid accent
    // ring inset over the still.
    Rectangle {
      visible: tile.hasCursor
      anchors.fill: parent
      radius: Style.cornerRadius
      color: "transparent"
      border.width: Math.max(2, Style.space(2))
      border.color: Commons.Color.accent
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: root.setCursor("tiles", tile.index)
      onClicked: root.showCamera(tile.modelData.id)
    }
  }
}
