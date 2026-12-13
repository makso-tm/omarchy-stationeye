import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Connecting to a NAS, inside the panel: find it, trust its certificate, sign in (with a
// 2-step verification code when the account uses one), and optionally add other addresses.
// The daemon checks everything against the NAS before anything is saved.
Column {
  id: form

  property var service: null
  property var strings: null
  property color foreground: Commons.Color.foreground
  property color dim: Qt.darker(foreground, 1.55)
  property color urgent: Commons.Color.urgent
  property string fontFamily: Style.font.family

  readonly property var loaded: service ? service.setupLoaded : null
  readonly property var probe: service ? service.setupProbe : null
  readonly property var saved: service ? service.setupSaved : null
  readonly property string busy: service ? service.setupBusy : ""
  readonly property bool loading: service ? service.setupLoading : false

  // The probe answers for the address as it was typed; editing it starts over.
  readonly property bool found: probe !== null && probe.ok === true && probe.host === hostField.text.trim()
  readonly property var cert: found ? probe.cert : null
  property bool trusted: false
  readonly property bool ready: found && cert !== null && trusted
  readonly property bool sameAccount: loaded !== null && loaded.configured === true
    && loaded.host === hostField.text.trim() && loaded.user === userField.text.trim()
  readonly property bool hasPassword: sameAccount && loaded.hasPassword === true
  property bool otpOn: false
  readonly property bool otpNeeded: saved !== null && saved.needOtp === true
  readonly property bool showOtp: otpOn || otpNeeded

  signal closeRequested()

  readonly property string errorField: saved && !saved.ok ? String(saved.field || "") : ""
  readonly property string errorText: saved && !saved.ok ? String(saved.message || "") : ""
  readonly property Item initialFocusItem: hostField.text === "" || !ready ? hostField
    : (userField.text === "" ? userField : (showOtp ? otpField : passwordField))

  function t(key) { return strings ? strings.t(key) : key }

  spacing: Style.spacing.lg

  Keys.onEscapePressed: function(event) {
    event.accepted = true
    if (loaded !== null && loaded.configured && service) service.closeSetup()
    else closeRequested()
  }

  // Restores the fields only: the service checks the saved address once per load (#39).
  function reset() {
    var l = loaded
    hostField.text = l ? String(l.host || "") : ""
    userField.text = l ? String(l.user || "") : ""
    passwordField.text = ""
    otpField.text = ""
    fallbackField.text = l && l.fallbacks ? l.fallbacks.join(", ") : ""
    otpOn = false
    trusted = false
    Qt.callLater(function() { initialFocusItem.forceActiveFocus() })
  }

  function findNas() {
    trusted = false
    if (service && hostField.text.trim() !== "") service.probeHost(hostField.text.trim())
  }

  function save() {
    if (!service || !ready || busy !== "") return
    var fallbacks = fallbackField.text.split(",").map(function(a) { return a.trim() })
      .filter(function(a) { return a !== "" })
    service.saveSetup({
      host: hostField.text.trim(),
      pin: cert ? cert.sha256 : "",
      fallbacks: fallbacks,
      user: userField.text.trim(),
      password: passwordField.text,
      otp: showOtp ? otpField.text.trim() : ""
    })
  }

  onLoadedChanged: reset()
  // A certificate already pinned for this address needs no second confirmation.
  onProbeChanged: if (found && cert && probe.pinned === true && !probe.changed) trusted = true
  onOtpNeededChanged: if (otpNeeded) Qt.callLater(function() { otpField.forceActiveFocus() })

  component Hint: Text {
    width: parent ? parent.width : 0
    textFormat: Text.PlainText
    color: form.dim
    font.family: form.fontFamily
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }

  component Problem: Text {
    width: parent ? parent.width : 0
    textFormat: Text.PlainText
    color: form.urgent
    font.family: form.fontFamily
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }

  component Field: TextField {
    width: parent ? parent.width : 0
    enabled: !form.loading
    opacity: enabled ? 1 : 0.5
    foreground: form.foreground
    font.family: form.fontFamily
    font.pixelSize: Style.font.bodySmall
    onAccepted: form.save()
  }

  component Switch: Row {
    id: switchRow
    property string label: ""
    property bool checked: false
    signal toggled()
    spacing: Style.spacing.md

    ToggleSwitch {
      checked: switchRow.checked
      foreground: form.foreground
      onToggled: switchRow.toggled()
    }

    Text {
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: switchRow.label
      color: form.foreground
      font.family: form.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
  }

  // ---------- NAS ----------
  PanelSectionHeader {
    text: form.t("setup.nas")
    foreground: form.foreground
    fontFamily: form.fontFamily
  }

  Row {
    width: parent.width
    spacing: Style.spacing.md

    Field {
      id: hostField
      width: parent.width - findButton.width - parent.spacing
      placeholderText: form.t("setup.hostPlaceholder")
      onAccepted: form.findNas()
    }

    Button {
      id: findButton
      text: form.busy === "probe" ? form.t("setup.finding") : form.t("setup.find")
      enabled: !form.loading
      opacity: enabled ? 1 : 0.5
      bordered: true
      foreground: form.foreground
      fontFamily: form.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: form.findNas()
    }
  }

  Hint {
    visible: form.loading
    text: form.t("setup.loading")
  }

  Problem {
    visible: form.probe !== null && form.probe.ok !== true && form.busy !== "probe"
    text: form.probe && form.probe.ok !== true ? String(form.probe.message || "") : ""
  }

  Hint {
    visible: form.found
    text: !form.found ? ""
      : (form.probe.synology === true ? form.t("setup.found") : String(form.probe.message || ""))
        + (form.probe.pinned === true && !form.probe.changed ? " · " + form.t("setup.pinned").arg(form.cert.short) : "")
  }

  // ---------- Certificate ----------
  Column {
    visible: form.cert !== null && (form.probe.pinned !== true || form.probe.changed === true)
    width: parent.width
    spacing: Style.spacing.md

    Problem {
      visible: form.found && form.probe.changed === true
      text: form.t("setup.changed")
    }

    Text {
      width: parent.width
      textFormat: Text.PlainText
      text: form.cert ? form.t("setup.cert").arg(String(form.cert.sha256)) : ""
      color: form.foreground
      font.family: form.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WrapAnywhere
    }

    Hint {
      text: !form.cert ? ""
        : (form.cert.trusted ? form.t("setup.certTrusted")
           : form.t("setup.certUntrusted").arg(String(form.cert.issuer || "?")))
    }

    Switch {
      label: form.t("setup.trust")
      checked: form.trusted
      onToggled: form.trusted = !form.trusted
    }

    Hint { text: form.t("setup.trustHint") }
  }

  // ---------- Account ----------
  Column {
    visible: form.ready
    width: parent.width
    spacing: Style.spacing.md

    PanelSectionHeader {
      text: form.t("setup.account")
      foreground: form.foreground
      fontFamily: form.fontFamily
    }

    Field {
      id: userField
      placeholderText: form.t("setup.user")
    }

    Field {
      id: passwordField
      password: true
      placeholderText: form.hasPassword ? form.t("setup.passwordKeep") : form.t("setup.password")
    }

    Hint { text: form.t("setup.accountHint") }
    Problem { visible: form.errorField === "password" || form.errorField === "user"; text: form.errorText }

    Switch {
      visible: !form.otpNeeded
      label: form.t("setup.otpToggle")
      checked: form.otpOn
      onToggled: form.otpOn = !form.otpOn
    }

    Hint {
      visible: !form.showOtp && form.sameAccount && form.loaded.hasDevice === true
      text: form.t("setup.otpRemembered")
    }
  }

  // ---------- 2-step verification ----------
  Column {
    visible: form.ready && form.showOtp
    width: parent.width
    spacing: Style.spacing.md

    PanelSectionHeader {
      text: form.t("setup.otp")
      foreground: form.foreground
      fontFamily: form.fontFamily
    }

    Field {
      id: otpField
      placeholderText: form.t("setup.otpPlaceholder")
      inputMethodHints: Qt.ImhDigitsOnly
    }

    Hint { text: form.t("setup.otpHint") }
    Problem { visible: form.errorField === "otp"; text: form.errorText }
  }

  // ---------- Other addresses ----------
  Column {
    visible: form.ready
    width: parent.width
    spacing: Style.spacing.md

    PanelSectionHeader {
      text: form.t("setup.fallbacks")
      foreground: form.foreground
      fontFamily: form.fontFamily
    }

    Field {
      id: fallbackField
      placeholderText: form.t("setup.fallbacksPlaceholder")
    }

    Hint { text: form.t("setup.fallbacksHint") }
    Problem { visible: form.errorField === "fallbacks"; text: form.errorText }
  }

  Problem {
    visible: form.errorText !== "" && (form.errorField === "host" || form.errorField === "")
    text: form.errorText
  }

  Row {
    spacing: Style.spacing.md

    Button {
      text: form.busy === "save" ? form.t("setup.checking") : form.t("setup.save")
      selected: form.ready
      bordered: true
      enabled: form.ready && form.busy === ""
      opacity: enabled ? 1 : 0.5
      foreground: form.foreground
      fontFamily: form.fontFamily
      fontSize: Style.font.bodySmall
      horizontalPadding: Style.space(18)
      onClicked: form.save()
    }

    Button {
      visible: form.loaded !== null && form.loaded.configured === true
      text: form.t("setup.cancel")
      bordered: true
      foreground: form.foreground
      fontFamily: form.fontFamily
      fontSize: Style.font.bodySmall
      onClicked: if (form.service) form.service.closeSetup()
    }
  }
}
