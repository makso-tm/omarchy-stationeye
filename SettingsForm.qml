import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Settings.js" as Settings

// The widget's settings, inside the panel (#67): Omarchy has no settings view for plugin
// widgets yet, so the panel offers every option of the manifest's schema, and the way to
// the NAS connection form. Each change is saved at once to the widget's entry in
// shell.json, the same place `omarchy bar set` writes. Tab walks the controls; Escape
// goes back to the cameras.
Column {
  id: form

  property var service: null
  property var strings: null
  property color foreground: Commons.Color.foreground
  property color dim: Qt.darker(foreground, 1.55)
  property string fontFamily: Style.font.family

  readonly property var settings: service ? service.settings : ({})
  readonly property Item initialFocusItem: refreshField.field

  signal closeRequested()

  function t(key) { return strings ? strings.t(key) : key }
  function value(key) { return Settings.current(settings, key) }
  function save(key, v) {
    if (!service) return
    var c = Settings.clean(key, v)
    if (c.ok && c.value !== value(key)) service.setSetting(key, c.value)
  }

  spacing: Style.spacing.lg

  Keys.onEscapePressed: function(event) {
    event.accepted = true
    form.closeRequested()
  }

  component Label: Text {
    width: parent ? parent.width : 0
    textFormat: Text.PlainText
    color: form.dim
    font.family: form.fontFamily
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }

  component Switch: Toggle {
    width: parent ? parent.width : 0
    foreground: form.foreground
    fontFamily: form.fontFamily
    titleSize: Style.font.bodySmall
  }

  component Number: NumberField {
    foreground: form.foreground
    fontFamily: form.fontFamily
    fontSize: Style.font.bodySmall
  }

  // ---------- General ----------
  PanelSectionHeader {
    text: form.t("settings.general")
    foreground: form.foreground
    fontFamily: form.fontFamily
  }

  Row {
    width: parent.width
    spacing: Style.spacing.lg

    Number {
      id: refreshField
      label: form.t("settings.refresh")
      from: 1
      to: 60
      value: form.value("snapshotIntervalSec")
      onModified: function(v) { form.save("snapshotIntervalSec", v) }
    }

    Number {
      label: form.t("settings.recent")
      from: 0
      to: 20
      value: form.value("recentEvents")
      onModified: function(v) { form.save("recentEvents", v) }
    }
  }

  Label { text: form.t("settings.refresh.hint") }

  Switch {
    label: form.t("settings.desktop")
    description: form.t("settings.desktop.hint")
    checked: form.value("desktop")
    onClicked: form.save("desktop", !checked)
  }

  Switch {
    label: form.t("settings.homeQuiet")
    description: form.t("settings.homeQuiet.hint")
    checked: form.value("homeModeSilences")
    onClicked: form.save("homeModeSilences", !checked)
  }

  Switch {
    label: form.t("settings.eventLog")
    description: form.t("settings.eventLog.hint")
    checked: form.value("eventLog")
    onClicked: form.save("eventLog", !checked)
  }

  // ---------- Camera wall ----------
  PanelSectionHeader {
    text: form.t("wall")
    foreground: form.foreground
    fontFamily: form.fontFamily
  }

  Label { text: form.t("settings.wallGrid") }

  ButtonGroup {
    options: Settings.SPEC.wallGrid.options.map(function(o) { return { value: o, label: o.replace("x", "×") } })
    value: form.value("wallGrid")
    foreground: form.foreground
    fontFamily: form.fontFamily
    fontSize: Style.font.bodySmall
    onChanged: function(v) { form.save("wallGrid", v) }
  }

  Label { text: form.t("settings.wallMonitor") }

  ButtonGroup {
    width: Math.min(implicitWidth, parent.width)
    options: Settings.monitorOptions(Quickshell.screens.map(function(s) { return s.name }),
                                     form.value("wallMonitor"), form.t("settings.wallMonitor.bar"),
                                     form.t("settings.wallMonitor.missing"))
    value: form.value("wallMonitor")
    foreground: form.foreground
    fontFamily: form.fontFamily
    fontSize: Style.font.bodySmall
    onChanged: function(v) { form.save("wallMonitor", v) }
  }

  Number {
    label: form.t("settings.wallLinger")
    from: 0
    to: 600
    stepSize: 5
    value: form.value("wallLingerSec")
    onModified: function(v) { form.save("wallLingerSec", v) }
  }

  // ---------- NAS ----------
  PanelSectionHeader {
    text: form.t("settings.nas")
    foreground: form.foreground
    fontFamily: form.fontFamily
  }

  Label {
    visible: text !== ""
    text: form.service && form.service.via !== "" ? form.t("settings.nas.via").arg(form.service.via) : ""
  }

  Row {
    spacing: Style.spacing.md

    Button {
      text: form.t("settings.nas.edit")
      bordered: true
      foreground: form.foreground
      fontFamily: form.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: if (form.service) form.service.openSetup()
    }

    Button {
      text: form.t("settings.back")
      bordered: true
      foreground: form.dim
      fontFamily: form.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: form.closeRequested()
    }
  }
}
