# ai_ui.py
# Professional UI + Embedded Mini *Video* Player (VLC) + Real Icons + Lag-free playback (threaded)
# Features: VLC streaming (video+audio), yt-dlp (fast), queue, repeat, volume, wake-word (Porcupine), voice, Wikipedia

import sys
import time
import ctypes
import threading
from typing import Optional, List, Tuple

import yt_dlp
import vlc
import wikipedia
import pyttsx3
import pvporcupine
import pyaudio
import speech_recognition as sr

from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSlider, QListWidget, QLineEdit, QTextEdit, QFrame, QSplitter
)
from PyQt5.QtCore import Qt, pyqtSignal, QThread

# ------------------ Windows COM init for VLC ------------------
try:
    ctypes.OleDLL('ole32').CoInitialize(None)
except Exception:
    pass

# ------------------ TTS ------------------
engine = pyttsx3.init('sapi5')
voices = engine.getProperty('voices')
if voices:
    engine.setProperty('voice', voices[min(1, len(voices)-1)].id)

def speak(text: str):
    print(f"Assistant: {text}")
    try:
        engine.say(text)
        engine.runAndWait()
    except Exception:
        pass

# ------------------ Globals ------------------
player: Optional[vlc.MediaPlayer] = None
current_title: Optional[str] = None
current_url: Optional[str] = None
song_queue: List[Tuple[str, str]] = []
volume_level: int = 70
repeat_mode: bool = False
wake_active: bool = True

# handle for VLC video target (Windows HWND)
video_hwnd: Optional[int] = None

# 🔑 Replace with your Picovoice Access Key
ACCESS_KEY = "YOUR_PICOVOICE_ACCESS_KEY_HERE"

# ------------------ YouTube (optimized, progressive video) ------------------
def extract_stream(query: str) -> Tuple[str, str]:
    """
    Return (direct_url, title) fast. Prefer progressive MP4 (video+audio) so VLC can stream it directly.
    """
    ydl_opts = {
        "format": (
            # prefer small/medium progressive MP4 for fast start
            "best[ext=mp4][vcodec!=none][acodec!=none]/"
            "best[acodec!=none]"  # fallback (still progressive if available)
        ),
        "noplaylist": True,
        "quiet": True,
        "default_search": "ytsearch1",
        # favor mp4 progressive & lower heights for faster start
        "format_sort": ["res:360", "ext:mp4", "codec:h264:avc1", "hasaud", "vbr"],
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(query, download=False)
        if "entries" in info:
            info = info["entries"][0]
    return info["url"], info.get("title", "Unknown Title")

# ------------------ VLC ------------------
def _ensure_player() -> vlc.MediaPlayer:
    global player
    if player is None:
        player = vlc.MediaPlayer()
    try:
        em = player.event_manager()
        em.event_attach(vlc.EventType.MediaPlayerEndReached, _on_track_end)
    except Exception:
        pass
    return player

def _on_track_end(event=None):
    global repeat_mode, current_title, current_url
    if repeat_mode and current_title and current_url:
        start_playback(current_title, current_url)
    else:
        next_song()

def set_video_target(hwnd: Optional[int]):
    """Provide the window handle so VLC renders video inside our UI."""
    global video_hwnd, player
    video_hwnd = hwnd
    if player and hwnd:
        try:
            player.set_hwnd(int(hwnd))  # Windows
        except Exception:
            pass

def start_playback(title: str, url: str):
    """Start VLC streaming; attach to embedded video widget if available."""
    global current_title, current_url, volume_level, video_hwnd
    p = _ensure_player()
    current_title, current_url = title, url
    try:
        if video_hwnd:
            p.set_hwnd(int(video_hwnd))
    except Exception:
        pass
    p.set_mrl(url)
    p.play()
    # small delay so VLC spins up before setting volume
    time.sleep(0.15)
    try:
        p.audio_set_volume(volume_level)
    except Exception:
        pass
    speak(f"Now playing: {title}")

# ------------------ Queue ------------------
def queue_add(query: str):
    global song_queue
    try:
        url, title = extract_stream(query)
        if not is_playing():
            start_playback(title, url)
        else:
            song_queue.append((title, url))
            speak(f"Added to queue: {title}")
    except Exception as e:
        speak("Sorry, I couldn't add that song.")
        print("Queue add error:", e)

def next_song():
    global song_queue, current_title, current_url, player
    if song_queue:
        title, url = song_queue.pop(0)
        start_playback(title, url)
    else:
        if player:
            player.stop()
        current_title, current_url = None, None
        speak("Queue finished.")

def clear_queue():
    global song_queue
    song_queue.clear()
    speak("Cleared the queue.")

def is_playing() -> bool:
    return player is not None and player.get_state() == vlc.State.Playing

# ------------------ Volume ------------------
def set_volume(level: int):
    global volume_level, player
    volume_level = max(0, min(100, level))
    if player:
        try:
            player.audio_set_volume(volume_level)
        except Exception:
            pass

# ------------------ Controls ------------------
def pause_music():
    if player and player.get_state() == vlc.State.Playing:
        player.pause()
        speak("Music paused.")

def resume_music():
    if player and player.get_state() in (vlc.State.Paused, vlc.State.Stopped):
        player.pause()
        speak("Resuming.")

def stop_music():
    global current_title, current_url
    if player:
        player.stop()
    current_title, current_url = None, None
    speak("Stopped.")

def toggle_repeat():
    global repeat_mode
    repeat_mode = not repeat_mode
    speak("Repeat ON" if repeat_mode else "Repeat OFF")

def now_playing() -> str:
    return current_title if current_title else "No song playing"

# ------------------ Repeat Watcher ------------------
def repeat_watcher():
    global repeat_mode, player, current_title, current_url
    while True:
        time.sleep(1)
        if repeat_mode and player and current_title and current_url:
            if player.get_state() in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                start_playback(current_title, current_url)

threading.Thread(target=repeat_watcher, daemon=True).start()

# ------------------ Voice Recognition ------------------
recognizer = sr.Recognizer()
def listen_command(timeout=5) -> str:
    try:
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.3)
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=5)
            cmd = recognizer.recognize_google(audio, language="en-in")
            return cmd.lower().strip()
    except Exception:
        return ""

