#!/usr/bin/env python3
"""
Native Qt version of the flight board screen.

It shows the same board as the web page, using the same back end (board.py),
so both can be used side by side.

    python3 board.py                      # back end, in one terminal
    python3 qt/board_app.py               # the Qt screen, in another

Options:
    --fullscreen        fill the screen and hide the mouse pointer (used on the Pi)
    --url URL           where board.py is running (default http://localhost:8080)
    --type              ask questions by typing instead of the mic (handy for testing)

Keys: F11 toggles full screen, Esc closes a question, Ctrl+Q quits.
Needs:  pip install PySide6
"""
from __future__ import annotations

import argparse
import array
import io
import json
import os
import shutil
import sys
import wave
from pathlib import Path

from PySide6.QtCore import (QBuffer, QByteArray, QIODevice, QObject, QProcess, QTimer, QUrl,
                            Property, Qt, Signal, Slot)
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
    HAVE_AUDIO = True
except ImportError:
    HAVE_AUDIO = False
try:
    from PySide6.QtTextToSpeech import QTextToSpeech
except ImportError:
    QTextToSpeech = None

HERE = Path(__file__).resolve().parent
FETCH_SECONDS = 30        # how often to ask the back end for new data
MAX_RECORD_SECONDS = 8    # stop listening automatically after this
ANSWER_SECONDS = 30       # answer stays up this long unless tapped away


