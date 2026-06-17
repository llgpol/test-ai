#!/usr/bin/env python3
"""
🍅 桌面番茄钟 — Python + tkinter，零额外依赖
   - 置顶悬浮小窗
   - 工作 / 短休息 / 长休息 自动切换
   - 系统托盘图标
   - Windows 原生通知
   - 环形进度条 + 渐变背景
   - 设置面板 (工作时长、休息时长)
   - 统计：蕃数 + 总专注时长
"""

import tkinter as tk
from tkinter import messagebox
import time
import threading
import json
import sys
from pathlib import Path

# ── Constants ──
APP_NAME = "🍅 番茄钟"
SETTINGS_FILE = Path.home() / ".pomodoro_settings.json"
CANVAS_SIZE = 300
RING_RADIUS = 120
RING_WIDTH = 10
CENTER = CANVAS_SIZE // 2
TICK_MS = 1000
_ARC_MAX = 359.999  # tkinter treats 360° arc as filled pie even in "arc" style
LONG_BREAK_INTERVAL = 4

# ── Fonts ──
FONT_UI   = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

# ── Colors (dark theme) ──
BG        = "#1e1e2e"
CARD      = "#2a2a3c"
ACCENT    = "#e94560"
BREAK_CLR = "#2ecc71"
TEXT      = "#eeeeee"
MUTED     = "#999999"
BTN_BG    = "#7c3aed"
BTN_HOVER = "#8b5cf6"

# ── Mode metadata ──
MODE_LABELS = {"work": "工作中", "short_break": "短休息", "long_break": "长休息"}

# ── Default settings ──
DEFAULT_SETTINGS = {
    "work": 25,
    "short_break": 5,
    "long_break": 15,
    "topmost": True,
}

# ── Settings persistence ──
def load_settings():
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return {**DEFAULT_SETTINGS, **json.load(f)}
        except Exception:
            return DEFAULT_SETTINGS.copy()
    return DEFAULT_SETTINGS.copy()

def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except Exception:
        pass

# ── Windows notification ──
_NOTIFY_BACKEND = None
if sys.platform == "win32":
    try:
        from winotify import Notification as _NotifyCls  # type: ignore
        _NOTIFY_BACKEND = "winotify"
    except ImportError:
        try:
            from win10toast import ToastNotifier as _ToastCls  # type: ignore
            _NOTIFY_BACKEND = "win10toast"
        except ImportError:
            pass

def windows_notify(title, body, duration=5):
    if _NOTIFY_BACKEND == "winotify":
        _NotifyCls(app_id=APP_NAME, title=title, msg=body, duration="short").show()
    elif _NOTIFY_BACKEND == "win10toast":
        _ToastCls().show_toast(title, body, duration=duration, threaded=True)
    else:
        print(f"[通知] {title}: {body}")

# ── Sound ──
_WINSOUND = None
if sys.platform == "win32":
    try:
        import winsound as _WINSOUND  # type: ignore
    except ImportError:
        pass

def play_sound(work_end=True):
    """Play a simple chime. work_end=True = ascending, False = descending."""
    if not _WINSOUND:
        return
    notes = [523, 659, 784] if work_end else [784, 659, 523]  # Hz
    for freq in notes:
        _WINSOUND.Beep(freq, 200)
        time.sleep(0.08)