# ------------------ Wake Word (Porcupine) ------------------
def porcupine_listener(ui_ref):
    global wake_active
    porcupine = pvporcupine.create(
        access_key=ACCESS_KEY,
        keywords=["computer"]   # choose a built-in keyword
    )
    pa = pyaudio.PyAudio()
    stream = pa.open(
        rate=porcupine.sample_rate,
        channels=1,
        format=pyaudio.paInt16,
        input=True,
        frames_per_buffer=porcupine.frame_length
    )
    while True:
        pcm = stream.read(porcupine.frame_length, exception_on_overflow=False)
        pcm = memoryview(pcm).cast('h')
        result = porcupine.process(pcm)
        if result >= 0 and wake_active:
            ui_ref.ui_signal.emit(("info", "Wake word detected"))
            speak("Yes?")
            cmd2 = listen_command()
            if cmd2:
                ui_ref.ui_signal.emit(("voice", f"You said: {cmd2}"))
                ui_ref.execute_command(cmd2)

# ------------------ Worker Thread (lag-free search/play) ------------------
class PlayWorker(QThread):
    result = pyqtSignal(tuple)  # (ok:bool, message:str, payload:(url,title)|None)

    def __init__(self, query: str):
        super().__init__()
        self.query = query

    def run(self):
        try:
            url, title = extract_stream(self.query)
            self.result.emit((True, title, (url, title)))
        except Exception as e:
            self.result.emit((False, f"Could not find/stream: {e}", None))

