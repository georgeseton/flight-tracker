// Manchester flight board - Qt version of web/index.html.
// Data comes from `backend` (board_app.py), which talks to board.py.
import QtQuick
import QtQuick.Window
import QtQuick.Controls

Window {
    id: win
    width: 1280
    height: 720
    visible: true
    visibility: startFullScreen ? Window.FullScreen : Window.Windowed
    color: "#050505"
    title: "Manchester Flight Board"

    // everything is sized relative to a 1280x720 screen, so it scales to 7" or 10"
    readonly property real u: Math.min(height / 720, width / 1280)
    readonly property string mono: Qt.platform.os === "osx" ? "Menlo"
                                  : Qt.platform.os === "windows" ? "Consolas" : "DejaVu Sans Mono"

    // colours (same as the web board)
    readonly property color cRow: "#0c0c0c"
    readonly property color cRow2: "#101010"
    readonly property color cLine: "#1c1c1c"
    readonly property color cAmber: "#ffc61a"
    readonly property color cDim: "#7d6c2c"
    readonly property color cWhite: "#f1f1f1"
    readonly property color cGrey: "#8a8a8a"
    readonly property color cGreen: "#4be37a"
    readonly property color cRed: "#ff5a4e"
    readonly property color cOrange: "#ff9d2e"
    readonly property color cRare: "#5fd3ff"

    // state
    property string page: "arr"
    property int part: 0   // 0 is the first page of arrivals or departures
    readonly property var board: backend.board
    readonly property int shownPart: Math.min(part, pageCount(page) - 1)
    readonly property var flights: flightsOn(page).slice(shownPart * rowCount, (shownPart + 1) * rowCount)
    readonly property var dots: {
        var out = []
        for (var kind of ["arr", "dep"])
            for (var i = 0; i < pageCount(kind); i++) out.push({ kind: kind, part: i })
        return out
    }
    readonly property int rowCount: board && board.rows ? board.rows : 8
    readonly property var weather: board ? board.weather : null
    readonly property var rare: board && board.rare ? board.rare : []
    readonly property bool asking: backend.askState !== "closed"
    property date now: new Date()

    signal flipped()

    function flipPage() {
        if (shownPart + 1 < pageCount(page)) {
            part = shownPart + 1
        } else {
            part = 0
            page = page === "arr" ? "dep" : "arr"
        }
        flipped()
    }
    function flightsOn(kind) {
        return (board && board[kind === "arr" ? "arrivals" : "departures"]) || []
    }
    // how many pages there are enough flights for
    function pageCount(kind) {
        var most = board && board.pages ? board.pages : 1
        return Math.max(1, Math.min(most, Math.ceil(flightsOn(kind).length / rowCount)))
    }
    function pad3(n) { return ("00" + n).slice(-3) }
    function windText(w) {
        if (!w || w.wind_kt === undefined || w.wind_kt === null) return "--"
        if (w.wind_kt === 0) return "CALM"
        var dir = typeof w.wind_dir === "number" ? pad3(w.wind_dir) + "°" : (w.wind_dir || "")
        return dir + " " + w.wind_kt + "KT" + (w.gust_kt ? " G" + w.gust_kt : "")
    }
    function statusColour(f) {
        if (!f) return cWhite
        if (f.cls === "done") return cGrey
        if (f.cls === "live") return cGreen
        if (f.cls === "warn") return cOrange
        if (f.cls === "bad") return cRed
        return cWhite
    }
    function rareText() {
        if (rare.length === 0) return ""
        var x = rare[0]
        var model = (x.aircraft || "").replace(/^(Airbus|Boeing)\s+/, "")
        return "★ RARE VISITOR  " + x.airline + " " + model + " "
             + (x.kind === "arr" ? "from " : "to ") + x.place + " · "
             + (x.kind === "arr" ? "due " : "departs ") + x.time
             + (rare.length > 1 ? "   (+" + (rare.length - 1) + " more)" : "")
    }

    Timer { interval: 1000; running: true; repeat: true; onTriggered: win.now = new Date() }
    Timer {
        id: pageTimer
        interval: (board && board.page_seconds ? board.page_seconds : 15) * 1000
        running: !win.asking
        repeat: true
        onTriggered: win.flipPage()
    }

    Shortcut { sequence: "Ctrl+Q"; onActivated: Qt.quit() }
    Shortcut {
        sequence: "F11"
        onActivated: win.visibility = (win.visibility === Window.FullScreen ? Window.Windowed : Window.FullScreen)
    }
    Shortcut { sequence: "Esc"; onActivated: if (win.asking) backend.closeAsk() }

    component BoardText: Text {
        font.family: win.mono
        font.bold: true
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    // tap anywhere on the board for the next page
    MouseArea {
        anchors.fill: parent
        onClicked: {
            if (!win.asking) {
                win.flipPage()
                pageTimer.restart()
            }
        }
    }

    Item {
        id: content
        anchors.fill: parent
        anchors.leftMargin: 26 * u
        anchors.rightMargin: 26 * u
        anchors.topMargin: 12 * u
        anchors.bottomMargin: 10 * u

        // ------------------------------------------------------------ top bar
        Item {
            id: header
            width: parent.width
            height: 84 * u

            Row {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                spacing: 10 * u
                BoardText {
                    id: hm
                    text: Qt.formatTime(win.now, "hh:mm")
                    color: win.cWhite
                    font.pixelSize: 61 * u
                }
                BoardText {
                    anchors.baseline: hm.baseline
                    text: Qt.formatTime(win.now, "ss")
                    color: win.cGrey
                    font.pixelSize: 32 * u
                }
            }

            Column {
                anchors.centerIn: parent
                spacing: 2 * u
                BoardText {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "MANCHESTER"
                    color: win.cAmber
                    font.pixelSize: 33 * u
                    font.letterSpacing: 7 * u
                }
                BoardText {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "EGCC · MAN"
                    color: win.cDim
                    font.pixelSize: 17 * u
                    font.bold: false
                    font.letterSpacing: 5 * u
                }
            }

            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 22 * u
                Repeater {
                    model: [
                        { label: "TEMP", value: win.weather && win.weather.temp !== null && win.weather.temp !== undefined
                                                ? Math.round(win.weather.temp) + "°C" : "--", small: "" },
                        { label: "WIND", value: win.windText(win.weather), small: "" },
                        { label: "RUNWAY", value: win.weather && win.weather.runway ? win.weather.runway : "--", small: "est" }
                    ]
                    delegate: Column {
                        required property var modelData
                        spacing: 0
                        BoardText {
                            anchors.right: parent.right
                            text: modelData.label
                            color: win.cDim
                            font.pixelSize: 14 * u
                            font.bold: false
                            font.letterSpacing: 3 * u
                        }
                        Row {
                            anchors.right: parent.right
                            spacing: 4 * u
                            BoardText {
                                id: wxValue
                                text: modelData.value
                                color: win.cWhite
                                font.pixelSize: 29 * u
                            }
                            BoardText {
                                visible: modelData.small !== ""
                                anchors.baseline: wxValue.baseline
                                text: modelData.small
                                color: win.cGrey
                                font.pixelSize: 14 * u
                            }
                        }
                    }
                }
            }

            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: Math.max(1, 2 * u)
                color: win.cLine
            }
        }

        // ------------------------------------------------------------ board title, dots, ask button
        Item {
            id: boardHead
            anchors.top: header.bottom
            anchors.topMargin: 10 * u
            width: parent.width
            height: 54 * u

            BoardText {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                text: "✈  " + (win.page === "arr" ? "ARRIVALS" : "DEPARTURES")
                      + (win.pageCount(win.page) > 1 ? " " + (win.shownPart + 1) + "/" + win.pageCount(win.page) : "")
                color: win.cAmber
                font.pixelSize: 39 * u
                font.letterSpacing: 12 * u
            }

            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 24 * u

                Row {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 7 * u
                    Repeater {
                        model: win.dots
                        delegate: Rectangle {
                            required property var modelData
                            width: 10 * u
                            height: width
                            radius: width / 2
                            color: win.page === modelData.kind && win.shownPart === modelData.part ? win.cAmber : win.cLine
                        }
                    }
                }

                Rectangle {
                    id: askButton
                    visible: !!(win.board && win.board.ask_enabled)
                    anchors.verticalCenter: parent.verticalCenter
                    width: askLabel.implicitWidth + 64 * u
                    height: 44 * u
                    radius: height / 2
                    color: askArea.pressed ? Qt.darker(win.cAmber, 1.2) : win.cAmber

                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        x: 20 * u
                        width: 13 * u
                        height: width
                        radius: width / 2
                        color: "#d8322a"
                    }
                    BoardText {
                        id: askLabel
                        anchors.verticalCenter: parent.verticalCenter
                        x: 42 * u
                        text: "ASK"
                        color: "#0b0b0b"
                        font.pixelSize: 22 * u
                        font.letterSpacing: 3 * u
                    }
                    MouseArea {
                        id: askArea
                        anchors.fill: parent
                        anchors.margins: -10 * u   // bigger target for fingers
                        onClicked: backend.startAsk()
                    }
                }
            }
        }

        // ------------------------------------------------------------ column headings
        Item {
            id: colHeads
            anchors.top: boardHead.bottom
            width: parent.width
            height: 26 * u
            readonly property real pad: 15 * u
            readonly property real gap: 15 * u
            readonly property real w: width - 2 * pad

            Repeater {
                model: [
                    { text: "TIME", x: 0, w: 0.10 },
                    { text: "FLIGHT", x: 0.11, w: 0.15 },
                    { text: win.page === "arr" ? "FROM" : "TO", x: 0.27, w: 0.27 },
                    { text: "AIRLINE", x: 0.55, w: 0.18 },
                    { text: "STATUS", x: 0.74, w: 0.26 }
                ]
                delegate: BoardText {
                    required property var modelData
                    x: colHeads.pad + modelData.x * colHeads.w
                    width: modelData.w * colHeads.w
                    height: colHeads.height
                    text: modelData.text
                    color: win.cDim
                    font.pixelSize: 16 * u
                    font.bold: false
                    font.letterSpacing: 3 * u
                }
            }
        }

        // ------------------------------------------------------------ flight rows
        Column {
            id: rows
            anchors.top: colHeads.bottom
            anchors.topMargin: 4 * u
            anchors.bottom: rareBanner.visible ? rareBanner.top : footer.top
            anchors.bottomMargin: 10 * u
            width: parent.width
            spacing: 5 * u

            Repeater {
                model: win.rowCount
                delegate: Rectangle {
                    id: rowRect
                    required property int index
                    readonly property var f: index < win.flights.length ? win.flights[index] : null
                    readonly property bool done: !!f && f.cls === "done"
                    readonly property bool isRare: !!f && !!f.rare
                    readonly property real pad: 15 * u
                    readonly property real w: width - 2 * pad
                    readonly property real textSize: Math.max(1, Math.min(33 * u, height * 0.83))

                    width: rows.width
                    height: (rows.height - (win.rowCount - 1) * rows.spacing) / win.rowCount
                    radius: 5 * u
                    color: !f ? "transparent" : (index % 2 ? win.cRow2 : win.cRow)

                    // split-flap style flip when the page changes
                    transform: Rotation {
                        id: rot
                        origin.x: rowRect.width / 2
                        origin.y: 0
                        axis.x: 1
                        axis.y: 0
                        axis.z: 0
                        angle: 0
                    }
                    Connections {
                        target: win
                        function onFlipped() { flipAnim.restart() }
                    }
                    SequentialAnimation {
                        id: flipAnim
                        PropertyAction { target: rot; property: "angle"; value: -90 }
                        PropertyAction { target: rowRect; property: "opacity"; value: 0 }
                        PauseAnimation { duration: rowRect.index * 60 }
                        ParallelAnimation {
                            NumberAnimation { target: rot; property: "angle"; to: 0; duration: 450; easing.type: Easing.OutCubic }
                            NumberAnimation { target: rowRect; property: "opacity"; to: 1; duration: 450 }
                        }
                    }

                    BoardText {
                        x: rowRect.pad
                        width: 0.10 * rowRect.w
                        height: rowRect.height
                        text: rowRect.f ? rowRect.f.time : ""
                        color: rowRect.done ? win.cGrey : win.cWhite
                        font.pixelSize: rowRect.textSize
                    }
                    BoardText {
                        x: rowRect.pad + 0.11 * rowRect.w
                        width: 0.15 * rowRect.w
                        height: rowRect.height
                        text: rowRect.f ? (rowRect.isRare ? "★" : "") + rowRect.f.flight : ""
                        color: rowRect.done ? win.cGrey : (rowRect.isRare ? win.cRare : win.cAmber)
                        font.pixelSize: rowRect.textSize
                    }
                    BoardText {
                        x: rowRect.pad + 0.27 * rowRect.w
                        width: 0.27 * rowRect.w
                        height: rowRect.height
                        text: rowRect.f ? rowRect.f.place.replace(/ Island$|-am-Main$/, "").toUpperCase() : ""
                        color: rowRect.done ? win.cGrey : (rowRect.isRare ? win.cRare : win.cAmber)
                        font.pixelSize: rowRect.textSize
                    }
                    Column {
                        x: rowRect.pad + 0.55 * rowRect.w
                        width: 0.18 * rowRect.w
                        anchors.verticalCenter: parent.verticalCenter
                        BoardText {
                            width: parent.width
                            text: rowRect.f ? rowRect.f.airline : ""
                            color: rowRect.done ? win.cGrey : win.cWhite
                            font.pixelSize: Math.max(1, rowRect.textSize * 0.5)
                        }
                        BoardText {
                            width: parent.width
                            text: rowRect.f ? [rowRect.f.plane, rowRect.f.where].filter(Boolean).join(" · ") : ""
                            color: win.cGrey
                            font.pixelSize: Math.max(1, rowRect.textSize * 0.5)
                        }
                    }
                    BoardText {
                        x: rowRect.pad + 0.74 * rowRect.w
                        width: 0.26 * rowRect.w
                        height: rowRect.height
                        text: rowRect.f ? rowRect.f.status : ""
                        color: win.statusColour(rowRect.f)
                        font.pixelSize: rowRect.textSize
                    }
                }
            }
        }

        // ------------------------------------------------------------ rare visitor banner
        Rectangle {
            id: rareBanner
            visible: win.rare.length > 0
            anchors.bottom: footer.top
            anchors.bottomMargin: 8 * u
            width: parent.width
            height: 40 * u
            radius: 5 * u
            color: win.cRare

            BoardText {
                anchors.fill: parent
                anchors.leftMargin: 15 * u
                anchors.rightMargin: 15 * u
                text: win.rareText()
                color: "#001018"
                font.pixelSize: 23 * u
            }
            SequentialAnimation on opacity {
                running: rareBanner.visible
                loops: Animation.Infinite
                NumberAnimation { to: 0.75; duration: 1250; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1.0; duration: 1250; easing.type: Easing.InOutSine }
            }
        }

        // ------------------------------------------------------------ footer
        Item {
            id: footer
            anchors.bottom: parent.bottom
            width: parent.width
            height: 20 * u

            BoardText {
                anchors.left: parent.left
                anchors.right: footRight.left
                anchors.rightMargin: 20 * u
                height: parent.height
                text: win.weather && win.weather.raw ? win.weather.raw : ""
                color: win.cGrey
                font.pixelSize: 14 * u
                font.bold: false
            }
            Row {
                id: footRight
                anchors.right: parent.right
                height: parent.height
                spacing: 16 * u
                BoardText {
                    height: parent.height
                    text: !backend.online ? "OFFLINE - retrying"
                          : (win.board && win.board.updated
                             ? (win.board.live_updated ? "Live " + win.board.live_updated + " · " : "")
                               + "Timetable " + win.board.updated : "")
                    color: backend.online ? win.cGrey : win.cOrange
                    font.pixelSize: 14 * u
                    font.bold: false
                }
                BoardText {
                    visible: !!(win.board && win.board.demo)
                    height: parent.height
                    text: "DEMO DATA"
                    color: win.cOrange
                    font.pixelSize: 14 * u
                    font.bold: false
                }
                BoardText {
                    readonly property var credit: win.board ? win.board.credit_usd : undefined
                    visible: credit !== undefined && credit !== null
                    height: parent.height
                    text: visible ? "AI credit $" + Number(credit).toFixed(2) : ""
                    color: visible && credit < win.board.low_credit_usd ? win.cOrange : win.cGrey
                    font.pixelSize: 14 * u
                    font.bold: false
                }
            }
        }
    }

    // ---------------------------------------------------------------- question overlay
    Rectangle {
        id: overlay
        anchors.fill: parent
        visible: win.asking
        color: "#eb000000"

        MouseArea {
            anchors.fill: parent
            onClicked: {
                if (backend.askState === "listening") backend.stopListening()
                else if (backend.askState !== "thinking") backend.closeAsk()
            }
        }

        Column {
            anchors.centerIn: parent
            width: parent.width * 0.84
            spacing: 22 * u

            Rectangle {
                id: mic
                visible: backend.askState === "listening" || backend.askState === "thinking"
                anchors.horizontalCenter: parent.horizontalCenter
                width: 130 * u
                height: width
                radius: width / 2
                color: backend.askState === "thinking" ? win.cAmber : win.cRed

                Text {
                    id: micIcon
                    anchors.centerIn: parent
                    text: backend.askState === "thinking" ? "✈" : "●"
                    color: backend.askState === "thinking" ? "#0b0b0b" : "#ffffff"
                    font.pixelSize: 58 * u
                    RotationAnimation on rotation {
                        running: overlay.visible && backend.askState === "thinking"
                        loops: Animation.Infinite
                        from: 0
                        to: 360
                        duration: 1400
                    }
                }
                SequentialAnimation on scale {
                    running: overlay.visible && backend.askState === "listening"
                    loops: Animation.Infinite
                    NumberAnimation { to: 1.08; duration: 600; easing.type: Easing.InOutSine }
                    NumberAnimation { to: 1.0; duration: 600; easing.type: Easing.InOutSine }
                }
            }

            Text {
                width: parent.width
                visible: text !== ""
                text: backend.askQuestion
                color: win.cGrey
                font.family: win.mono
                font.pixelSize: 24 * u
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
            }

            Text {
                width: parent.width
                visible: text !== ""
                text: backend.askAnswer
                color: win.cWhite
                font.family: win.mono
                font.bold: true
                font.pixelSize: 39 * u
                lineHeight: 1.25
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
            }

            TextField {
                id: typed
                visible: backend.askState === "typing"
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width * 0.95
                placeholderText: "Type a question and press Enter"
                placeholderTextColor: win.cGrey
                color: win.cWhite
                font.family: win.mono
                font.pixelSize: 28 * u
                padding: 12 * u
                background: Rectangle {
                    color: "#111111"
                    border.color: win.cDim
                    border.width: 2
                    radius: 6 * u
                }
                onVisibleChanged: if (visible) { text = ""; forceActiveFocus() }
                onAccepted: backend.submitText(text)
            }

            Text {
                width: parent.width
                text: backend.askHint
                color: win.cDim
                font.family: win.mono
                font.pixelSize: 17 * u
                font.letterSpacing: 3 * u
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }
}