def to_wav(raw: bytes, fmt) -> bytes:
    """Wrap recorded samples in a 16-bit WAV file for the speech recogniser."""
    sf = fmt.sampleFormat()
    if sf == QAudioFormat.SampleFormat.Float:
        a = array.array("f")
        a.frombytes(raw[: len(raw) // 4 * 4])
        raw = array.array("h", (max(-32768, min(32767, int(x * 32767))) for x in a)).tobytes()
    elif sf == QAudioFormat.SampleFormat.Int32:
        a = array.array("i")
        a.frombytes(raw[: len(raw) // 4 * 4])
        raw = array.array("h", (x >> 16 for x in a)).tobytes()
    elif sf == QAudioFormat.SampleFormat.UInt8:
        raw = array.array("h", ((b - 128) << 8 for b in raw)).tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(fmt.channelCount())
        w.setsampwidth(2)
        w.setframerate(fmt.sampleRate())
        w.writeframes(raw)
    return out.getvalue()


class Backend(QObject):
    """Talks to board.py and handles recording; the QML screen binds to these properties."""

    boardChanged = Signal()
    askChanged = Signal()

    def __init__(self, base_url: str, force_typing: bool = False):
        super().__init__()
        self._force_typing = force_typing
        self._base = base_url.rstrip("/")
        self._board: dict = {}
        self._online = True
        self._ask = {"state": "closed", "question": "", "answer": "", "hint": ""}
        self._net = QNetworkAccessManager(self)
        self._audio = None
        self._buf = None
        self._fmt = None
        self._tts = None

        self._stop_timer = QTimer(self)
        self._stop_timer.setSingleShot(True)
        self._stop_timer.setInterval(MAX_RECORD_SECONDS * 1000)
        self._stop_timer.timeout.connect(self.stopListening)

        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.setInterval(ANSWER_SECONDS * 1000)
        self._close_timer.timeout.connect(self.closeAsk)

        self._poll = QTimer(self)
        self._poll.setInterval(FETCH_SECONDS * 1000)
        self._poll.timeout.connect(self.refresh)
        self._poll.start()
        QTimer.singleShot(0, self.refresh)

    # ---- properties the QML reads
    def _get_board(self):
        return self._board

    def _get_online(self):
        return self._online

    board = Property("QVariantMap", _get_board, notify=boardChanged)
    online = Property(bool, _get_online, notify=boardChanged)
    askState = Property(str, lambda self: self._ask["state"], notify=askChanged)
    askQuestion = Property(str, lambda self: self._ask["question"], notify=askChanged)
    askAnswer = Property(str, lambda self: self._ask["answer"], notify=askChanged)
    askHint = Property(str, lambda self: self._ask["hint"], notify=askChanged)

    def _set_ask(self, state, question="", answer="", hint=""):
        self._ask = {"state": state, "question": question, "answer": answer, "hint": hint}
        self.askChanged.emit()

    # ---- board data
    @Slot()
    def refresh(self):
        reply = self._net.get(QNetworkRequest(QUrl(self._base + "/api/board")))
        reply.finished.connect(lambda r=reply: self._on_board(r))

    def _on_board(self, reply: QNetworkReply):
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise IOError(reply.errorString())
            self._board = json.loads(bytes(reply.readAll()).decode())
            self._online = True
        except Exception:
            self._online = False
        reply.deleteLater()
        self.boardChanged.emit()

    # ---- voice questions
    @Slot()
    def startAsk(self):
        self._close_timer.stop()
        device = QMediaDevices.defaultAudioInput() if HAVE_AUDIO and not self._force_typing else None
        if device is None or device.isNull():
            self._set_ask("typing", hint="NO MICROPHONE FOUND - TYPE INSTEAD · TAP OUTSIDE TO CLOSE")
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        self._fmt = fmt
        self._buf = QBuffer(self)
        self._buf.open(QIODevice.OpenModeFlag.ReadWrite)
        self._audio = QAudioSource(device, fmt, self)
        self._audio.start(self._buf)
        self._stop_timer.start()
        self._set_ask("listening", hint="LISTENING… TAP WHEN YOU'VE FINISHED")

    @Slot()
    def stopListening(self):
        if self._ask["state"] != "listening" or self._audio is None:
            return
        self._stop_timer.stop()
        self._audio.stop()
        raw = bytes(self._buf.data())
        self._buf.close()
        self._audio = None
        self._post_ask(to_wav(raw, self._fmt), "audio/wav", "")

    @Slot(str)
    def submitText(self, text: str):
        text = text.strip()
        if text:
            self._post_ask(json.dumps({"text": text}).encode(), "application/json", f"“{text}”")

    def _post_ask(self, body: bytes, content_type: str, question: str):
        self._set_ask("thinking", question=question, hint="THINKING…")
        req = QNetworkRequest(QUrl(self._base + "/api/ask"))
        req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, content_type)
        req.setTransferTimeout(90_000)
        reply = self._net.post(req, QByteArray(body))
        reply.finished.connect(lambda r=reply: self._on_answer(r))

    def _on_answer(self, reply: QNetworkReply):
        error_text = reply.errorString()
        data = bytes(reply.readAll())
        reply.deleteLater()
        if self._ask["state"] != "thinking":
            return  # he closed it while waiting
        try:
            result = json.loads(data.decode() or "{}")
        except ValueError:
            result = {}
        if "answer" in result:
            q = result.get("question") or ""
            self._set_ask("answer", question=f"“{q}”" if q else self._ask["question"],
                          answer=result["answer"], hint="TAP TO CLOSE")
            credit = result.get("credit")
            if credit and self._board:
                self._board = dict(self._board, credit_usd=credit["balance_usd"])
                self.boardChanged.emit()
            self._speak(result["answer"])
        else:
            msg = result.get("error") or error_text or "No answer"
            self._set_ask("answer", question=msg[:160], answer="Sorry, something went wrong.",
                          hint="TAP TO CLOSE")
        self._close_timer.start()

    @Slot()
    def closeAsk(self):
        self._stop_timer.stop()
        self._close_timer.stop()
        if self._audio is not None:
            self._audio.stop()
            self._audio = None
        if self._tts is not None:
            self._tts.stop()
        self._set_ask("closed")

    def _speak(self, text: str):
        if not self._board.get("speak_answers"):
            return
        if QTextToSpeech is not None:
            engines = [e for e in QTextToSpeech.availableEngines() if e != "mock"]
            if engines:
                if self._tts is None:
                    self._tts = QTextToSpeech(engines[0], self)
                self._tts.say(text)
                return
        # fallbacks: espeak-ng on the Pi, 'say' on a Mac
        speaker = shutil.which("espeak-ng") or shutil.which("say")
        if speaker:
            QProcess.startDetached(speaker, [text])


def main():
    parser = argparse.ArgumentParser(description="Manchester flight board (Qt)")
    parser.add_argument("--url", default=os.environ.get("FLIGHTBOARD_URL", "http://localhost:8080"))
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--type", action="store_true", help="type questions instead of speaking")
    args = parser.parse_args()

    QQuickStyle.setStyle("Basic")  # lets the text box be styled to match the board
    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName("Flight Board")
    if args.fullscreen:
        app.setOverrideCursor(QCursor(Qt.CursorShape.BlankCursor))  # touch still works

    backend = Backend(args.url, force_typing=args.type)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("startFullScreen", args.fullscreen)
    engine.load(QUrl.fromLocalFile(str(HERE / "board.qml")))
    if not engine.rootObjects():
        sys.exit("Couldn't load board.qml - see the errors above.")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