# ------------------ UI ------------------
class AssistantUI(QWidget):
    ui_signal = pyqtSignal(tuple)  # (kind, text)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Voice Assistant")
        self.setGeometry(120, 60, 1120, 700)

        # --------- Theme ----------
        self.setStyleSheet("""
            QWidget { background-color: #0f0f12; color: #f0f0f4; font-family: 'Segoe UI', Arial; }
            QLabel { font-size: 14px; }
            QFrame#card { background-color: #15151b; border-radius: 14px; }
            QTextEdit, QListWidget, QLineEdit {
                background-color: #1b1b23; border: 1px solid #2c2c35; border-radius: 12px;
                padding: 10px; font-size: 14px;
            }
            QPushButton {
                background-color: #6c5ce7; color: white; border-radius: 10px;
                padding: 10px 14px; font-weight: 600;
            }
            QPushButton:hover { background-color: #7d6ff2; }
            QPushButton#ghost {
                background: transparent; border: 1px solid #2c2c35; color: #cfcfe6;
            }
            QSlider::groove:horizontal { height: 8px; background: #1b1b23; border: 1px solid #2c2c35; border-radius: 4px; }
            QSlider::handle:horizontal { background: #6c5ce7; width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; }
        """)

        root = QHBoxLayout(self)

        # ===== Left: Chat / Commands =====
        left = QVBoxLayout()
        title = QLabel("Voice Assistant"); title.setStyleSheet("font-size:26px; font-weight:800; color:#c6b6ff;")
        subtitle = QLabel("AI-powered music & knowledge companion"); subtitle.setStyleSheet("color:#9a9ab3;")
        left.addWidget(title); left.addWidget(subtitle)

        chat_card = QFrame(objectName="card"); chat_layout = QVBoxLayout(chat_card)
        self.chat = QTextEdit(); self.chat.setReadOnly(True)
        chat_layout.addWidget(self.chat)
        left.addWidget(chat_card, 10)

        quick = QHBoxLayout()
        for txt in ["Play some music", "Search Wikipedia", "Adjust volume", "Next song"]:
            b = QPushButton(txt, objectName="ghost")
            b.clicked.connect(lambda _, t=txt: self.execute_command(t.lower()))
            quick.addWidget(b)
        left.addLayout(quick)

        input_card = QFrame(objectName="card"); input_layout = QHBoxLayout(input_card)
        self.mic_btn = QPushButton(); self.mic_btn.setToolTip("Voice")
        self.mic_btn.setIcon(self.style().standardIcon(self.style().SP_MediaVolume))
        self.cmd_input = QLineEdit(); self.cmd_input.setPlaceholderText("Type a command or use voice…")
        self.send_btn = QPushButton(); self.send_btn.setIcon(self.style().standardIcon(self.style().SP_ArrowRight))
        input_layout.addWidget(self.mic_btn); input_layout.addWidget(self.cmd_input, 1); input_layout.addWidget(self.send_btn)
        left.addWidget(input_card)

        # ===== Right: Player / Queue =====
        right = QVBoxLayout()

        # Mini VIDEO Player (embedded)
        video_card = QFrame(objectName="card")
        video_card.setMinimumHeight(220)
        video_layout = QVBoxLayout(video_card)
        self.video_area = QFrame()  # bare frame: VLC will render into this
        self.video_area.setStyleSheet("background:#000; border-radius:10px;")
        self.video_area.setMinimumHeight(180)
        video_layout.addWidget(QLabel("Now Playing (Mini Video Player)"))
        video_layout.addWidget(self.video_area)
        right.addWidget(video_card)

        now_card = QFrame(objectName="card"); now_layout = QVBoxLayout(now_card)
        self.current_track = QLabel("No song playing"); self.current_track.setStyleSheet("color:#c9c9d6; font-weight:600;")
        self.progress = QSlider(Qt.Horizontal)
        now_layout.addWidget(self.current_track); now_layout.addWidget(self.progress)
        right.addWidget(now_card)

        controls_card = QFrame(objectName="card"); controls = QVBoxLayout(controls_card)

        transport = QHBoxLayout()
        self.prev_btn = QPushButton(); self.prev_btn.setIcon(self.style().standardIcon(self.style().SP_MediaSeekBackward))
        self.play_btn = QPushButton(); self.play_btn.setIcon(self.style().standardIcon(self.style().SP_MediaPlay))
        self.pause_btn = QPushButton(); self.pause_btn.setIcon(self.style().standardIcon(self.style().SP_MediaPause))
        self.stop_btn = QPushButton(); self.stop_btn.setIcon(self.style().standardIcon(self.style().SP_MediaStop))
        self.next_btn = QPushButton(); self.next_btn.setIcon(self.style().standardIcon(self.style().SP_MediaSeekForward))
        for b in [self.prev_btn, self.play_btn, self.pause_btn, self.stop_btn, self.next_btn]:
            transport.addWidget(b)
        controls.addLayout(transport)

        vol_row = QHBoxLayout()
        vol_icon = QLabel(); vol_icon.setPixmap(self.style().standardIcon(self.style().SP_MediaVolume).pixmap(18,18))
        self.volume = QSlider(Qt.Horizontal); self.volume.setRange(0,100); self.volume.setValue(volume_level)
        self.repeat_btn = QPushButton("Repeat Off")
        vol_row.addWidget(vol_icon); vol_row.addWidget(self.volume); vol_row.addWidget(self.repeat_btn)
        controls.addLayout(vol_row)
        right.addWidget(controls_card)

        queue_card = QFrame(objectName="card"); queue_layout = QVBoxLayout(queue_card)
        queue_layout.addWidget(QLabel("Queue"))
        self.queue = QListWidget(); queue_layout.addWidget(self.queue)
        right.addWidget(queue_card, 5)

        splitter = QSplitter(Qt.Horizontal)
        left_wrap = QWidget(); left_wrap.setLayout(left)
        right_wrap = QWidget(); right_wrap.setLayout(right)
        splitter.addWidget(left_wrap); splitter.addWidget(right_wrap)
        splitter.setSizes([700, 420])
        root.addWidget(splitter)

        # ---------- Set VLC video target ----------
        set_video_target(int(self.video_area.winId()))

        # ---------- Signals & Threads ----------
        self.ui_signal.connect(self._ui_event)

        self.send_btn.clicked.connect(self._submit_text_command)
        self.cmd_input.returnPressed.connect(self._submit_text_command)
        self.mic_btn.clicked.connect(self._voice_once)

        self.play_btn.clicked.connect(self._play_from_box)
        self.pause_btn.clicked.connect(lambda: (pause_music(), self._post("Paused")))
        self.stop_btn.clicked.connect(lambda: (stop_music(), self._post("Stopped"), self._update_titles()))
        self.prev_btn.clicked.connect(lambda: self._post("Previous not implemented"))
        self.next_btn.clicked.connect(lambda: (next_song(), self._post("Next Song"), self._update_titles()))
        self.repeat_btn.clicked.connect(self._toggle_repeat)
        self.volume.valueChanged.connect(lambda v: set_volume(v))

        # Wake word thread
        threading.Thread(target=porcupine_listener, args=(self,), daemon=True).start()

    # ---------- Helpers ----------
    def _post(self, text):  # append to chat
        self.chat.append(f"<b style='color:#c6b6ff'>Assistant:</b> {text}")

    def _update_titles(self):
        t = now_playing()
        self.current_track.setText(t)

    def _toggle_repeat(self):
        toggle_repeat()
        self.repeat_btn.setText("Repeat On" if repeat_mode else "Repeat Off")
        self._post("Repeat toggled")

    # ---------- Commands ----------
    def _submit_text_command(self):
        cmd = self.cmd_input.text().strip().lower()
        self.cmd_input.clear()
        self.execute_command(cmd)

    def _voice_once(self):
        self._post("Listening…")
        cmd = listen_command()
        if cmd:
            self._post(f"You said: {cmd}")
            self.execute_command(cmd)
        else:
            self._post("Didn't catch that.")

    def _play_from_box(self):
        q = self.cmd_input.text().strip() or "music"
        self.cmd_input.clear()
        self._play_async(q)

    def execute_command(self, cmd: str):
        if not cmd:
            return
        if cmd.startswith("play"):
            q = cmd.replace("play", "").strip() or "music"
            self._play_async(q)
        elif "pause" in cmd:
            pause_music(); self._post("Paused")
        elif "resume" in cmd:
            resume_music(); self._post("Resumed")
        elif "stop" in cmd:
            stop_music(); self._post("Stopped"); self._update_titles()
        elif "next" in cmd or "skip" in cmd:
            next_song(); self._post("Next Song"); self._update_titles()
        elif "repeat" in cmd:
            self._toggle_repeat()
        elif cmd in ["queue", "show queue"]:
            self.queue.clear()
            for title, _ in song_queue:
                self.queue.addItem(title)
            self._post("Queue updated")
        elif "clear queue" in cmd:
            clear_queue(); self.queue.clear(); self._post("Queue cleared")
        elif "wikipedia" in cmd or "who is" in cmd or "what is" in cmd:
            try:
                summary = wikipedia.summary(cmd.replace("wikipedia", ""), sentences=2)
                self._post("According to Wikipedia: " + summary); speak(summary)
            except Exception as e:
                self._post(f"Wikipedia error: {e}")
        else:
            self._post("Unknown command.")

    # ---------- Async YouTube resolve ----------
    def _play_async(self, query: str):
        self._post(f'Playing "{query}" from YouTube…')
        self._work = PlayWorker(query)
        self._work.result.connect(self._on_play_ready)
        self._work.start()

    def _on_play_ready(self, res):
        ok, msg, payload = res
        if not ok:
            self._post(msg)
            return
        url, title = payload
        start_playback(title, url)
        self._update_titles()
        self.queue.clear()
        for title_, _ in song_queue:
            self.queue.addItem(title_)
        self._post(f"Now playing: {title}")

    # ---------- Thread-safe UI updates ----------
    def _ui_event(self, data):
        kind, text = data
        if kind in ("info", "voice"):
            self._post(text)

# ------------------ Main ------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    ui = AssistantUI()
    ui.show()
    sys.exit(app.exec_())