# ══════════════════════════════════════════════════
#  Main App
# ══════════════════════════════════════════════════
class PomodoroApp:
    def __init__(self):
        self.settings = load_settings()

        # Timer state
        self.mode = "work"          # "work" | "short_break" | "long_break"
        self.remaining = self.settings["work"] * 60
        self.total = self.settings["work"] * 60
        self.running = False
        self.sessions = 0           # completed work sessions
        self.total_focus_min = 0
        self._after_id = None

        # ── Root window ──
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("350x580")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", self.settings.get("topmost", True))

        # ── Try to set app icon ──
        try:
            self.root.iconbitmap(default="")
        except Exception:
            pass

        self._build_ui()
        self._update_display()

        # ── System tray ──
        self._tray_icon = None
        self._setup_tray()

        # ── Handle close ──
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ────────────────── UI Build ──────────────────
    def _build_ui(self):
        # ── Title bar area ──
        title_frame = tk.Frame(self.root, bg=BG)
        title_frame.pack(pady=(18, 4))
        tk.Label(title_frame, text="🍅 番茄钟", font=(FONT_UI, 22, "bold"),
                 fg=TEXT, bg=BG).pack()
        tk.Label(title_frame, text="专注当下 · 一蕃一收获", font=(FONT_UI, 10),
                 fg=MUTED, bg=BG).pack(pady=(1, 0))

        # ── Canvas ring ──
        self.canvas = tk.Canvas(self.root, width=CANVAS_SIZE, height=CANVAS_SIZE,
                                bg=BG, highlightthickness=0)
        self.canvas.pack(pady=(8, 0))

        # Ring background
        x1, y1 = (CANVAS_SIZE//2 - RING_RADIUS, CANVAS_SIZE//2 - RING_RADIUS)
        x2, y2 = (CANVAS_SIZE//2 + RING_RADIUS, CANVAS_SIZE//2 + RING_RADIUS)
        self.canvas.create_oval(x1, y1, x2, y2, outline=CARD,
                                width=RING_WIDTH, tags="ring_bg")

        # Ring arc
        self.ring_arc = self.canvas.create_arc(x1, y1, x2, y2, start=90, extent=0,
                                                outline=ACCENT, width=RING_WIDTH,
                                                style="arc", tags="ring_arc")

        # Timer text (centered on canvas)
        self.timer_text = self.canvas.create_text(
            CANVAS_SIZE//2, CANVAS_SIZE//2 - 14,
            text="25:00", fill=TEXT,
            font=(FONT_MONO, 48, "bold"), anchor="center"
        )
        self.mode_text = self.canvas.create_text(
            CANVAS_SIZE//2, CANVAS_SIZE//2 + 38,
            text="工作中", fill="#fff",
            font=(FONT_UI, 12, "bold"), anchor="center"
        )
        # Mode badge background
        self.mode_badge = self.canvas.create_rectangle(
            CANVAS_SIZE//2 - 44, CANVAS_SIZE//2 + 25,
            CANVAS_SIZE//2 + 44, CANVAS_SIZE//2 + 52,
            fill=ACCENT, outline="", tags="badge"
        )
        self.canvas.tag_raise(self.mode_text)

        # ── Buttons ──
        btn_frame = tk.Frame(self.root, bg=BG)
        btn_frame.pack(pady=(12, 8))

        self.btn_main = tk.Button(btn_frame, text="▶  开始", command=self._toggle,
                                  font=(FONT_UI, 14, "bold"),
                                  bg=BTN_BG, fg="white", activebackground=BTN_HOVER,
                                  activeforeground="white", relief="flat",
                                  padx=24, pady=6, cursor="hand2", bd=0)
        self.btn_main.pack(side="left", padx=(0, 8))

        self.btn_reset = tk.Button(btn_frame, text="↺  重置", command=self._reset,
                                   font=(FONT_UI, 11),
                                   bg=CARD, fg=MUTED, activebackground="#3a3a4c",
                                   activeforeground="white", relief="flat",
                                   padx=16, pady=6, cursor="hand2", bd=0)
        self.btn_reset.pack(side="left")

        # ── Settings (dropdown panel) ──
        self.settings_visible = False
        self.settings_frame = tk.Frame(self.root, bg=BG)

        settings_btn = tk.Label(self.root, text="⚙  设置时长  ▾", fg=MUTED, bg=BG,
                                font=(FONT_UI, 10), cursor="hand2")
        settings_btn.pack(pady=(4, 0))
        settings_btn.bind("<Button-1>", lambda e: self._toggle_settings())

        # Settings content (hidden by default)
        self._build_settings_panel()

        # ── Stats ──
        self.stats_frame = tk.Frame(self.root, bg=BG)
        self.stats_frame.pack(pady=(10, 6))

        self.lbl_sessions = tk.Label(self.stats_frame, text="蕃数: 0", fg=MUTED,
                                     bg=BG, font=(FONT_UI, 10))
        self.lbl_sessions.pack(side="left", padx=10)
        self.lbl_focus = tk.Label(self.stats_frame, text="总专注: 0 分", fg=MUTED,
                                  bg=BG, font=(FONT_UI, 10))
        self.lbl_focus.pack(side="left", padx=10)

        # ── Topmost + Quit row ──
        bottom_row = tk.Frame(self.root, bg=BG)
        bottom_row.pack(pady=(2, 8), fill="x", padx=24)

        self.topmost_var = tk.BooleanVar(value=self.settings.get("topmost", True))
        cb = tk.Checkbutton(bottom_row, text="窗口置顶", variable=self.topmost_var,
                            command=self._toggle_topmost, bg=BG, fg=MUTED,
                            selectcolor=CARD, activebackground=BG,
                            activeforeground=TEXT, font=(FONT_UI, 9))
        cb.pack(side="left")

        tk.Button(bottom_row, text="✕ 退出", command=self._quit_app,
                  font=(FONT_UI, 11, "bold"), bg=CARD, fg=ACCENT,
                  activebackground="#3a1010", activeforeground="#ff6b7a",
                  relief="flat", padx=16, pady=4, cursor="hand2", bd=0).pack(side="right")

    def _build_settings_panel(self):
        """Settings frame with spinboxes for durations."""
        f = tk.Frame(self.settings_frame, bg=CARD, highlightbackground="#3a3a4c",
                     highlightthickness=1)
        f.pack(pady=2, padx=20, fill="x")

        for label, key in [("工作时长 (分)", "work"),
                           ("短休息 (分)", "short_break"),
                           ("长休息 (分)", "long_break")]:
            row = tk.Frame(f, bg=CARD)
            row.pack(pady=4, padx=12, fill="x")
            tk.Label(row, text=label, fg=TEXT, bg=CARD,
                     font=(FONT_UI, 11)).pack(side="left")

            val = tk.IntVar(value=self.settings[key])
            sb = tk.Spinbox(row, from_=1, to=120, textvariable=val,
                            width=5, font=(FONT_MONO, 13),
                            bg="#3a3a4c", fg=TEXT, buttonbackground=CARD,
                            relief="flat", justify="center", bd=0,
                            highlightthickness=0)
            sb.pack(side="right")
            setattr(self, f"spin_{key}", val)

        tk.Button(f, text="应用设置", command=self._apply_settings,
                  bg=BTN_BG, fg="white", font=(FONT_UI, 12, "bold"),
                  relief="flat", padx=12, pady=4, cursor="hand2", bd=0,
                  activebackground=BTN_HOVER, activeforeground="white").pack(pady=(6, 8))

    def _toggle_settings(self):
        if self.settings_visible:
            self.settings_frame.pack_forget()
        else:
            self.settings_frame.pack(pady=(4, 0), before=self.stats_frame)
        self.settings_visible = not self.settings_visible

    # ────────────────── Timer Logic ──────────────────
    def _stop_timer(self):
        """Cancel the running timer and clear its id."""
        self.running = False
        if self._after_id:
            self.root.after_cancel(self._after_id)
            self._after_id = None

    def _fraction(self):
        return self.remaining / self.total

    def _update_display(self):
        # Time text
        m, s = divmod(self.remaining, 60)
        self.canvas.itemconfig(self.timer_text, text=f"{m:02d}:{s:02d}")

        # Ring arc
        extent = -_ARC_MAX * self._fraction()
        clr = BREAK_CLR if self.mode != "work" else ACCENT
        self.canvas.itemconfig(self.ring_arc, extent=extent, outline=clr)

        # Mode badge — same color as ring
        self.canvas.itemconfig(self.mode_text, text=MODE_LABELS[self.mode])
        self.canvas.itemconfig(self.mode_badge, fill=clr)

        # Button text
        self.btn_main.config(text="⏸  暂停" if self.running else "▶  开始")

        # Stats
        self.lbl_sessions.config(text=f"蕃数: {self.sessions}")
        self.lbl_focus.config(text=f"总专注: {self.total_focus_min} 分")

    def _tick(self):
        if not self.running:
            return
        self.remaining -= 1
        self._update_display()
        if self.remaining <= 0:
            self._finish()
        else:
            self._after_id = self.root.after(TICK_MS, self._tick)

    def _finish(self):
        self._stop_timer()

        # Stats update
        if self.mode == "work":
            self.sessions += 1
            self.total_focus_min += self.total // 60

        # Sound & notification
        threading.Thread(target=play_sound, args=(self.mode == "work",), daemon=True).start()

        if self.mode == "work":
            windows_notify("🍅 蕃完成！", "休息一下吧～")
            self.mode = "long_break" if self.sessions % LONG_BREAK_INTERVAL == 0 else "short_break"
        else:
            windows_notify("⏰ 休息结束", "继续专注！")
            self.mode = "work"

        # Switch duration
        self.total = self.settings[self.mode] * 60
        self.remaining = self.total

        # Auto-start next phase
        self.running = True
        self._update_display()
        self._after_id = self.root.after(TICK_MS, self._tick)

    # ────────────────── Controls ──────────────────
    def _toggle(self):
        if self.running:
            self._stop_timer()
        else:
            self.running = True
            self._after_id = self.root.after(TICK_MS, self._tick)
        self._update_display()

    def _reset(self):
        self._stop_timer()
        self.remaining = self.total
        self._update_display()

    def _apply_settings(self):
        self.settings["work"] = self.spin_work.get()
        self.settings["short_break"] = self.spin_short_break.get()
        self.settings["long_break"] = self.spin_long_break.get()
        save_settings(self.settings)

        # Update current session if not running
        if not self.running:
            self.total = self.settings[self.mode] * 60
            self.remaining = self.total
            self._update_display()

    def _toggle_topmost(self):
        self.root.attributes("-topmost", self.topmost_var.get())
        self.settings["topmost"] = self.topmost_var.get()
        save_settings(self.settings)

    # ────────────────── System Tray ──────────────────
    def _setup_tray(self):
        # tkinter 没有原生托盘支持，使用最小化到任务栏的策略
        # 如果安装了 pystray，可以使用它
        try:
            import pystray
            from PIL import Image, ImageDraw

            # Create a simple icon
            img = Image.new("RGBA", (64, 64), (255, 255, 255, 0))
            draw = ImageDraw.Draw(img)
            draw.ellipse([8, 8, 56, 56], fill="#e94560")
            draw.ellipse([22, 22, 42, 42], fill="#1e1e2e")

            menu = pystray.Menu(
                pystray.MenuItem("显示窗口", self._show_window, default=True),
                pystray.MenuItem("开始/暂停", lambda: self.root.after(0, self._toggle)),
                pystray.MenuItem("重置", lambda: self.root.after(0, self._reset)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", self._quit_app),
            )

            self._tray_icon = pystray.Icon(
                "pomodoro", img, "🍅 番茄钟", menu
            )
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except ImportError:
            # 没有 pystray：窗口最小化时隐藏，在任务栏显示
            pass

    def _show_window(self):
        self.root.after(0, self.root.deiconify)
        self.root.after(0, self.root.lift)

    def _on_close(self):
        """Close window: if running confirm first, then quit."""
        if not self.running or messagebox.askokcancel("确认退出", "计时器正在运行中，确定要退出吗？"):
            self._quit_app()

    def _quit_app(self):
        if self._tray_icon:
            self._tray_icon.stop()
        self._stop_timer()
        self.root.destroy()

    # ────────────────── Entry ──────────────────
    def run(self):
        # Keyboard shortcuts
        self.root.bind("<space>", lambda e: self._toggle())
        self.root.bind("r", lambda e: self._reset())
        self.root.bind("<Escape>", lambda e: self.root.iconify())

        self.root.mainloop()


# ══════════════════════════════════════════════════
if __name__ == "__main__":
    app = PomodoroApp()
    app.run()
