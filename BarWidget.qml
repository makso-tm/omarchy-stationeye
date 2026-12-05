import QtQuick
import qs.Commons
import qs.Ui

// Placeholder until the first release: shows the camera icon and that
// Stationeye is not set up. The service, panel and connect form follow.
BarWidget {
  id: root
  moduleName: "io.github.makso-tm.stationeye"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F185F}"
    tooltipText: strings.t("tooltip.unconfigured")
  }
}
