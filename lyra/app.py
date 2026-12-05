"""Lyra Application Entrypoint — Single-Instance Guard, Unified Audio, System Tray & Global Hotkeys."""

from __future__ import annotations

import ctypes
import sys
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import APP_NAME, APP_VERSION
from .audio_player import AudioSyncController
from .library import LibraryManager
from .pronunciation import get_pronunciation_engine
from .theme import GLOBAL_QSS, app_font, resource_path
from .ui.main_window import MainWindow
from .ui.overlay_window import OverlayWindow
from .win32_overlay import GlobalHotkeyManager, IS_WINDOWS

SINGLE_INSTANCE_KEY = "LyraLyricsStudioSingleInstanceV1"


def _set_windows_app_id() -> None:
    if IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lyra.LyricsStudio.App.1")
        except Exception:
            pass


def _warm_linguistic_engines() -> None:
    try:
        eng = get_pronunciation_engine()
        eng._ensure_japanese()
        eng._ensure_cmudict()
    except Exception:
        pass


def run_app() -> int:
    _set_windows_app_id()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(app_font(11))
    app.setStyleSheet(GLOBAL_QSS)

    # Single-instance check: activate existing Studio window cleanly
    probe = QLocalSocket()
    probe.connectToServer(SINGLE_INSTANCE_KEY)
    if probe.waitForConnected(250):
        probe.write(b"SHOW")
        probe.flush()
        probe.waitForBytesWritten(250)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    ipc_server = QLocalServer()
    ipc_server.listen(SINGLE_INSTANCE_KEY)

    icon_png = resource_path("assets/lyra_icon.png")
    app_icon = QIcon(str(icon_png)) if icon_png.exists() else QIcon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    # Core shared managers, unified YouTube audio sync engine & windows
    library = LibraryManager()
    audio = AudioSyncController(
        initial_volume=library.settings.audio_volume,
        initial_muted=library.settings.audio_muted,
        parent=app,
    )
    audio.set_auto_scroll_speed(library.settings.overlay_auto_scroll_speed)
    overlay = OverlayWindow(library, audio)
    main_win = MainWindow(library, overlay, audio)

    def _on_new_ipc() -> None:
        sock = ipc_server.nextPendingConnection()
        if sock:
            sock.waitForReadyRead(200)
            sock.disconnectFromServer()
        main_win.bring_to_front()

    ipc_server.newConnection.connect(_on_new_ipc)

    # Global Windows Hotkeys (official RegisterHotKey API — safe alongside Roblox)
    hotkeys = GlobalHotkeyManager(app)
    app.installNativeEventFilter(hotkeys)
    s = library.settings
    hotkeys.register("toggle_overlay", s.hotkey_toggle_overlay)
    hotkeys.register("click_through", s.hotkey_click_through)
    hotkeys.register("minimal_hud", s.hotkey_minimal_hud)
    hotkeys.register("play_pause", s.hotkey_play_pause)
    hotkeys.register("scroll_up", s.hotkey_scroll_up, allow_repeat=True)
    hotkeys.register("scroll_down", s.hotkey_scroll_down, allow_repeat=True)
    hotkeys.register("vol_down", s.hotkey_vol_down, allow_repeat=True)
    hotkeys.register("vol_up", s.hotkey_vol_up, allow_repeat=True)

    def _on_hotkey(action: str) -> None:
        if action == "toggle_overlay":
            overlay.summon_for_search()
            main_win._sync_overlay_controls_ui()
        elif action == "click_through":
            if not overlay.isVisible():
                overlay.show_smooth()
            overlay.toggle_click_through()
            main_win._sync_overlay_controls_ui()
        elif action == "minimal_hud":
            if not overlay.isVisible():
                overlay.show_smooth()
            overlay.toggle_minimal_hud()
            main_win._sync_overlay_controls_ui()
        elif action == "play_pause":
            audio.toggle_play()
        elif action == "scroll_up":
            if overlay.isVisible():
                overlay.scroll_lyrics(-115)
        elif action == "scroll_down":
            if overlay.isVisible():
                overlay.scroll_lyrics(+115)
        elif action == "vol_down":
            audio.adjust_volume(-8)
            library.save_settings()
        elif action == "vol_up":
            audio.adjust_volume(+8)
            library.save_settings()

    hotkeys.triggered.connect(_on_hotkey)

    # System Tray Icon & Menu
    tray = QSystemTrayIcon(app_icon, app)
    tray.setToolTip(f"{APP_NAME} — Lyrics & Game Overlay (Alt+L)")
    tray_menu = QMenu()
    tray_menu.setStyleSheet("""
        QMenu {
            background: #202026;
            color: #F5F5F7;
            border: 1px solid rgba(255,255,255,0.14);
            border-radius: 10px;
            padding: 6px;
        }
        QMenu::item { padding: 7px 18px; border-radius: 6px; }
        QMenu::item:selected { background: #FA2D48; color: #FFFFFF; }
        QMenu::separator { height: 1px; background: rgba(255,255,255,0.10); margin: 4px 8px; }
    """)

    act_open = QAction("Lyra 스튜디오 열기", tray_menu)
    act_open.triggered.connect(main_win.bring_to_front)

    act_ov = QAction("게임 오버레이 검색 (Alt+L)", tray_menu)
    act_ov.triggered.connect(overlay.summon_for_search)

    act_play = QAction("음악 / 싱크 재생·일시정지 (Alt+Space)", tray_menu)
    act_play.triggered.connect(audio.toggle_play)

    act_ct = QAction("클릭 통과 모드 전환 (Alt+K)", tray_menu)
    act_ct.triggered.connect(overlay.toggle_click_through)

    act_min = QAction("미니멀 가사 HUD 전환 (Alt+B)", tray_menu)
    act_min.triggered.connect(overlay.toggle_minimal_hud)

    act_dir = QAction("로컬 라이브러리 폴더 열기", tray_menu)
    act_dir.triggered.connect(library.open_library_folder)

    def _quit_app() -> None:
        hotkeys.unregister_all()
        audio.stop_and_reset()
        main_win._allow_tray_hide = False
        tray.hide()
        overlay.close()
        main_win.close()
        app.quit()

    act_quit = QAction("Lyra 완전 종료", tray_menu)
    act_quit.triggered.connect(_quit_app)

    tray_menu.addAction(act_open)
    tray_menu.addAction(act_ov)
    tray_menu.addAction(act_play)
    tray_menu.addSeparator()
    tray_menu.addAction(act_ct)
    tray_menu.addAction(act_min)
    tray_menu.addAction(act_dir)
    tray_menu.addSeparator()
    tray_menu.addAction(act_quit)

    tray.setContextMenu(tray_menu)
    tray.activated.connect(
        lambda reason: main_win.bring_to_front()
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger)
        else None
    )
    tray.show()

    threading.Thread(target=_warm_linguistic_engines, daemon=True).start()

    main_win.show()
    rc = app.exec()
    hotkeys.unregister_all()
    ipc_server.close()
    return rc
