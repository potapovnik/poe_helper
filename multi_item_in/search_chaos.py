"""
Панель автоматизации PoE 2 — поиск хаоса (F4/F10)

Схема горячих клавиш и ввода — как в рабочем multi_item_in.py:
  - F4 и F10 опрашиваются отдельным потоком через Windows API;
  - клики и движение мышью — pyautogui (как в рабочем скрипте);
  - Shift — pyautogui.keyDown("shiftleft");
  - вся автоматизация в отдельном threading.Thread.

GUI редактирует config.json, общий с multi_item_in.py.
Кнопок Start/Stop нет — только F4 / F10.

Запуск: python search_chaos.py
Зависимости: PySide6, pyautogui, pydirectinput, pyperclip, cryptography.
ВАЖНО: PyCharm и игру запускать от имени администратора.
"""

import base64
import ctypes
import hashlib
import json
import logging
import os
import platform
import random
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from queue import Queue

from PySide6.QtCore import QObject, QTimer, Signal, Qt, QEvent, qInstallMessageHandler, QSize, QRect, QPoint
from PySide6.QtGui import QFont, QPainter, QColor, QImage, QPen
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QTextEdit, QSpinBox, QDoubleSpinBox, QCheckBox,
    QGroupBox, QLineEdit, QFrame, QScrollArea, QDialog, QListWidget,
    QListWidgetItem, QDialogButtonBox, QSizePolicy,
    QButtonGroup, QGraphicsOpacityEffect,
)

try:
    import pyautogui
    import pydirectinput
    import pyperclip
    pyautogui.PAUSE = 0.025
    pydirectinput.PAUSE = 0.025
    AUTOMATION_AVAILABLE = True
    _AUTOMATION_IMPORT_ERROR = None
except Exception as _exc:  # pragma: no cover
    AUTOMATION_AVAILABLE = False
    _AUTOMATION_IMPORT_ERROR = _exc
    pyautogui = None
    pydirectinput = None
    pyperclip = None


ROOT = Path(__file__).resolve().parent
IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else ROOT
CONFIG_PATH = APP_DIR / "config.json"
LOG_SEPARATOR = "------------------------------------------------------------"
TARGET_HISTORY_PATH = APP_DIR / "target_history.txt"
TARGET_PRESETS_PATH = APP_DIR / "target_presets.json"
COMMAND_PRESETS_PATH = APP_DIR / "command_presets.json"
SPHERE_GLOSSARY_PATH = APP_DIR / "sphere_glossary.json"
DIAGNOSTIC_LOG_PATH = (
    Path(os.environ.get("APPDATA", str(Path.home())))
    / "PoeHelperSearchChaos"
    / "diagnostics.txt"
)
LICENSE_PUBLIC_KEY_B64 = "MWbkUm6uDkCOEIUDTnjKpQTPMZInm-1QE8zveY1KHAk"
LICENSE_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "PoeHelperSearchChaos"
LICENSE_PATH = LICENSE_DIR / "license.json"
GRID_STEP_TOLERANCE_PX = 2
GRID_EDGE_POSITION_TOLERANCE_PX = 2

DIALOG_STYLESHEET = """
    QDialog { background:transparent; color:#171717; }
    QLabel { color:#171717; }
    QListWidget { background:rgba(244,244,244,220); color:#171717; border:1px solid #999999; }
    QListWidget::item:selected { background:#b9c9d8; color:#111111; }
    QTextEdit, QLineEdit { background:rgba(255,255,255,225); color:#171717; border:1px solid #999999; padding:5px; }
    QPushButton { background:rgba(222,222,222,225); color:#171717; border:1px solid #999999; padding:5px 12px; }
    QPushButton:hover { background:rgba(205,215,225,235); }
"""

DEFAULT_CONFIG = {
    "TARGET_FILE": "target.txt",
    "COLUMNS": 1,
    "ROWS": 1,
    "MOVE_RIGHT_PIXELS": 65,
    "MOVE_DOWN_PIXELS": 65,
    "MOVE_DURATION": 0.20,
    "TARGET_REQUIRED": 2,
    "TARGET_EXACT": False,
    "PIN_MOUSE": False,
    "RANDOM_MOVE": False,
    "RANDOM_MOVE_DISTANCE": 10,
    "RANDOM_MOVE_DURATION": 0.10,
    "MAX_ATTEMPTS": 1000,
    "CLICK_DELAY": 0.10,
    "COPY_DELAY": 0.20,
    "LOG_DIR": "Log" if IS_FROZEN else "logs",
    "TARGET_LOG_FILE": "target_values.txt",
    "CLIPBOARD_LOG_FILE": "clipboard_text.txt",
}

EDITABLE_FIELDS = [
    ("COLUMNS", "Столбцы", "int"),
    ("ROWS", "Строки", "int"),
    ("TARGET_REQUIRED", "Нужных совпадений", "int"),
    ("MAX_ATTEMPTS", "Попыток на предмет", "int"),
    ("MOVE_RIGHT_PIXELS", "Шаг вправо (пикс.)", "int"),
    ("MOVE_DOWN_PIXELS", "Шаг вниз (пикс.)", "int"),
    ("CLICK_DELAY", "Задержка клика (с)", "float"),
    ("COPY_DELAY", "Ожидание буфера (с)", "float"),
    ("MOVE_DURATION", "Длительность перемещения (с)", "float"),
]


class StyledDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._background_image = QImage(str(ROOT / "poe_trade_background.png"))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(DIALOG_STYLESHEET)

    def paintEvent(self, event):
        painter = QPainter(self)
        if not self._background_image.isNull():
            painter.drawImage(
                self.rect(),
                self._background_image.scaled(
                    self.size(),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ),
            )
        painter.fillRect(self.rect(), QColor(228, 228, 228, 208))


class AutomationCodeEditor(QTextEdit):
    search_command_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (
            watched is self.viewport()
            and event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            cursor = self.cursorForPosition(event.position().toPoint())
            if re.match(
                r"Поиск свойства\(", cursor.block().text(), re.IGNORECASE
            ):
                self.search_command_clicked.emit()
        return super().eventFilter(watched, event)


def set_dialog_button_widths(*buttons):
    for button in buttons:
        button.setFixedWidth(round(button.sizeHint().width() * 1.5))


DIAGNOSTIC_LOGGER = logging.getLogger("search_chaos")
DIAGNOSTIC_LOGGER.setLevel(logging.INFO)
DIAGNOSTIC_LOGGER.propagate = False


def _configure_diagnostic_logging():
    global DIAGNOSTIC_LOG_PATH
    if DIAGNOSTIC_LOGGER.handlers:
        return
    log_path = DIAGNOSTIC_LOG_PATH
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_path, encoding="utf-8")
    except OSError:
        log_path = APP_DIR / "diagnostics.txt"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_path, encoding="utf-8")
        DIAGNOSTIC_LOG_PATH = log_path
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s [%(threadName)s] %(message)s"
    ))
    DIAGNOSTIC_LOGGER.addHandler(handler)
    DIAGNOSTIC_LOGGER.info("Application starting; diagnostics file: %s", log_path)


def _log_uncaught_exception(exc_type, exc_value, exc_traceback):
    DIAGNOSTIC_LOGGER.critical(
        "Uncaught application exception",
        exc_info=(exc_type, exc_value, exc_traceback),
    )


def _log_thread_exception(args):
    DIAGNOSTIC_LOGGER.critical(
        "Uncaught exception in thread %s",
        args.thread.name,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def _log_qt_message(message_type, context, message):
    DIAGNOSTIC_LOGGER.warning(
        "Qt message type=%s file=%s line=%s: %s",
        message_type,
        getattr(context, "file", None),
        getattr(context, "line", None),
        message,
    )


_configure_diagnostic_logging()
sys.excepthook = _log_uncaught_exception
if hasattr(threading, "excepthook"):
    threading.excepthook = _log_thread_exception
qInstallMessageHandler(_log_qt_message)


def clip_cursor_to_current_position():
    class Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class Rect(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    point = Point()
    user32 = ctypes.windll.user32
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise OSError("Не удалось определить позицию мыши для закрепления.")
    rect = Rect(point.x, point.y, point.x + 1, point.y + 1)
    if not user32.ClipCursor(ctypes.byref(rect)):
        raise OSError("Windows не удалось закрепить курсор мыши.")


def release_cursor_clip():
    if os.name == "nt":
        ctypes.windll.user32.ClipCursor(None)


def _grid_edge_profile(image, axis):
    gray_image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width = gray_image.width()
    height = gray_image.height()
    left = 0
    right = width
    top = 0
    bottom = height
    stride = gray_image.bytesPerLine()
    pixels = bytes(gray_image.constBits())
    if axis == "x":
        profile_size = right - left - 1
        profile = [0] * profile_size
        sample_count = bottom - top
        for y in range(top, bottom):
            row = y * stride
            previous = pixels[row + left]
            for x in range(profile_size):
                current = pixels[row + left + x + 1]
                profile[x] += abs(current - previous)
                previous = current
    else:
        profile_size = bottom - top - 1
        profile = [0] * profile_size
        sample_count = right - left
        for y in range(profile_size):
            upper_row = (top + y) * stride
            lower_row = upper_row + stride
            total = 0
            for x in range(left, right):
                total += abs(pixels[lower_row + x] - pixels[upper_row + x])
            profile[y] = total
    return [edge / sample_count for edge in profile]


def _grid_axis_candidates(profile, axis_name):
    minimum_step = 25
    maximum_step = min(160, len(profile) // 4)
    if maximum_step < minimum_step:
        raise ValueError(f"Недостаточно данных для определения шага по оси {axis_name}.")

    baseline = sum(profile) / len(profile)
    candidates = []
    for step in range(minimum_step, maximum_step + 1):
        best_mean = 0.0
        best_count = 0
        for phase in range(step):
            positions = range(phase + 2, len(profile) - 2, step)
            samples = [
                max(
                    profile[
                        max(0, position - GRID_EDGE_POSITION_TOLERANCE_PX):
                        min(len(profile), position + GRID_EDGE_POSITION_TOLERANCE_PX + 1)
                    ]
                )
                for position in positions
            ]
            if len(samples) >= 4:
                mean = sum(samples) / len(samples)
                if mean > best_mean:
                    best_mean = mean
                    best_count = len(samples)
        if best_count >= 4:
            candidates.append((step, best_mean, best_count))

    if not candidates:
        raise ValueError(f"Не удалось найти линии сетки по оси {axis_name}.")
    best_score = max(mean / max(baseline, 1.0) for _, mean, _ in candidates)
    plausible = [
        (step, mean, count)
        for step, mean, count in candidates
        if mean / max(baseline, 1.0) >= max(1.5, best_score * 0.88)
        and mean >= baseline + 2.0
    ]
    if not plausible:
        raise ValueError(f"Не удалось надёжно определить шаг сетки по оси {axis_name}.")
    return {
        step: (mean, count, mean / max(baseline, 1.0))
        for step, mean, count in plausible
    }


def detect_grid_step(screenshot, side):
    if side not in ("left", "right"):
        raise ValueError("Для определения сетки нужно выбрать Тайник или Инвентарь.")
    if screenshot.width() < 240 or screenshot.height() < 240:
        raise ValueError("Снимок экрана слишком мал для определения сетки.")
    x_profile = _grid_edge_profile(screenshot, "x")
    y_profile = _grid_edge_profile(screenshot, "y")
    x_candidates = _grid_axis_candidates(x_profile, "вправо")
    y_candidates = _grid_axis_candidates(y_profile, "вниз")
    matching = []
    for x_step, (x_mean, x_count, x_score) in x_candidates.items():
        for y_step, (y_mean, y_count, y_score) in y_candidates.items():
            difference = abs(x_step - y_step)
            if difference <= GRID_STEP_TOLERANCE_PX:
                strength = (x_score * y_score) ** 0.5
                score = strength - 0.15 * difference / GRID_STEP_TOLERANCE_PX
                matching.append((
                    score, -max(x_step, y_step), x_step, y_step,
                    x_mean, x_count, y_mean, y_count,
                ))
    if not matching:
        raise ValueError(
            "Не удалось определить общий шаг квадратных ячеек. "
            "Выделите сетку вместе с её границами."
        )

    best_score = max(candidate[0] for candidate in matching)
    near_best = [
        candidate
        for candidate in matching
        if candidate[0] >= best_score * 0.90
    ]
    (
        _, _, x_step, y_step, x_mean, x_count, y_mean, y_count
    ) = min(
        near_best,
        key=lambda candidate: (
            max(candidate[2], candidate[3]),
            abs(candidate[2] - candidate[3]),
            -candidate[0],
        ),
    )
    step = int((x_step + y_step) / 2 + 0.5)
    DIAGNOSTIC_LOGGER.info(
        "Grid detection square_step=%s candidates=(%s,%s) "
        "edge_means=(%.2f,%.2f) lines=(%s,%s)",
        step, x_step, y_step, x_mean, y_mean, x_count, y_count,
    )
    return step, step


class GridAreaSelector(QDialog):
    def __init__(self, screenshot, screen_geometry, parent=None):
        super().__init__(parent)
        self._screenshot = screenshot
        self._selection = QRect()
        self._drag_origin = QPoint()
        self._dragging = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(screen_geometry)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def showEvent(self, event):
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def selected_image(self):
        if self._selection.isNull():
            raise ValueError("Область сетки не выбрана.")
        x_scale = self._screenshot.width() / self.width()
        y_scale = self._screenshot.height() / self.height()
        source = QRect(
            round(self._selection.left() * x_scale),
            round(self._selection.top() * y_scale),
            round(self._selection.width() * x_scale),
            round(self._selection.height() * y_scale),
        ).intersected(self._screenshot.rect())
        if source.width() < 240 or source.height() < 240:
            raise ValueError("Выделенная область слишком мала; выделите всю сетку.")
        return self._screenshot.copy(source)

    def selected_screen_rect(self):
        if self._selection.isNull():
            raise ValueError("Область не выбрана.")
        x_scale = self._screenshot.width() / self.width()
        y_scale = self._screenshot.height() / self.height()
        return QRect(
            self.x() + round(self._selection.left() * x_scale),
            self.y() + round(self._selection.top() * y_scale),
            round(self._selection.width() * x_scale),
            round(self._selection.height() * y_scale),
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawImage(self.rect(), self._screenshot)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(
            self.rect().adjusted(24, 20, -24, -20),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
            "Растяните рамку вокруг всей сетки. Enter — подтвердить, Esc — отменить.",
        )
        if not self._selection.isNull():
            source = self._selection
            x_scale = self._screenshot.width() / self.width()
            y_scale = self._screenshot.height() / self.height()
            source_image_rect = QRect(
                round(source.left() * x_scale),
                round(source.top() * y_scale),
                round(source.width() * x_scale),
                round(source.height() * y_scale),
            ).intersected(self._screenshot.rect())
            painter.drawImage(source, self._screenshot, source_image_rect)
            painter.setPen(QPen(QColor("#00c6fb"), 1))
            painter.drawRect(source.adjusted(1, 1, -1, -1))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._drag_origin = event.position().toPoint()
            self._selection = QRect(self._drag_origin, self._drag_origin)
            self._dragging = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._selection = QRect(
                self._drag_origin, event.position().toPoint()
            ).normalized()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._selection = QRect(
                self._drag_origin, event.position().toPoint()
            ).normalized()
            self._dragging = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._selection.width() > 0 and self._selection.height() > 0:
                self.accept()
            return
        super().keyPressEvent(event)


class SwitchCheckBox(QCheckBox):
    def sizeHint(self):
        label_width = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        return QSize(48 + (8 + label_width if label_width else 0), 28)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self.rect().adjusted(2, 4, -self.width() + 46, -4)
        if self.isChecked():
            track_color = QColor("#4f9b68")
        else:
            track_color = QColor("#858b91")
        if not self.isEnabled():
            track_color.setAlpha(145)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)

        knob_size = 16
        knob_x = track.right() - knob_size - 3 if self.isChecked() else track.left() + 3
        knob = track.adjusted(0, 0, 0, 0)
        knob.setLeft(int(knob_x))
        knob.setWidth(knob_size)
        knob.setTop(int(track.center().y() - knob_size / 2))
        knob.setHeight(knob_size)
        painter.setBrush(QColor("#ffffff" if self.isEnabled() else "#d2d2d2"))
        painter.drawEllipse(knob)

        if self.text():
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                54, 0, max(0, self.width() - 54), self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.text(),
            )
        if self.hasFocus():
            painter.setPen(QColor("#d4af62"))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(0, 1, -1, -1), 4, 4)


class HotkeyPoller:
    def __init__(self, worker_provider, parent):
        self._worker_provider = worker_provider
        self._parent = parent
        self._stop_event = threading.Event()
        self._pending_start = threading.Event()
        self._pending_sphere_capture = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="GlobalHotkeyPoller", daemon=True
        )

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def clear_pending_start(self):
        self._pending_start.clear()

    def clear_pending_sphere_capture(self):
        self._pending_sphere_capture.clear()

    def _handle_f4(self):
        worker = self._worker_provider()
        if worker and worker.is_busy():
            if worker.is_paused():
                if worker.resume():
                    DIAGNOSTIC_LOGGER.info("F4: automation resumed")
                    self._parent.hotkey_status_changed.emit("● Выполняется")
            elif worker.pause():
                DIAGNOSTIC_LOGGER.info("F4: pause requested")
                self._parent.hotkey_status_changed.emit("● Пауза")
            return
        if not self._pending_start.is_set():
            self._pending_start.set()
            DIAGNOSTIC_LOGGER.info("F4: queued a new automation start")
            self._parent.start_requested.emit()

    def _handle_f10(self):
        DIAGNOSTIC_LOGGER.warning("F10: emergency stop requested")
        worker = self._worker_provider()
        if worker:
            worker.emergency_exit()
        self._parent.emergency_stop_requested.emit()

    def _handle_f3(self):
        if not self._pending_sphere_capture.is_set():
            self._pending_sphere_capture.set()
            DIAGNOSTIC_LOGGER.info("F3: sphere area capture requested")
            self._parent.sphere_capture_requested.emit()

    def _run(self):
        if os.name != "nt":
            DIAGNOSTIC_LOGGER.error("Global hotkey polling requires Windows.")
            return
        try:
            user32 = ctypes.windll.user32
        except Exception:
            DIAGNOSTIC_LOGGER.exception("Unable to initialize Windows hotkey polling")
            return

        f4_was_down = False
        f3_was_down = False
        f10_was_down = False
        while not self._stop_event.is_set():
            try:
                f3_is_down = bool(user32.GetAsyncKeyState(0x72) & 0x8000)
                if f3_is_down and not f3_was_down:
                    self._handle_f3()
                f3_was_down = f3_is_down

                f4_is_down = bool(user32.GetAsyncKeyState(0x73) & 0x8000)
                if f4_is_down and not f4_was_down:
                    self._handle_f4()
                f4_was_down = f4_is_down

                f10_is_down = bool(user32.GetAsyncKeyState(0x79) & 0x8000)
                if f10_is_down and not f10_was_down:
                    self._handle_f10()
                f10_was_down = f10_is_down
            except Exception:
                DIAGNOSTIC_LOGGER.exception("Error while polling global hotkeys")
            self._stop_event.wait(0.005)


def _log_thread_stacks():
    frames = sys._current_frames()
    for thread in threading.enumerate():
        frame = frames.get(thread.ident)
        if frame is not None:
            DIAGNOSTIC_LOGGER.warning(
                "Thread stack snapshot: %s\n%s",
                thread.name,
                "".join(traceback.format_stack(frame)),
            )


# ------------------------------ config io ------------------------------

def _to_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def load_config():
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError(f"Файл настроек должен содержать JSON-объект: {CONFIG_PATH}")
    return {**DEFAULT_CONFIG, **raw}


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def resolve_path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (APP_DIR / p)


def ensure_target_file(cfg) -> Path:
    target_path = resolve_path(cfg["TARGET_FILE"])
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.touch(exist_ok=True)
    return target_path


def device_fingerprint() -> str:
    machine = ""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography"
            ) as key:
                machine, _ = winreg.QueryValueEx(key, "MachineGuid")
        except OSError:
            pass
    seed = machine or "|".join((platform.node(), platform.system(), platform.machine()))
    return hashlib.sha256(seed.encode("utf-8", "ignore")).hexdigest()[:24].upper()


def _decode_license_part(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def validate_license_blob(blob: str):
    try:
        payload_part, signature_part = str(blob).strip().split(".", 1)
        payload = _decode_license_part(payload_part)
        signature = _decode_license_part(signature_part)
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        key = Ed25519PublicKey.from_public_bytes(
            _decode_license_part(LICENSE_PUBLIC_KEY_B64)
        )
        try:
            key.verify(signature, payload)
        except InvalidSignature:
            return False, "Лицензионный ключ недействителен."

        data = json.loads(payload.decode("utf-8"))
        if not isinstance(data, dict):
            return False, "Содержимое лицензии некорректно."
        if data.get("device") != device_fingerprint():
            return False, "Лицензия привязана к другому устройству."
        expiry = int(data.get("expires", 0) or 0)
        if expiry and time.time() > expiry:
            return False, "Срок лицензии истёк."
        return True, data
    except ImportError:
        return False, "Для проверки лицензии требуется пакет cryptography."
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "Лицензионный ключ недействителен."


def get_license_status():
    if not LICENSE_PATH.is_file():
        return {"licensed": False, "message": "Лицензия не активирована"}
    try:
        license_data = json.loads(LICENSE_PATH.read_text(encoding="utf-8"))
        blob = license_data.get("license", "") if isinstance(license_data, dict) else ""
    except (OSError, json.JSONDecodeError) as exc:
        return {"licensed": False, "message": f"Не удалось прочитать лицензию: {exc}"}

    valid, result = validate_license_blob(blob)
    if valid:
        return {"licensed": True, "message": "Лицензия активирована", "license": result}
    return {"licensed": False, "message": result}


def activate_license(blob: str):
    valid, result = validate_license_blob(blob)
    if not valid:
        return {"ok": False, "error": result}
    try:
        LICENSE_DIR.mkdir(parents=True, exist_ok=True)
        LICENSE_PATH.write_text(
            json.dumps({"license": str(blob).strip()}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError as exc:
        return {"ok": False, "error": f"Не удалось сохранить лицензию: {exc}"}
    return {"ok": True, "message": "Лицензия успешно активирована."}


# ------------------------------ automation ------------------------------

def mask_to_regex(mask: str) -> str:
    parts = []
    index = 0
    while index < len(mask):
        negated_class = mask.startswith("^[", index)
        class_start = index + 1 if negated_class else index
        if class_start < len(mask) and mask[class_start] == "[":
            class_end = mask.find("]", class_start + 1)
            if class_end > class_start + 1:
                characters = mask[class_start + 1:class_end]
                class_parts = []
                char_index = 0
                while char_index < len(characters):
                    if (
                        char_index + 2 < len(characters)
                        and characters[char_index + 1] == "-"
                        and characters[char_index].isascii()
                        and characters[char_index].isalnum()
                        and characters[char_index + 2].isascii()
                        and characters[char_index + 2].isalnum()
                        and characters[char_index] <= characters[char_index + 2]
                    ):
                        class_parts.append(
                            f"{re.escape(characters[char_index])}-"
                            f"{re.escape(characters[char_index + 2])}"
                        )
                        char_index += 3
                    else:
                        class_parts.append(re.escape(characters[char_index]))
                        char_index += 1
                prefix = "^" if negated_class else ""
                parts.append(f"[{prefix}{''.join(class_parts)}]")
                index = class_end + 1
                continue
            if negated_class:
                parts.append(re.escape("^"))
                index += 1
                continue
        char = mask[index]
        if char == ".":
            parts.append(".")
        elif char in ("*", "?"):
            parts.append(".*")
        else:
            parts.append(re.escape(char))
        index += 1
    return "".join(parts)


def target_match_count(text: str, target: str) -> int:
    comparisons = list(re.finditer(r"([<>]=?)\s*([+-]?\d+(?:[.,]\d+)?)", target))
    if not comparisons:
        if any(char in target for char in (".", "*", "?", "[")):
            return sum(1 for _ in re.finditer(mask_to_regex(target), text))
        return text.count(target)

    pattern_parts = []
    comparison_groups = []
    for comparison in comparisons:
        if (
            comparison_groups
            and not target[comparison_groups[-1][-1].end():comparison.start()].strip()
        ):
            comparison_groups[-1].append(comparison)
        else:
            comparison_groups.append([comparison])

    thresholds = []
    cursor = 0
    number_pattern = r"(?:[<>]=?\s*)?([+-]?\d+(?:[.,]\d+)?)(?![\d.,])"
    for group in comparison_groups:
        pattern_parts.append(mask_to_regex(target[cursor:group[0].start()]))
        pattern_parts.append(number_pattern)
        thresholds.append([
            (comparison.group(1), float(comparison.group(2).replace(",", ".")))
            for comparison in group
        ])
        cursor = group[-1].end()
    pattern_parts.append(mask_to_regex(target[cursor:]))

    match_count = 0
    for match in re.finditer("".join(pattern_parts), text):
        values = [float(value.replace(",", ".")) for value in match.groups()]
        if all(
            all(
                value > threshold if operator == ">"
                else value < threshold if operator == "<"
                else value >= threshold if operator == ">="
                else value <= threshold
                for operator, threshold in bounds
            )
            for value, bounds in zip(values, thresholds)
        ):
            match_count += 1
    return match_count


def target_matches(text: str, target: str) -> bool:
    return target_match_count(text, target) > 0


def parse_targets(contents: str):
    groups = []
    required = []
    forbidden = []
    in_forbidden_section = False
    has_group_syntax = False
    separated = False

    def finish_group():
        nonlocal required, forbidden, in_forbidden_section, separated
        if required or forbidden:
            groups.append({"required": required, "forbidden": forbidden})
            required = []
            forbidden = []
            in_forbidden_section = False
            separated = True

    for raw_line in contents.splitlines():
        value = raw_line.strip().casefold()
        if not value:
            finish_group()
        elif value == "###":
            has_group_syntax = True
            in_forbidden_section = True
        elif in_forbidden_section:
            match = re.fullmatch(r"sum\(\s*(\d+)\s*\)\s*:\s*(.+)", value)
            if match and int(match.group(1)) >= 1:
                forbidden.append((match.group(2).strip(), int(match.group(1))))
            else:
                forbidden.append((value, 1))
        else:
            required.append(value)

    finish_group()

    if has_group_syntax or (separated and len(groups) > 1):
        return groups
    return groups[0]["required"] if groups else []


def is_grouped_targets(targets):
    return bool(targets and isinstance(targets[0], dict))


def flatten_targets(targets):
    if is_grouped_targets(targets):
        lines = []
        for index, group in enumerate(targets):
            if index:
                lines.append("")
            lines.extend(group["required"])
            if group["forbidden"]:
                lines.append("###")
                lines.extend(
                    f"sum({minimum_count}): {target}" if minimum_count > 1 else target
                    for target, minimum_count in group["forbidden"]
                )
        return lines
    return [target.strip() for target in targets if target.strip()]


def check_targets(text, targets, required, exact):
    lowered = text.casefold()

    def matching_targets(group):
        found, missing = [], []
        for target in group:
            lowered_target = target.casefold()
            matched = target_matches(lowered, lowered_target)
            (found if matched else missing).append(target)
        return found, missing

    if is_grouped_targets(targets):
        best_found, best_missing = [], None
        for group in targets:
            found, missing = matching_targets(group["required"])
            violations = [
                f"Запрещено: {target} (найдено {target_match_count(lowered, target)}; "
                f"порог {minimum_count})"
                for target, minimum_count in group["forbidden"]
                if target_match_count(lowered, target) >= minimum_count
            ]
            blockers = missing + violations
            if group["required"] and not blockers:
                return True, found, blockers
            if best_missing is None or (len(found), -len(blockers)) > (
                len(best_found), -len(best_missing)
            ):
                best_found, best_missing = found, blockers
        return False, best_found, best_missing

    if required < 1:
        raise ValueError("TARGET_REQUIRED must be >= 1.")
    found, missing = matching_targets(targets)
    success = (len(found) == required) if exact else (len(found) >= required)
    return success, found, missing


class AutomationWorker(QObject):
    """Точная копия логики multi_item_in.py, но с сигналами в GUI.

    Клики и движение — pyautogui (как в рабочем скрипте).
    Shift — pyautogui.keyDown("shiftleft").
    """

    log_line = Signal(str)
    clipboard_preview = Signal(str, str, int, int)
    finished_ok = Signal(str)
    finished_error = Signal(str)
    finished_signal = Signal()

    def __init__(self, cfg: dict, targets=None, sphere_action=None):
        super().__init__()
        self.cfg = dict(cfg)
        self.targets = targets
        if isinstance(sphere_action, list):
            self.sphere_actions = sphere_action
        elif sphere_action is None:
            self.sphere_actions = []
        else:
            self.sphere_actions = [sphere_action]
        self.running = False
        self.busy = False
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._pause_lock = threading.Lock()
        self._clipboard_queue = Queue()
        self._clipboard_thread = None
        self._clipboard_started = False
        self._thread = None
        self._current_row = 0
        self._current_col = 0
        self._total_attempts = 0

    def is_busy(self):
        return self.busy

    def start(self):
        if self.busy:
            self.log_line.emit("Автоматизация уже выполняется. Нажмите F4 для паузы или продолжения.")
            return
        self._total_attempts = 0
        self.busy = True
        self.running = True
        self._resume_event.set()
        if not self.sphere_actions or any(
            action["search"] for action in self.sphere_actions
        ):
            self._start_clipboard_logger()
        self._thread = threading.Thread(target=self._run, name="AutomationWorker", daemon=True)
        self._thread.start()

    def is_paused(self):
        return self.busy and not self._resume_event.is_set()

    def pause(self):
        if not self.busy:
            return False
        with self._pause_lock:
            if not self._resume_event.is_set():
                return False
            self._resume_event.clear()
        self.log_line.emit("Пауза запрошена; отпущу Shift на ближайшем шаге.")
        return True

    def resume(self):
        if not self.busy:
            return False
        with self._pause_lock:
            if self._resume_event.is_set():
                return False
            self._resume_event.set()
        self.log_line.emit("Продолжаю автоматизацию.")
        return True

    def stop(self):
        if not self.busy:
            return
        self.log_line.emit("Запрошена остановка. Отпускаю Shift…")
        self.running = False
        self._resume_event.set()

    def emergency_exit(self):
        self.running = False
        self._resume_event.set()
        try:
            release_cursor_clip()
        except Exception:
            DIAGNOSTIC_LOGGER.exception("Failed to release cursor clip on emergency stop")
        self.log_line.emit("АВАРИЙНАЯ ОСТАНОВКА. Отпускаю клавиши…")
        for key in ("shift", "ctrl", "alt"):
            try:
                pydirectinput.keyUp(key)
            except Exception:
                try:
                    pyautogui.keyUp(key)
                except Exception:
                    pass

    def _wait_until_resumed(self):
        if not self.running:
            return False
        if self._resume_event.is_set():
            return True

        try:
            pydirectinput.keyUp("shiftleft")
        except Exception:
            pass
        while self.running and not self._resume_event.wait(0.1):
            pass
        if self.running:
            pydirectinput.keyDown("shiftleft")
        return self.running

    def _start_clipboard_logger(self):
        if self._clipboard_started or not AUTOMATION_AVAILABLE:
            return
        log_dir = resolve_path(self.cfg["LOG_DIR"])
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / self.cfg["CLIPBOARD_LOG_FILE"]

        def worker():
            while True:
                item = self._clipboard_queue.get()
                if item is None:
                    self._clipboard_queue.task_done()
                    break
                timestamp, copied = item
                try:
                    with open(log_path, "a", encoding="utf-8") as f:
                        f.write(f"\n[{timestamp}]\n{copied.rstrip()}\n")
                except Exception as exc:
                    self.log_line.emit(f"Ошибка записи буфера в журнал: {exc}")
                finally:
                    self._clipboard_queue.task_done()

        self._clipboard_thread = threading.Thread(target=worker, daemon=True)
        self._clipboard_thread.start()
        self._clipboard_started = True

    def _read_item_text(self):
        pyperclip.copy("")
        try:
            pydirectinput.keyDown("ctrl")
            pydirectinput.press("c")
            time.sleep(0.01)
            pydirectinput.keyUp("ctrl")
        finally:
            try:
                pydirectinput.keyUp("ctrl")
            finally:
                pydirectinput.keyUp("alt")

        copy_delay = float(self.cfg["COPY_DELAY"])
        deadline = time.monotonic() + max(copy_delay, 0.25)
        text = ""
        while time.monotonic() < deadline:
            text = pyperclip.paste()
            if text.strip():
                break
            time.sleep(0.01)

        if not text.strip():
            return None

        self.clipboard_preview.emit(
            datetime.now().strftime("%H:%M:%S"),
            text,
            self._current_col,
            self._current_row,
        )
        self._clipboard_queue.put(
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), text)
        )
        return text

    def _move_smooth(self, dx, dy):
        # Как в рабочем скрипте: pyautogui.moveRel с tween.
        if not self.running:
            return
        if not self._wait_until_resumed():
            return
        pyautogui.moveRel(
            dx, dy,
            duration=float(self.cfg["MOVE_DURATION"]),
            tween=pyautogui.easeInOutQuad,
        )

    def _save_targets_to_log(self, targets):
        log_dir = resolve_path(self.cfg["LOG_DIR"])
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / self.cfg["TARGET_LOG_FILE"]

        current = flatten_targets(targets)
        if not current:
            return
        new_key = tuple(sorted(set(v.casefold() for v in current)))

        existing = set()
        if log_path.exists():
            block = []
            for raw in log_path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if line == LOG_SEPARATOR:
                    vals = [x.casefold() for x in block if x]
                    if vals:
                        existing.add(tuple(sorted(set(vals))))
                    block = []
                elif line:
                    block.append(line)
            vals = [x.casefold() for x in block if x]
            if vals:
                existing.add(tuple(sorted(set(vals))))

        if new_key in existing:
            self.log_line.emit("Этот набор целей уже есть в журнале; пропускаю запись.")
            return

        with open(log_path, "a", encoding="utf-8") as f:
            if log_path.exists() and log_path.stat().st_size > 0:
                f.write("\n")
            f.write(LOG_SEPARATOR + "\n")
            for v in current:
                f.write(v + "\n")
            f.write(LOG_SEPARATOR + "\n")
        self.log_line.emit(f"Новый набор целей сохранён: {log_path}.")

    def _process_item(self, row, col, targets, total_rows, total_cols):
        if not self._wait_until_resumed():
            return False

        required = int(self.cfg["TARGET_REQUIRED"])
        exact = _to_bool(self.cfg["TARGET_EXACT"])
        max_attempts = int(self.cfg["MAX_ATTEMPTS"])
        click_delay = float(self.cfg["CLICK_DELAY"])

        self.log_line.emit(f"\n--- Строка {row}/{total_rows}, столбец {col}/{total_cols} ---")

        attempts = 0
        self._current_row = row
        self._current_col = col
        text = self._read_item_text()
        if text is None:
            self.log_line.emit("Не удалось прочитать описание предмета. Останавливаюсь.")
            return False

        success, found, missing = check_targets(text, targets, required, exact)
        denominator = len(found) + len(missing)
        requirement = (
            f"все {denominator} значений одной группы"
            if is_grouped_targets(targets)
            else f"нужно {required}"
        )
        if success:
            self.log_line.emit(
                f"Условие уже выполнено: найдено {len(found)}/{denominator} "
                f"({requirement}). Совпадения: {found}"
            )
            return True
        self.log_line.emit(
            f"Найдено {len(found)}/{denominator} ({requirement}). Не найдены: {missing}"
        )

        while self.running and attempts < max_attempts:
            if not self._wait_until_resumed():
                break
            click_started = time.monotonic()
            pyautogui.click()
            attempts += 1
            self._total_attempts += 1
            time.sleep(click_delay)

            if not self._wait_until_resumed():
                break
            copy_started = time.monotonic()
            text = self._read_item_text()
            copy_elapsed = time.monotonic() - copy_started
            cycle_elapsed = time.monotonic() - click_started
            if cycle_elapsed >= 0.75:
                DIAGNOSTIC_LOGGER.warning(
                    "Slow item cycle row=%s column=%s attempt=%s click_delay=%.3fs "
                    "copy_wait=%.3fs total=%.3fs",
                    row, col, attempts, click_delay, copy_elapsed, cycle_elapsed,
                )
            if text is None:
                self.log_line.emit("Не удалось прочитать обновлённое описание. Останавливаюсь.")
                return False

            self.log_line.emit(
                f"Строка {row}, столбец {col}: попытка {attempts}/{max_attempts}"
            )

            success, found, missing = check_targets(text, targets, required, exact)
            if success:
                denominator = len(found) + len(missing)
                requirement = (
                    f"все {denominator} значений одной группы"
                    if is_grouped_targets(targets)
                    else f"нужно {required}"
                )
                self.log_line.emit(
                    f"УСЛОВИЕ ВЫПОЛНЕНО: найдено {len(found)}/{denominator} "
                    f"({requirement}). Совпадения: {found}"
                )
                return True
            denominator = len(found) + len(missing)
            self.log_line.emit(f"Найдено {len(found)}/{denominator}. Ещё нужны: {missing}")

        if attempts >= max_attempts:
            self.log_line.emit(f"Достигнут лимит попыток: строка {row}, столбец {col}.")
        return False

    def _move_to_sphere_and_return(self, sphere, origin):
        if not self._wait_until_resumed():
            return False
        sphere_x = int(sphere["x"]) + (int(sphere["width"]) - 1) // 2
        sphere_y = int(sphere["y"]) + (int(sphere["height"]) - 1) // 2
        pyautogui.moveTo(
            sphere_x,
            sphere_y,
            duration=float(self.cfg["MOVE_DURATION"]),
            tween=pyautogui.easeInOutQuad,
        )
        pyautogui.click(button="right")
        time.sleep(float(self.cfg["CLICK_DELAY"]))
        if not self._wait_until_resumed():
            return False
        origin_x = origin.x() if callable(origin.x) else origin.x
        origin_y = origin.y() if callable(origin.y) else origin.y
        pyautogui.moveTo(
            origin_x,
            origin_y,
            duration=float(self.cfg["MOVE_DURATION"]),
            tween=pyautogui.easeInOutQuad,
        )
        return self.running

    def _move_to_random_point(self, origin):
        distance = int(self.cfg["RANDOM_MOVE_DISTANCE"])
        origin_x = origin.x() if callable(origin.x) else origin.x
        origin_y = origin.y() if callable(origin.y) else origin.y
        screen_width, screen_height = pyautogui.size()
        target_x = random.randint(
            max(0, int(origin_x) - distance),
            min(screen_width - 1, int(origin_x) + distance),
        )
        target_y = random.randint(
            max(0, int(origin_y) - distance),
            min(screen_height - 1, int(origin_y) + distance),
        )
        pyautogui.moveTo(
            target_x,
            target_y,
            duration=float(self.cfg["RANDOM_MOVE_DURATION"]),
            tween=pyautogui.easeInOutQuad,
        )

    def _run_sphere_action(self, action):
        sphere = action["sphere"]
        count = action["count"]
        searching = action["search"]
        origin = pyautogui.position()
        targets = self.targets or []
        required = int(self.cfg["TARGET_REQUIRED"])
        exact = _to_bool(self.cfg["TARGET_EXACT"])
        self.log_line.emit(
            f"Сфера «{sphere['name']}»: "
            f"{'поиск' if searching else 'применение'} до {count} раз."
        )

        if searching:
            if not targets:
                raise ValueError("В верхнем поле «Цель» не заданы условия поиска.")
            text = self._read_item_text()
            if text is None:
                raise RuntimeError("Не удалось прочитать описание предмета.")
            success, found, missing = check_targets(text, targets, required, exact)
            if success:
                self.log_line.emit(
                    f"Условие уже выполнено: найдено {len(found)} совпадений."
                )
                return True

        if not self._move_to_sphere_and_return(sphere, origin):
            return False

        pyautogui.keyDown("shiftleft")
        try:
            for attempt in range(1, count + 1):
                if not self.running or not self._wait_until_resumed():
                    return False
                if _to_bool(self.cfg.get("RANDOM_MOVE")):
                    self._move_to_random_point(origin)
                cursor_pinned = False
                try:
                    if _to_bool(self.cfg.get("PIN_MOUSE")):
                        clip_cursor_to_current_position()
                        cursor_pinned = True
                    pyautogui.click(button="left")
                    self._total_attempts += 1
                    self.log_line.emit(
                        f"Сфера «{sphere['name']}»: применение {attempt}/{count}."
                    )
                    time.sleep(float(self.cfg["CLICK_DELAY"]))
                finally:
                    if cursor_pinned:
                        release_cursor_clip()
                if not searching:
                    continue

                text = self._read_item_text()
                if text is None:
                    raise RuntimeError(
                        "Не удалось прочитать обновлённое описание предмета."
                    )
                success, found, missing = check_targets(
                    text, targets, required, exact
                )
                denominator = len(found) + len(missing)
                self.log_line.emit(
                    f"Найдено {len(found)}/{denominator}. Ещё нужны: {missing}"
                )
                if success:
                    self.log_line.emit(
                        f"УСЛОВИЕ ВЫПОЛНЕНО: найдены совпадения {found}."
                    )
                    return True
        finally:
            try:
                pyautogui.keyUp("shiftleft")
            finally:
                if _to_bool(self.cfg.get("RANDOM_MOVE")) and self.running:
                    origin_x = origin.x() if callable(origin.x) else origin.x
                    origin_y = origin.y() if callable(origin.y) else origin.y
                    pyautogui.moveTo(
                        origin_x,
                        origin_y,
                        duration=float(self.cfg["MOVE_DURATION"]),
                        tween=pyautogui.easeInOutQuad,
                    )
        if searching and self.running:
            raise RuntimeError(
                f"Совпадения не найдены за {count} применений сферы."
            )
        return not self.running or self._total_attempts > 0

    def _run(self):
        try:
            if not AUTOMATION_AVAILABLE:
                self.finished_error.emit(f"Модули автоматизации не установлены: {_AUTOMATION_IMPORT_ERROR}")
                return
            if self.sphere_actions:
                for action in self.sphere_actions:
                    if not self.running:
                        break
                    if not self._run_sphere_action(action):
                        if self.running:
                            self.finished_error.emit(
                                "Не удалось завершить команду конструктора."
                            )
                        return
                if not self.running:
                    self.finished_ok.emit("Обработка конструктора остановлена.")
                else:
                    self.finished_ok.emit(
                        f"Конструктор выполнен: {self._total_attempts} кликов."
                    )
                return

            if self.targets is None:
                target_path = ensure_target_file(self.cfg)
                targets = parse_targets(target_path.read_text(encoding="utf-8-sig"))
            else:
                targets = self.targets
            if not targets:
                self.finished_error.emit("Файл target.txt пуст.")
                return

            required = int(self.cfg["TARGET_REQUIRED"])
            if not is_grouped_targets(targets) and required < 1:
                self.finished_error.emit("TARGET_REQUIRED должен быть не меньше 1.")
                return
            if not is_grouped_targets(targets) and required > len(targets):
                self.finished_error.emit(
                    f"TARGET_REQUIRED ({required}) больше числа целей в target.txt ({len(targets)})."
                )
                return

            total_cols = max(1, int(self.cfg["COLUMNS"]))
            total_rows = max(1, int(self.cfg["ROWS"]))
            step_x = int(self.cfg["MOVE_RIGHT_PIXELS"])
            step_y = int(self.cfg["MOVE_DOWN_PIXELS"])
            if _to_bool(self.cfg.get("PIN_MOUSE")) and (total_cols > 1 or total_rows > 1):
                raise ValueError(
                    "При закреплённой мыши сетка должна быть 1 x 1; "
                    "иначе курсор не сможет перейти к следующим ячейкам."
                )

            self._save_targets_to_log(targets)

            if is_grouped_targets(targets):
                requirement = f"все значения любой из {len(targets)} групп"
            else:
                mode_text = "ровно" if _to_bool(self.cfg["TARGET_EXACT"]) else "не менее"
                requirement = f"{mode_text} {required} из {len(targets)}"
            self.log_line.emit(
                f"Сетка: {total_cols} x {total_rows}; шаг {step_x}/{step_y} пикс.; "
                f"условие: {requirement}."
            )
            self.log_line.emit("Перед запуском наведите курсор на предмет в левом верхнем углу.")

            if _to_bool(self.cfg.get("PIN_MOUSE")):
                clip_cursor_to_current_position()
                self.log_line.emit("Курсор закреплён на текущем месте до завершения.")

            if not self.running:
                return
            # Как в рабочем скрипте: shiftleft через pyautogui.
            pyautogui.keyDown("shiftleft")
            time.sleep(0.10)
            self.log_line.emit("Shift зажат на время всей обработки.")

            for row in range(1, total_rows + 1):
                if not self.running:
                    break
                for col in range(1, total_cols + 1):
                    if not self.running:
                        break

                    found = self._process_item(row, col, targets, total_rows, total_cols)
                    if not self.running:
                        break
                    if not found:
                        self.finished_error.emit(
                            "Совпадений нет или предмет не удалось прочитать. Останавливаю обработку сетки."
                        )
                        return

                    if col < total_cols:
                        self._move_smooth(step_x, 0)
                        time.sleep(0.10)

                if self.running and row < total_rows:
                    if total_cols > 1:
                        self._move_smooth(-step_x * (total_cols - 1), 0)
                    self._move_smooth(0, step_y)
                    time.sleep(0.10)

            self.finished_ok.emit("Обработка сетки завершена.")

        except pyautogui.FailSafeException:
            DIAGNOSTIC_LOGGER.exception("PyAutoGUI fail-safe stopped automation")
            self.finished_error.emit("Сработала защита PyAutoGUI.")
        except Exception as exc:
            DIAGNOSTIC_LOGGER.exception("Automation worker stopped due to an error")
            self.finished_error.emit(f"Остановка из-за ошибки: {exc}")
        finally:
            try:
                release_cursor_clip()
            except Exception:
                DIAGNOSTIC_LOGGER.exception("Failed to release cursor clip")
            try:
                pyautogui.keyUp("shiftleft")
            except Exception:
                pass
            self.running = False
            self.busy = False
            self.log_line.emit(f"количество попыток: {self._total_attempts}")
            self.finished_signal.emit()


# -------------------------------- GUI --------------------------------

class MainWindow(QMainWindow):
    start_requested = Signal()
    sphere_capture_requested = Signal()
    hotkey_status_changed = Signal(str)
    emergency_stop_requested = Signal()

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.worker = None
        self._clipboard_history = []
        self._targets_dirty = False
        self._config_dirty_keys = set()
        self._grid_detection_pending = False
        self._sphere_capture_pending = False
        self._selected_sphere = None
        self._last_ui_heartbeat = time.monotonic()

        self.setWindowTitle("Панель автоматизации PoE 2")
        self.setStyleSheet("""
            QWidget { background:transparent; color:#ffffff; font-family:Segoe UI; font-size:10pt; }
            QMainWindow { border:1px solid #808080; }
            QGroupBox { background:rgba(15,22,31,98); border:1px solid #808080; border-radius:10px; margin-top:10px; padding:7px; font-weight:600; }
            QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 4px; color:#ffffff; }
            QPushButton { color:#ffffff; background:rgba(45,57,70,255); border:1px solid #808080; border-radius:8px; padding:6px 12px; }
            QPushButton:hover { background:rgba(92,71,47,255); }
            QPushButton#gridDetectionButton:checked { background:rgba(155,113,62,255); border:2px solid #d7a45d; font-weight:700; }
            QPushButton:disabled { background:rgba(26,34,46,216); color:#ffffff; }
            QPushButton#primaryButton { color:#ffffff; background:rgba(155,113,62,255); border-color:#d7a45d; font-weight:600; }
            QTextEdit { color:#ffffff; background:rgba(34,45,58,178); border:1px solid #808080; border-radius:8px; padding:5px; }
            QLineEdit, QSpinBox, QDoubleSpinBox { color:#ffffff; background:rgba(34,45,58,178); border:1px solid #808080; border-radius:8px; padding:1px 8px; }
            QScrollArea { background:transparent; border:none; }
            QScrollBar:vertical { width:10px; background:#f1f5f9; border-radius:5px; margin:0; }
            QScrollBar::handle:vertical { min-height:24px; border-radius:5px; background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #d3d3d3,stop:1 #333333); }
            QScrollBar:horizontal { height:10px; background:#f1f5f9; border-radius:5px; margin:0; }
            QScrollBar::handle:horizontal { min-width:24px; border-radius:5px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #d3d3d3,stop:1 #333333); }
            QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
            QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
            QCheckBox { padding:4px 0; }
            QLabel#muted { color:#ffffff; }
        """)

        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            window_width = int(available.width() * 0.80)
            window_height = int(available.height() * 0.80)
            self.resize(window_width, window_height)
            self.setMinimumSize(320, 240)
            self.move(
                available.left() + (available.width() - window_width) // 2,
                available.top() + (available.height() - window_height) // 2,
            )

        root = QWidget()
        root.setObjectName("rootWidget")
        background_path = ROOT / "poe_trade_background.png"
        if background_path.is_file():
            background_url = background_path.as_posix().replace('"', '\\"')
            root.setStyleSheet(
                f'QWidget#rootWidget {{ border-image:url("{background_url}") 0 0 0 0 stretch stretch; }}'
            )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        header_panel = QWidget()
        header_panel.setObjectName("headerPanel")
        header_panel.setStyleSheet(
            "QWidget#headerPanel { background:rgba(15,22,31,98); "
            "border:1px solid #808080; border-radius:10px; }"
        )
        header = QHBoxLayout(header_panel)
        titlecol = QVBoxLayout()
        title = QLabel("АВТОМАТИЗАЦИЯ POE 2")
        title.setStyleSheet("color:#d4af62;font-size:16pt;font-weight:700;letter-spacing:1px;")
        subtitle = QLabel(
            "F3 — запомнить сферу • F4 — запуск/пауза/продолжение "
            "• F10 — аварийная остановка"
        )
        subtitle.setObjectName("muted")
        titlecol.addWidget(title)
        titlecol.addWidget(subtitle)
        header.addLayout(titlecol)
        header.addStretch()
        self.status = QLabel("● Интерфейс готов")
        self.status.setStyleSheet("color:#ffffff;font-weight:600;")
        header.addWidget(self.status)
        grid_detection_panel = QVBoxLayout()
        grid_detection_panel.setSpacing(2)
        self.grid_detection_button = QPushButton("Определить сетку")
        self.grid_detection_button.setObjectName("gridDetectionButton")
        self.grid_detection_button.setCheckable(True)
        self.grid_detection_button.setToolTip(
            "Включите режим, выберите область и нажмите F4. "
            "Шаг по горизонтали и вертикали определяется одинаковым, "
            "поскольку ячейки квадратные; сетка может быть прямоугольной."
        )
        self.grid_detection_button.toggled.connect(self._on_grid_detection_toggled)
        grid_detection_panel.addWidget(self.grid_detection_button)
        grid_side_frame = QFrame()
        grid_side_frame.setObjectName("gridSideFrame")
        grid_side_frame.setStyleSheet(
            "QFrame#gridSideFrame { border:1px solid #ffffff; "
            "border-radius:5px; background:rgba(15,22,31,80); } "
            "QFrame#gridSideFrame QCheckBox { border:none; background:transparent; }"
        )
        grid_side_row = QHBoxLayout(grid_side_frame)
        grid_side_row.setContentsMargins(8, 2, 8, 2)
        grid_side_row.setSpacing(6)
        self.grid_side_group = QButtonGroup(self)
        self.grid_side_group.setExclusive(True)
        self.stash_grid_checkbox = QCheckBox("Тайник")
        self.inventory_grid_checkbox = QCheckBox("Инвентарь")
        self.stash_grid_checkbox.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.inventory_grid_checkbox.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.grid_side_group.addButton(self.stash_grid_checkbox)
        self.grid_side_group.addButton(self.inventory_grid_checkbox)
        self.stash_grid_checkbox.setChecked(True)
        grid_side_row.addWidget(self.stash_grid_checkbox)
        grid_side_row.addWidget(self.inventory_grid_checkbox)
        grid_detection_panel.addWidget(grid_side_frame)
        header.addLayout(grid_detection_panel)
        layout.addWidget(header_panel)

        license_box = QGroupBox("Лицензия")
        license_box.setVisible(IS_FROZEN)
        license_layout = QGridLayout(license_box)
        self.license_status = QLabel()
        license_layout.addWidget(self.license_status, 0, 0, 1, 2)

        refresh_license_button = QPushButton("Обновить")
        refresh_license_button.clicked.connect(self.refresh_license_status)
        license_layout.addWidget(refresh_license_button, 0, 2)

        fingerprint_label = QLabel("ID устройства (для выдачи ключа)")
        self.fingerprint_input = QLineEdit(device_fingerprint())
        self.fingerprint_input.setReadOnly(True)
        self.fingerprint_input.setFont(QFont("Consolas", 10))
        license_field_width = (
            self.fingerprint_input.sizeHint().width() * 2
        )
        self.fingerprint_input.setFixedWidth(license_field_width)
        self.fingerprint_input.setMaximumWidth(license_field_width)
        copy_fingerprint_button = QPushButton("Копировать ID")
        copy_fingerprint_button.setObjectName("copyFingerprintButton")
        copy_fingerprint_button.clicked.connect(self.copy_fingerprint)
        license_layout.addWidget(fingerprint_label, 1, 0)
        license_layout.addWidget(self.fingerprint_input, 1, 1)
        license_layout.addWidget(copy_fingerprint_button, 1, 2)

        key_label = QLabel("Лицензионный ключ")
        self.license_key_input = QLineEdit()
        self.license_key_input.setPlaceholderText("Вставьте ключ лицензии")
        self.license_key_input.setClearButtonEnabled(True)
        self.license_key_input.setFixedWidth(license_field_width)
        self.license_key_input.setMaximumWidth(license_field_width)
        activate_button = QPushButton("Активировать")
        activate_button.setObjectName("activateLicenseButton")
        activate_button.setObjectName("primaryButton")
        activate_button.clicked.connect(self.activate_license_from_ui)
        license_layout.addWidget(key_label, 2, 0)
        license_layout.addWidget(self.license_key_input, 2, 1)
        license_layout.addWidget(activate_button, 2, 2)
        license_layout.setColumnStretch(3, 1)
        layout.addWidget(license_box)

        body = QGridLayout()
        body.setSpacing(8)

        settings = QGroupBox("Параметры автоматизации")
        sg = QGridLayout(settings)
        self.widgets = {}
        row = 0
        for key, label, kind in EDITABLE_FIELDS:
            if kind == "bool":
                w = QCheckBox()
                w.setChecked(_to_bool(self.cfg.get(key, DEFAULT_CONFIG.get(key, False))))
            elif kind == "float":
                w = QDoubleSpinBox()
                w.setRange(-10000.0, 10000.0)
                w.setDecimals(3)
                w.setSingleStep(0.05)
                w.setValue(float(self.cfg.get(key, DEFAULT_CONFIG.get(key, 0.0))))
            else:
                w = QSpinBox()
                w.setRange(-10000, 10000)
                w.setValue(int(self.cfg.get(key, DEFAULT_CONFIG.get(key, 0))))
            self.widgets[key] = (w, kind)
            if kind == "bool":
                w.setText(label)
                w.toggled.connect(
                    lambda _checked, setting=key: self._mark_config_dirty(setting)
                )
                sg.addWidget(
                    w, row, 0, 1, 2,
                    alignment=Qt.AlignmentFlag.AlignCenter,
                )
                row += 1
            else:
                w.valueChanged.connect(
                    lambda _value, setting=key: self._mark_config_dirty(setting)
                )
                field_label = QLabel(label)
                field_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                w.setAlignment(Qt.AlignmentFlag.AlignLeft)
                if key == "COPY_DELAY":
                    tooltip = (
                        "Максимальное ожидание текста в буфере после Ctrl+C. "
                        "Ожидание заканчивается раньше, если текст уже появился; "
                        "минимум — 0,25 секунды."
                    )
                    field_label.setToolTip(tooltip)
                    w.setToolTip(tooltip)
                sg.addWidget(field_label, row, 0, 1, 2)
                sg.addWidget(w, row + 1, 0, 1, 2)
                row += 2
                if key == "TARGET_REQUIRED":
                    self.group_mode_toggle = SwitchCheckBox()
                    self.group_mode_toggle.setEnabled(False)
                    self.group_mode_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                    self.group_mode_label = QLabel("Группы")
                    sg.addWidget(
                        self.group_mode_toggle, row, 0,
                        alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    )
                    sg.addWidget(self.group_mode_label, row, 1)
                    row += 1

        self.pin_mouse_toggle = SwitchCheckBox("Закрепить мышку")
        self.pin_mouse_toggle.setToolTip(
            "Фиксирует курсор в текущей точке от запуска до завершения. "
            "Работает только с сеткой 1 x 1."
        )
        self.pin_mouse_toggle.setChecked(_to_bool(self.cfg.get("PIN_MOUSE", False)))
        self.pin_mouse_toggle.toggled.connect(
            lambda _checked: self._mark_config_dirty("PIN_MOUSE")
        )
        self.widgets["PIN_MOUSE"] = (self.pin_mouse_toggle, "bool")
        sg.addWidget(self.pin_mouse_toggle, row, 0, 1, 2)
        row += 1

        resetbtn = QPushButton("Сбросить")
        resetbtn.clicked.connect(self.reset_settings)
        sg.addWidget(resetbtn, row, 0, 1, 2)
        body.addWidget(settings, 0, 0, 2, 1)

        run_box = QGroupBox("Журнал автоматизации")
        run_box.setMinimumWidth(347)
        rb = QVBoxLayout(run_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Здесь появятся сообщения автоматизации…")
        rb.addWidget(self.log_view)

        targets_box = QGroupBox("Цель")
        targets_layout = QVBoxLayout(targets_box)
        self.target_editor = QTextEdit()
        self.target_editor.setPlaceholderText(
            "Введите целевые строки — формат такой же, как в target.txt."
        )
        self.target_editor.textChanged.connect(self._on_targets_edited)
        targets_layout.addWidget(self.target_editor, 1)
        target_actions = QHBoxLayout()
        previous_targets_button = QPushButton("Прошлые цели")
        previous_targets_button.clicked.connect(self.show_target_history)
        target_actions.addWidget(previous_targets_button)
        save_targets_button = QPushButton("Сохранить цель")
        save_targets_button.clicked.connect(self.save_targets_from_ui)
        target_actions.addWidget(save_targets_button)
        target_actions.addStretch(1)
        find_preset_button = QPushButton("Найти пресет")
        find_preset_button.clicked.connect(self.show_target_presets)
        target_actions.addWidget(find_preset_button)
        save_preset_button = QPushButton("Сохранить пресет")
        save_preset_button.clicked.connect(self.save_target_preset_dialog)
        target_actions.addWidget(save_preset_button)
        targets_layout.addLayout(target_actions)
        body.addWidget(run_box, 0, 1)

        attempts_box = QGroupBox("Попытки")
        attempts_box.setObjectName("attemptsBox")
        attempts_layout = QVBoxLayout(attempts_box)
        self.attempts_search = QLineEdit()
        self.attempts_search.setPlaceholderText("Поиск по полным описаниям предметов…")
        self.attempts_search.textChanged.connect(self._render_attempts)
        attempts_layout.addWidget(self.attempts_search)
        self._attempts_render_timer = QTimer(self)
        self._attempts_render_timer.setSingleShot(True)
        self._attempts_render_timer.setInterval(100)
        self._attempts_render_timer.timeout.connect(self._render_attempts)
        self.attempts_scroll = QScrollArea()
        self.attempts_scroll.setWidgetResizable(True)
        self.attempts_scroll.setMinimumHeight(110)
        self.attempts_container = QWidget()
        self.attempts_cards_layout = QVBoxLayout(self.attempts_container)
        self.attempts_cards_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.attempts_scroll.setWidget(self.attempts_container)
        attempts_layout.addWidget(self.attempts_scroll)

        functions_box = QGroupBox("Функции")
        functions_box.setObjectName("functionsBox")
        functions_layout = QVBoxLayout(functions_box)
        self.function_input = QLineEdit()
        self.function_input.setPlaceholderText("Текст для текущей строки цели")
        functions_layout.addWidget(self.function_input)

        function_buttons = QHBoxLayout()
        self.function_done_button = QPushButton("Готово")
        self.function_done_button.clicked.connect(self.insert_function_text)
        function_buttons.addStretch(1)
        function_buttons.addWidget(self.function_done_button)
        function_buttons.addStretch(1)
        functions_layout.addLayout(function_buttons)

        forbidden_button_row = QHBoxLayout()
        forbidden_button_row.addStretch(1)
        no_search_button = QPushButton("Не искать")
        no_search_button.setObjectName("insertForbiddenMarker")
        no_search_button.setToolTip("Вставить маркер ### для свойств, которые не должны встречаться.")
        no_search_button.clicked.connect(self.insert_forbidden_marker)
        forbidden_button_row.addWidget(no_search_button)
        forbidden_button_row.addStretch(1)
        functions_layout.addLayout(forbidden_button_row)

        self.numeric_range_mode_label = QLabel("Строго/равно")
        self.numeric_range_mode_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        functions_layout.addWidget(self.numeric_range_mode_label)
        self.numeric_range_mode_toggle = SwitchCheckBox()
        self.numeric_range_mode_toggle.setToolTip(
            "Выключено: строгие границы (> и <). Включено: границы с равенством (>= и <=)."
        )
        self.numeric_range_mode_toggle.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        toggle_row = QHBoxLayout()
        toggle_row.addStretch(1)
        toggle_row.addWidget(self.numeric_range_mode_toggle)
        toggle_row.addStretch(1)
        functions_layout.addLayout(toggle_row)

        numeric_range_row = QHBoxLayout()
        numeric_range_row.setSpacing(4)
        self.interval_start_input = QLineEdit()
        self.interval_start_input.setPlaceholderText("От: 50")
        self.interval_start_input.setToolTip("Введите числовую нижнюю границу.")
        self.interval_start_input.setMinimumWidth(45)
        self.interval_end_input = QLineEdit()
        self.interval_end_input.setPlaceholderText("До: 100")
        self.interval_end_input.setToolTip("Введите числовую верхнюю границу.")
        self.interval_end_input.setMinimumWidth(45)
        numeric_range_button = QPushButton("Задать диапазон")
        numeric_range_button.clicked.connect(self.insert_interval_mask)
        numeric_range_row.addWidget(self.interval_start_input, 1)
        numeric_range_row.addWidget(self.interval_end_input, 1)
        numeric_range_row.addWidget(numeric_range_button)
        functions_layout.addLayout(numeric_range_row)

        character_range_row = QHBoxLayout()
        character_range_row.setSpacing(4)
        self.character_range_start_input = QLineEdit()
        self.character_range_start_input.setPlaceholderText("От: 2")
        self.character_range_start_input.setToolTip("Введите одну цифру от 0 до 9.")
        self.character_range_start_input.setMaxLength(1)
        self.character_range_start_input.setMinimumWidth(45)
        self.character_range_end_input = QLineEdit()
        self.character_range_end_input.setPlaceholderText("До: 4")
        self.character_range_end_input.setToolTip("Введите одну цифру от 0 до 9.")
        self.character_range_end_input.setMaxLength(1)
        self.character_range_end_input.setMinimumWidth(45)
        character_range_button = QPushButton("Задать интервал")
        character_range_button.clicked.connect(self.insert_character_range)
        negation_button = QPushButton("Отрицание")
        negation_button.clicked.connect(
            lambda checked=False: self.insert_character_range(negated=True)
        )
        character_range_row.addWidget(self.character_range_start_input, 1)
        character_range_row.addWidget(self.character_range_end_input, 1)
        character_range_row.addWidget(character_range_button)
        character_range_row.addWidget(negation_button)
        functions_layout.addLayout(character_range_row)
        functions_layout.addStretch(1)

        body.addWidget(attempts_box, 0, 2, 1, 2)
        body.addWidget(targets_box, 1, 1, 1, 2)
        body.addWidget(functions_box, 1, 3)

        body.setColumnStretch(0, 12)
        body.setColumnStretch(1, 17)
        body.setColumnStretch(2, 27)
        body.setColumnStretch(3, 44)
        body.setRowStretch(0, 3)
        body.setRowStretch(1, 2)
        layout.addLayout(body)

        constructor_box = QGroupBox("Конструктор Автоматизации")
        constructor_layout = QVBoxLayout(constructor_box)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Поиск"))
        self.automation_mode_toggle = SwitchCheckBox()
        self.automation_mode_toggle.setToolTip(
            "Выберите, какой алгоритм будет запускаться по F4."
        )
        mode_row.addWidget(self.automation_mode_toggle)
        mode_row.addWidget(QLabel("Конструктор"))
        mode_row.addStretch(1)
        constructor_layout.addLayout(mode_row)

        self.constructor_content = QWidget()
        constructor_content_layout = QHBoxLayout(self.constructor_content)
        constructor_controls = QVBoxLayout()
        random_settings_row = QHBoxLayout()
        random_distance_column = QVBoxLayout()
        random_distance_column.addWidget(QLabel("Случайно расстояние"))
        self.random_move_distance = QSpinBox()
        self.random_move_distance.setRange(0, 10000)
        self.random_move_distance.setValue(
            int(self.cfg.get("RANDOM_MOVE_DISTANCE", DEFAULT_CONFIG["RANDOM_MOVE_DISTANCE"]))
        )
        self.random_move_distance.valueChanged.connect(
            lambda _value: self._mark_config_dirty("RANDOM_MOVE_DISTANCE")
        )
        self.widgets["RANDOM_MOVE_DISTANCE"] = (self.random_move_distance, "int")
        random_distance_column.addWidget(self.random_move_distance)
        random_settings_row.addLayout(random_distance_column)

        random_duration_column = QVBoxLayout()
        random_duration_column.addWidget(QLabel("Длительность случайного перемещения"))
        self.random_move_duration = QDoubleSpinBox()
        self.random_move_duration.setRange(0.0, 10.0)
        self.random_move_duration.setDecimals(3)
        self.random_move_duration.setSingleStep(0.05)
        self.random_move_duration.setValue(
            float(self.cfg.get("RANDOM_MOVE_DURATION", DEFAULT_CONFIG["RANDOM_MOVE_DURATION"]))
        )
        self.random_move_duration.valueChanged.connect(
            lambda _value: self._mark_config_dirty("RANDOM_MOVE_DURATION")
        )
        self.widgets["RANDOM_MOVE_DURATION"] = (self.random_move_duration, "float")
        random_duration_column.addWidget(self.random_move_duration)
        random_settings_row.addLayout(random_duration_column)
        constructor_controls.addLayout(random_settings_row)

        random_mode_row = QHBoxLayout()
        self.random_move_toggle = SwitchCheckBox("Случайное перемещение")
        self.random_move_toggle.setChecked(
            _to_bool(self.cfg.get("RANDOM_MOVE", DEFAULT_CONFIG["RANDOM_MOVE"]))
        )
        self.random_move_toggle.toggled.connect(
            lambda checked: self._on_random_move_toggled(checked, mark_dirty=True)
        )
        self.widgets["RANDOM_MOVE"] = (self.random_move_toggle, "bool")
        random_mode_row.addWidget(self.random_move_toggle)
        random_mode_row.addStretch(1)
        self.random_move_state_label = QLabel()
        random_mode_row.addWidget(self.random_move_state_label)
        constructor_controls.addLayout(random_mode_row)
        self._on_random_move_toggled(self.random_move_toggle.isChecked())

        self.sphere_name_input = QLineEdit()
        self.sphere_name_input.setPlaceholderText("Название сферы")
        self.sphere_name_input.setFixedHeight(
            round(self.sphere_name_input.sizeHint().height() * 1.5)
        )
        constructor_controls.addWidget(self.sphere_name_input)
        remember_sphere_button = QPushButton("Запомнить сферу (F3)")
        remember_sphere_button.setToolTip(
            "Введите название и нажмите F3, затем выделите область экрана."
        )
        remember_sphere_button.clicked.connect(self._begin_sphere_capture)
        constructor_controls.addWidget(remember_sphere_button)
        choose_sphere_button = QPushButton("Выбрать сферу")
        choose_sphere_button.clicked.connect(self.show_sphere_glossary)
        constructor_controls.addWidget(choose_sphere_button)
        self.selected_sphere_label = QLabel("Сфера не выбрана")
        self.selected_sphere_label.setWordWrap(True)
        constructor_controls.addWidget(self.selected_sphere_label)

        repeat_row = QHBoxLayout()
        self.sphere_repeat_count = QSpinBox()
        self.sphere_repeat_count.setRange(1, 1000000)
        self.sphere_repeat_count.setValue(1)
        repeat_row.addWidget(self.sphere_repeat_count, 1)
        repeat_label = QLabel("Количество раз")
        repeat_row.addWidget(repeat_label)
        constructor_controls.addLayout(repeat_row)
        apply_sphere_button = QPushButton("Применить сферу")
        apply_sphere_button.setToolTip(
            "Добавить команду применения выбранной сферы в псевдокод."
        )
        apply_sphere_button.clicked.connect(self._append_sphere_apply_command)
        constructor_controls.addWidget(apply_sphere_button)
        search_sphere_button = QPushButton("Поиск свойства")
        search_sphere_button.setToolTip(
            "Добавить в псевдокод команду поиска условий из верхнего поля «Цель»."
        )
        search_sphere_button.clicked.connect(self._append_sphere_search_command)
        constructor_controls.addWidget(search_sphere_button)
        command_edit_buttons = QHBoxLayout()
        delete_command_button = QPushButton("Удалить строку")
        delete_command_button.clicked.connect(self._delete_constructor_line)
        clear_constructor_button = QPushButton("Очистить всё")
        clear_constructor_button.clicked.connect(self._clear_constructor)
        command_edit_buttons.addWidget(delete_command_button)
        command_edit_buttons.addWidget(clear_constructor_button)
        constructor_controls.addLayout(command_edit_buttons)
        constructor_controls.addStretch(1)

        self.automation_pseudocode = AutomationCodeEditor()
        self.automation_pseudocode.setObjectName("automationPseudocode")
        self.automation_pseudocode.setPlaceholderText(
            "Псевдокод автоматизации появится здесь. "
            "Выберите сферу, затем добавляйте действия кнопками слева."
        )
        self.automation_pseudocode.setToolTip(
            "Нажмите на строку «Поиск свойства», чтобы открыть полный текст условий поиска."
        )
        self.automation_pseudocode.search_command_clicked.connect(
            self._show_search_command_details
        )
        self.automation_pseudocode.setMinimumHeight(220)
        command_preset_row = QHBoxLayout()
        command_presets_button = QPushButton("Пресет конструкторов")
        command_presets_button.clicked.connect(self.show_command_presets)
        command_preset_row.addWidget(command_presets_button)
        save_constructor_button = QPushButton("Сохранить конструктор")
        save_constructor_button.clicked.connect(self.save_constructor_dialog)
        command_preset_row.addWidget(save_constructor_button)
        for button in (command_presets_button, save_constructor_button):
            button.ensurePolished()
            natural_width = (
                button.fontMetrics().horizontalAdvance(button.text()) + 26
            )
            button.setFixedWidth(round(natural_width * 0.75))
        command_editor_layout = QVBoxLayout()
        command_editor_layout.addWidget(self.automation_pseudocode, 1)
        command_editor_layout.addLayout(command_preset_row)
        constructor_content_layout.addLayout(constructor_controls, 1)
        constructor_content_layout.addLayout(command_editor_layout, 3)
        constructor_layout.addWidget(self.constructor_content)
        self.constructor_opacity_effect = QGraphicsOpacityEffect(self.constructor_content)
        self.constructor_content.setGraphicsEffect(self.constructor_opacity_effect)
        self.automation_mode_toggle.toggled.connect(self._update_constructor_mode)
        self._update_constructor_mode(self.automation_mode_toggle.isChecked())
        layout.addWidget(constructor_box)

        footer = QLabel(
            "F4 — запуск/пауза/продолжение. F10 — аварийная остановка без выхода из приложения."
        )
        footer.setObjectName("muted")
        layout.addWidget(footer)

        self.main_scroll = QScrollArea(self)
        self.main_scroll.setWidgetResizable(True)
        self.main_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.main_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.main_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.main_scroll.setWidget(root)
        self.setCentralWidget(self.main_scroll)
        previous_targets_button.ensurePolished()
        function_button_size = previous_targets_button.sizeHint()
        function_button_size.setHeight(function_button_size.height() + 5)
        self.function_input.ensurePolished()
        self.function_input.setMinimumHeight(self.function_input.sizeHint().height() * 2)
        for field in (
            self.interval_start_input,
            self.interval_end_input,
            self.character_range_start_input,
            self.character_range_end_input,
        ):
            field.ensurePolished()
            field.setMinimumHeight(field.sizeHint().height() + 5)
        self.numeric_range_mode_label.ensurePolished()
        self.numeric_range_mode_label.setMinimumHeight(
            self.numeric_range_mode_label.sizeHint().height() + 5
        )
        self.numeric_range_mode_toggle.setMinimumHeight(
            self.numeric_range_mode_toggle.sizeHint().height() + 5
        )
        for button in (
            self.function_done_button,
            no_search_button,
            numeric_range_button,
            character_range_button,
            negation_button,
        ):
            button.setFixedSize(function_button_size)
        margins = functions_layout.contentsMargins()
        functions_box.setMinimumWidth(
            function_button_size.width() * 2
            + self.interval_start_input.minimumWidth()
            + self.interval_end_input.minimumWidth()
            + self.character_range_start_input.minimumWidth()
            + self.character_range_end_input.minimumWidth()
            + character_range_row.spacing() * 3
            + margins.left()
            + margins.right()
        )
        self._reload_target_editor()
        self._update_group_mode_toggle()
        self.refresh_license_status()

        if not AUTOMATION_AVAILABLE:
            self.status.setText("● Горячие клавиши недоступны: проверьте модули автоматизации")

        self.start_requested.connect(self._on_hotkey_start_requested)
        self.sphere_capture_requested.connect(self._begin_sphere_capture)
        self.hotkey_status_changed.connect(self.status.setText)
        self.emergency_stop_requested.connect(self._on_emergency_stop_requested)
        self._hotkey_poller = HotkeyPoller(lambda: self.worker, self)
        self._hotkey_poller.start()

        self._ui_heartbeat_timer = QTimer(self)
        self._ui_heartbeat_timer.setInterval(1000)
        self._ui_heartbeat_timer.timeout.connect(self._check_ui_heartbeat)
        self._ui_heartbeat_timer.start()

    # -------- settings io --------

    def _collect_from_widgets(self):
        for key, (w, kind) in self.widgets.items():
            if kind == "bool":
                self.cfg[key] = bool(w.isChecked())
            elif kind == "float":
                self.cfg[key] = float(w.value())
            else:
                self.cfg[key] = int(w.value())

    def _mark_config_dirty(self, key):
        self._config_dirty_keys.add(key)

    def _on_random_move_toggled(self, checked, mark_dirty=False):
        self.random_move_distance.setEnabled(checked)
        self.random_move_duration.setEnabled(checked)
        self.random_move_state_label.setText("Включено" if checked else "Выключено")
        if mark_dirty:
            self._mark_config_dirty("RANDOM_MOVE")

    def _push_to_widgets(self):
        self._config_dirty_keys.clear()
        for key, (w, kind) in self.widgets.items():
            v = self.cfg.get(key, DEFAULT_CONFIG.get(key))
            w.blockSignals(True)
            try:
                if kind == "bool":
                    w.setChecked(_to_bool(v))
                elif kind == "float":
                    w.setValue(float(v))
                else:
                    w.setValue(int(v))
            finally:
                w.blockSignals(False)
        self._on_random_move_toggled(self.random_move_toggle.isChecked())

    def _on_targets_edited(self):
        self._targets_dirty = True
        self._update_group_mode_toggle()

    def _update_group_mode_toggle(self):
        self.group_mode_toggle.setChecked(
            re.search(r"\n[ \t]*\n", self.target_editor.toPlainText()) is not None
        )

    def insert_forbidden_marker(self):
        cursor = self.target_editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        target_text = self.target_editor.toPlainText()
        if target_text and not target_text.endswith("\n"):
            cursor.insertText("\n")
        cursor.insertText("###\n")
        self.target_editor.setTextCursor(cursor)
        self.target_editor.setFocus()

    def insert_function_text(self):
        text = self.function_input.text()
        if not text:
            self.status.setText("● Введите текст для добавления в цель")
            return

        cursor = self.target_editor.textCursor()
        cursor.insertText(text)
        cursor.movePosition(cursor.MoveOperation.EndOfBlock)
        if cursor.movePosition(cursor.MoveOperation.NextBlock):
            cursor.movePosition(cursor.MoveOperation.StartOfBlock)
        else:
            cursor.insertBlock()
        self.target_editor.setTextCursor(cursor)
        self.target_editor.setFocus()
        self.function_input.clear()

    def insert_interval_mask(self):
        start = self.interval_start_input.text().strip()
        end = self.interval_end_input.text().strip()
        bound_pattern = re.compile(r"([+-]?\d+(?:[.,]\d+)?)")
        start_match = bound_pattern.fullmatch(start)
        end_match = bound_pattern.fullmatch(end)
        if not start_match or not end_match:
            self.status.setText("● Введите нижнюю и верхнюю числовые границы.")
            return

        lower = float(start_match.group(1).replace(",", "."))
        upper = float(end_match.group(1).replace(",", "."))
        inclusive = self.numeric_range_mode_toggle.isChecked()
        lower_operator = ">=" if inclusive else ">"
        upper_operator = "<=" if inclusive else "<"
        if lower > upper or (
            lower == upper and not inclusive
        ):
            self.status.setText("● Нижняя граница должна быть меньше верхней.")
            return

        expression = (
            f"{lower_operator}{start_match.group(1)}"
            f"{upper_operator}{end_match.group(1)}"
        )
        self.function_input.insert(expression)
        self.function_input.setFocus()
        self.interval_start_input.clear()
        self.interval_end_input.clear()

    def insert_character_range(self, negated=False):
        start = self.character_range_start_input.text().strip()
        end = self.character_range_end_input.text().strip()
        if (
            len(start) != 1
            or len(end) != 1
            or not start.isascii()
            or not end.isascii()
            or not start.isdigit()
            or not end.isdigit()
            or start > end
        ):
            self.status.setText("● Укажите цифры от 0 до 9 в возрастающем порядке.")
            return

        prefix = "^" if negated else ""
        self.function_input.insert(f"{prefix}[{start}-{end}]")
        self.function_input.setFocus()
        self.character_range_start_input.clear()
        self.character_range_end_input.clear()

    def _set_target_editor_text(self, text):
        self.target_editor.blockSignals(True)
        self.target_editor.setPlainText(text)
        self.target_editor.blockSignals(False)
        self._targets_dirty = False
        self._update_group_mode_toggle()

    def _load_target_history(self):
        if not TARGET_HISTORY_PATH.exists():
            TARGET_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            TARGET_HISTORY_PATH.write_text("[]\n", encoding="utf-8")
        try:
            history = json.loads(TARGET_HISTORY_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            DIAGNOSTIC_LOGGER.exception("Failed to read target history: %s", TARGET_HISTORY_PATH)
            raise
        if not isinstance(history, list) or not all(isinstance(item, str) for item in history):
            raise ValueError(f"Файл истории целей имеет неверный формат: {TARGET_HISTORY_PATH}")
        return history

    def _record_target_history(self, target_text):
        normalized = target_text.replace("\r\n", "\n").replace("\r", "\n")
        if not normalized.strip():
            return
        history = self._load_target_history()
        if any(item.casefold() == normalized.casefold() for item in history):
            return
        history.append(normalized)
        TARGET_HISTORY_PATH.write_text(
            json.dumps(history, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _reload_target_editor(self):
        target_path = ensure_target_file(self.cfg)
        self._set_target_editor_text(
            target_path.read_text(encoding="utf-8-sig")
        )

    def _save_target_editor(self, target_path):
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_text = self.target_editor.toPlainText()
        target_path.write_text(target_text, encoding="utf-8")
        self._record_target_history(target_text)
        self._targets_dirty = False

    def _load_target_presets(self):
        if not TARGET_PRESETS_PATH.exists():
            return {}
        try:
            presets = json.loads(TARGET_PRESETS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            DIAGNOSTIC_LOGGER.exception("Failed to read target presets")
            raise
        if not isinstance(presets, dict) or not all(
            isinstance(name, str)
            and name.strip()
            and isinstance(target, str)
            for name, target in presets.items()
        ):
            raise ValueError(f"Файл пресетов имеет неверный формат: {TARGET_PRESETS_PATH}")
        return presets

    def _save_target_preset(self, name, target_text):
        name = name.strip()
        if not name:
            raise ValueError("Введите название пресета.")
        if not target_text.strip():
            raise ValueError("Нельзя сохранить пустую цель в пресет.")
        presets = self._load_target_presets()
        if name in presets:
            raise ValueError(f"Пресет «{name}» уже существует.")
        presets[name] = target_text
        TARGET_PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
        TARGET_PRESETS_PATH.write_text(
            json.dumps(presets, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def save_target_preset_dialog(self):
        dialog = StyledDialog(self)
        dialog.setWindowTitle("Сохранить пресет")
        dialog.setModal(True)
        dialog.resize(360, 120)
        layout = QVBoxLayout(dialog)
        name_input = QLineEdit()
        name_input.setPlaceholderText("Название пресета")
        layout.addWidget(name_input)
        save_button = QPushButton("Сохранить")
        layout.addWidget(save_button)

        def save_preset():
            try:
                self._save_target_preset(
                    name_input.text(),
                    self.target_editor.toPlainText(),
                )
            except (OSError, ValueError) as exc:
                self.status.setText(f"● Не удалось сохранить пресет: {exc}")
                return
            self.status.setText(f"● Пресет «{name_input.text().strip()}» сохранён")
            dialog.accept()

        save_button.clicked.connect(save_preset)
        name_input.returnPressed.connect(save_preset)
        dialog.exec()

    def show_target_presets(self):
        try:
            presets = self._load_target_presets()
        except (OSError, ValueError):
            DIAGNOSTIC_LOGGER.exception("Failed to load target presets")
            self.status.setText("● Не удалось прочитать пресеты")
            return

        dialog = StyledDialog(self)
        dialog.setWindowTitle("Найти пресет")
        dialog.resize(740, 420)
        layout = QVBoxLayout(dialog)
        content = QHBoxLayout()
        choices = QListWidget()
        for name, target in reversed(list(presets.items())):
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, target)
            item.setToolTip(target)
            choices.addItem(item)
        choices.setFixedWidth(300)
        content.addWidget(choices)

        preset_details = QTextEdit()
        preset_details.setReadOnly(True)
        preset_details.setPlaceholderText("Выберите пресет, чтобы просмотреть его содержимое.")
        preset_details.setStyleSheet(
            "QTextEdit { background:rgba(255,255,255,225); color:#171717; border:1px solid #999999; }"
        )
        content.addWidget(preset_details, 2)
        layout.addLayout(content, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Close
        )
        apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        apply_button.setText("Выбрать")
        apply_button.setEnabled(False)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        close_button.setText("Закрыть")
        set_dialog_button_widths(apply_button, close_button)

        def update_preset_details(current, _previous):
            if current is None:
                preset_details.clear()
                apply_button.setEnabled(False)
                return
            target = current.data(Qt.ItemDataRole.UserRole)
            preset_details.setPlainText(target)
            apply_button.setEnabled(True)

        def apply_preset():
            item = choices.currentItem()
            if item is None:
                return
            self.target_editor.setPlainText(item.data(Qt.ItemDataRole.UserRole))
            dialog.accept()

        choices.currentItemChanged.connect(update_preset_details)
        choices.itemDoubleClicked.connect(lambda _item: apply_preset())
        apply_button.clicked.connect(apply_preset)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _load_command_presets(self):
        if not COMMAND_PRESETS_PATH.exists():
            return {}
        try:
            presets = json.loads(COMMAND_PRESETS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            DIAGNOSTIC_LOGGER.exception("Failed to read command presets")
            raise
        if not isinstance(presets, dict) or not all(
            isinstance(name, str)
            and name.strip()
            and isinstance(commands, str)
            and commands.strip()
            for name, commands in presets.items()
        ):
            raise ValueError(
                f"Файл пресетов команд имеет неверный формат: {COMMAND_PRESETS_PATH}"
            )
        return presets

    def _save_command_preset(self, name, commands):
        name = name.strip()
        if not name:
            raise ValueError("Введите название пресета команд.")
        if not commands.strip():
            raise ValueError("Нельзя сохранить пустой конструктор.")
        presets = self._load_command_presets()
        if name in presets:
            raise ValueError(f"Пресет команд «{name}» уже существует.")
        presets[name] = commands
        COMMAND_PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
        COMMAND_PRESETS_PATH.write_text(
            json.dumps(presets, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def save_constructor_dialog(self):
        dialog = StyledDialog(self)
        dialog.setWindowTitle("Сохранить конструктор")
        dialog.setModal(True)
        dialog.resize(380, 130)
        layout = QVBoxLayout(dialog)
        name_input = QLineEdit()
        name_input.setPlaceholderText("Название конструктора")
        layout.addWidget(name_input)
        save_button = QPushButton("Сохранить")
        layout.addWidget(save_button)

        def save_commands():
            try:
                self._save_command_preset(
                    name_input.text(),
                    self.automation_pseudocode.toPlainText(),
                )
            except (OSError, ValueError) as exc:
                self.status.setText(f"● Не удалось сохранить конструктор: {exc}")
                return
            self.status.setText(
                f"● Конструктор «{name_input.text().strip()}» сохранён"
            )
            dialog.accept()

        save_button.clicked.connect(save_commands)
        name_input.returnPressed.connect(save_commands)
        dialog.exec()

    def show_command_presets(self):
        try:
            presets = self._load_command_presets()
        except (OSError, ValueError):
            DIAGNOSTIC_LOGGER.exception("Failed to load command presets")
            self.status.setText("● Не удалось прочитать пресеты команд")
            return

        dialog = StyledDialog(self)
        dialog.setWindowTitle("Пресет конструкторов")
        dialog.resize(740, 420)
        layout = QVBoxLayout(dialog)
        content = QHBoxLayout()
        choices = QListWidget()
        for name, commands in reversed(list(presets.items())):
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, commands)
            item.setToolTip(commands)
            choices.addItem(item)
        choices.setFixedWidth(300)
        content.addWidget(choices)

        details = QTextEdit()
        details.setReadOnly(True)
        details.setPlaceholderText(
            "Выберите пресет, чтобы просмотреть команды конструктора."
        )
        content.addWidget(details, 2)
        layout.addLayout(content, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Close
        )
        apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        apply_button.setText("Выбрать")
        apply_button.setEnabled(False)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        close_button.setText("Закрыть")
        set_dialog_button_widths(apply_button, close_button)

        def update_details(current, _previous):
            if current is None:
                details.clear()
                apply_button.setEnabled(False)
                return
            details.setPlainText(current.data(Qt.ItemDataRole.UserRole))
            apply_button.setEnabled(True)

        def apply_preset():
            item = choices.currentItem()
            if item is None:
                return
            self.automation_pseudocode.setPlainText(
                item.data(Qt.ItemDataRole.UserRole)
            )
            dialog.accept()

        choices.currentItemChanged.connect(update_details)
        choices.itemDoubleClicked.connect(lambda _item: apply_preset())
        apply_button.clicked.connect(apply_preset)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def show_target_history(self):
        try:
            history = self._load_target_history()
        except (OSError, ValueError):
            DIAGNOSTIC_LOGGER.exception("Failed to load target history")
            self.status.setText("● Не удалось прочитать историю целей")
            return

        dialog = StyledDialog(self)
        dialog.setWindowTitle("Прошлые цели")
        dialog.resize(660, 400)
        layout = QVBoxLayout(dialog)
        history_content = QHBoxLayout()
        choices = QListWidget()
        for target in reversed(history):
            preview = target.strip().replace("\n", " | ")
            if len(preview) > 110:
                preview = preview[:107] + "..."
            item = QListWidgetItem(preview)
            item.setData(Qt.ItemDataRole.UserRole, target)
            item.setToolTip(target)
            choices.addItem(item)
        choices.setFixedWidth(375)
        history_content.addWidget(choices)

        target_preview = QTextEdit()
        target_preview.setReadOnly(True)
        target_preview.setPlaceholderText("Выберите цель, чтобы просмотреть её полностью.")
        target_preview.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        target_preview.setStyleSheet(
            "QTextEdit { background:rgba(255,255,255,225); color:#171717; border:1px solid #999999; }"
        )
        preview_column = QVBoxLayout()
        preview_column.addWidget(target_preview, 1)
        show_full_target_button = QPushButton("Показать полный текст")
        show_full_target_button.setEnabled(False)
        preview_column.addWidget(show_full_target_button)
        history_content.addLayout(preview_column, 2)
        layout.addLayout(history_content, 1)

        selected_target = {"text": ""}

        def update_target_preview(current, _previous):
            full_text = current.data(Qt.ItemDataRole.UserRole) if current is not None else ""
            selected_target["text"] = full_text
            preview_text = full_text
            level_marker = "Уровень предмета:"
            marker_index = preview_text.casefold().find(level_marker.casefold())
            if marker_index >= 0:
                preview_text = preview_text[marker_index:]
            preview_limit = 1200
            if len(preview_text) > preview_limit:
                preview_text = preview_text[:preview_limit].rstrip() + "\n…"
            target_preview.setPlainText(preview_text)
            show_full_target_button.setEnabled(bool(full_text))

        choices.currentItemChanged.connect(update_target_preview)
        show_full_target_button.clicked.connect(
            lambda: self._show_item_details(
                selected_target["text"], "Полный текст цели"
            )
            if selected_target["text"] else None
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Close
        )
        apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        apply_button.setText("Выбрать")
        apply_button.setEnabled(False)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        close_button.setText("Закрыть")
        set_dialog_button_widths(apply_button, close_button)
        choices.currentItemChanged.connect(
            lambda current, _previous: apply_button.setEnabled(current is not None)
        )

        def apply_choice():
            item = choices.currentItem()
            if item is None:
                return
            self.target_editor.setPlainText(item.data(Qt.ItemDataRole.UserRole))
            dialog.accept()

        apply_button.clicked.connect(apply_choice)
        buttons.rejected.connect(dialog.reject)
        choices.itemDoubleClicked.connect(lambda _item: apply_choice())
        layout.addWidget(buttons)
        dialog.exec()

    def save_targets_from_ui(self):
        try:
            target_path = ensure_target_file(self.cfg)
            self._save_target_editor(target_path)
        except (OSError, TypeError, ValueError) as exc:
            DIAGNOSTIC_LOGGER.exception("Failed to save target file")
            self._append_log(f"Не удалось сохранить target.txt: {exc}")
            self.status.setText("● Ошибка сохранения цели")
            return
        self._append_log(f"Цели сохранены в {target_path}.")
        self.status.setText("● Цели сохранены")

    def refresh_license_status(self):
        if not IS_FROZEN:
            self.license_status.setText("Лицензия не требуется при запуске из Python")
            self.license_status.setStyleSheet("color:#ffffff;font-weight:600;")
            return True

        license_info = get_license_status()
        licensed = bool(license_info.get("licensed"))
        self.license_status.setText(license_info.get("message", "Статус лицензии неизвестен"))
        self.license_status.setStyleSheet(
            "color:#ffffff;font-weight:600;"
        )
        return licensed

    def copy_fingerprint(self):
        QApplication.clipboard().setText(self.fingerprint_input.text())
        self.status.setText("● ID устройства скопирован")

    def activate_license_from_ui(self):
        key = self.license_key_input.text().strip()
        if not key:
            self.license_status.setText("Введите лицензионный ключ.")
            self.license_status.setStyleSheet("color:#ffffff;")
            return

        result = activate_license(key)
        if not result.get("ok"):
            self.license_status.setText(result.get("error", "Активация не удалась."))
            self.license_status.setStyleSheet("color:#ffffff;")
            return

        self.license_key_input.clear()
        self.refresh_license_status()
        self.status.setText("● Лицензия активирована")

    def reset_settings(self):
        self.cfg = DEFAULT_CONFIG.copy()
        self._push_to_widgets()
        save_config(self.cfg)
        self._append_log("Настройки сброшены и сохранены в config.json.")
        self.status.setText("● Настройки по умолчанию восстановлены")

    # -------- hotkey handlers --------

    def _on_hotkey_start_requested(self):
        try:
            if self.grid_detection_button.isChecked():
                self._begin_grid_detection()
            else:
                self.start_automation()
        finally:
            self._hotkey_poller.clear_pending_start()

    def _on_grid_detection_toggled(self, checked):
        if checked:
            self.status.setText("● Определение сетки: выберите Тайник/Инвентарь и нажмите F4")
        else:
            self.status.setText("● Штатный режим готов")

    def _begin_grid_detection(self):
        if self._grid_detection_pending:
            return
        if QApplication.primaryScreen() is None:
            self.status.setText("● Не удалось найти экран для снимка")
            return
        self._grid_detection_pending = True
        self._grid_detection_side = (
            "left" if self.stash_grid_checkbox.isChecked() else "right"
        )
        self.status.setText("● Через мгновение будет сделан снимок экрана…")
        self.hide()
        QTimer.singleShot(350, self._capture_and_detect_grid)

    def _capture_and_detect_grid(self):
        try:
            screen = QApplication.primaryScreen()
            if screen is None:
                raise RuntimeError("Не удалось найти экран для снимка.")
            screenshot = screen.grabWindow(0).toImage()
            if screenshot.isNull():
                raise RuntimeError("Снимок экрана пуст.")
            selector = GridAreaSelector(screenshot, screen.geometry(), self)
            if selector.exec() != QDialog.DialogCode.Accepted:
                self.status.setText("● Определение сетки отменено")
                return
            selected_area = selector.selected_image()
            step_x, step_y = detect_grid_step(
                selected_area, self._grid_detection_side
            )

            self.cfg = load_config()
            self.widgets["MOVE_RIGHT_PIXELS"][0].setValue(step_x)
            self.widgets["MOVE_DOWN_PIXELS"][0].setValue(step_y)
            self._collect_from_widgets()
            save_config(self.cfg)
            self._config_dirty_keys.clear()

            side_label = "Тайник" if self._grid_detection_side == "left" else "Инвентарь"
            result = (
                f"Сетка ({side_label}, выделенная область): шаг вправо {step_x} px, "
                f"шаг вниз {step_y} px. Настройки сохранены."
            )
            DIAGNOSTIC_LOGGER.info(result)
            self._append_log(result)
            self.status.setText("● Шаг сетки определён; нажмите F4 для повторного снимка")
        except Exception as exc:
            DIAGNOSTIC_LOGGER.exception("Failed to capture or detect the item grid")
            self.status.setText(f"● Не удалось определить сетку: {exc}")
            self._append_log(f"Не удалось определить сетку: {exc}")
        finally:
            self._grid_detection_pending = False
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _on_emergency_stop_requested(self):
        self.status.setText("● Аварийная остановка")

    def _load_sphere_glossary(self):
        if not SPHERE_GLOSSARY_PATH.exists():
            return {}
        try:
            glossary = json.loads(SPHERE_GLOSSARY_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            DIAGNOSTIC_LOGGER.exception("Failed to read sphere glossary")
            raise
        if not isinstance(glossary, dict):
            raise ValueError(f"Файл глоссария имеет неверный формат: {SPHERE_GLOSSARY_PATH}")
        for name, coordinates in glossary.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(coordinates, dict)
                or not all(
                    isinstance(coordinates.get(key), int)
                    for key in ("x", "y", "width", "height")
                )
                or coordinates["width"] < 1
                or coordinates["height"] < 1
            ):
                raise ValueError(
                    f"Некорректная запись сферы «{name}» в {SPHERE_GLOSSARY_PATH}"
                )
        return glossary

    def _begin_sphere_capture(self):
        if self._sphere_capture_pending or self._grid_detection_pending:
            self._hotkey_poller.clear_pending_sphere_capture()
            return
        name = self.sphere_name_input.text().strip()
        if not name:
            self.status.setText("● Введите название сферы перед нажатием F3")
            self.sphere_name_input.setFocus()
            self._hotkey_poller.clear_pending_sphere_capture()
            return
        if QApplication.primaryScreen() is None:
            self.status.setText("● Не удалось найти экран для снимка")
            self._hotkey_poller.clear_pending_sphere_capture()
            return
        self._sphere_capture_pending = True
        self._sphere_capture_name = name
        self.status.setText("● Выберите прямоугольную область сферы на экране")
        self.hide()
        QTimer.singleShot(350, self._capture_and_save_sphere)

    def _capture_and_save_sphere(self):
        try:
            screen = QApplication.primaryScreen()
            if screen is None:
                raise RuntimeError("Не удалось найти экран для снимка.")
            screenshot = screen.grabWindow(0).toImage()
            if screenshot.isNull():
                raise RuntimeError("Снимок экрана пуст.")
            selector = GridAreaSelector(screenshot, screen.geometry(), self)
            if selector.exec() != QDialog.DialogCode.Accepted:
                self.status.setText("● Выбор сферы отменён")
                return

            selected = selector.selected_screen_rect()
            name = self._sphere_capture_name
            self._save_sphere_coordinates(name, selected, screen.name())
            self.status.setText(f"● Сфера «{name}» сохранена в глоссарий")
            self._append_log(
                f"Сфера «{name}»: x={selected.x()}, y={selected.y()}, "
                f"ширина={selected.width()}, высота={selected.height()}."
            )
            self.sphere_name_input.clear()
        except (OSError, ValueError, RuntimeError) as exc:
            DIAGNOSTIC_LOGGER.exception("Failed to capture or save sphere coordinates")
            self.status.setText(f"● Не удалось сохранить сферу: {exc}")
        finally:
            self._sphere_capture_pending = False
            self._hotkey_poller.clear_pending_sphere_capture()
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _save_sphere_coordinates(self, name, selected, screen_name):
        glossary = self._load_sphere_glossary()
        if name in glossary:
            raise ValueError(f"Сфера «{name}» уже сохранена.")
        glossary[name] = {
            "x": selected.x(),
            "y": selected.y(),
            "width": selected.width(),
            "height": selected.height(),
            "screen": screen_name,
        }
        SPHERE_GLOSSARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        SPHERE_GLOSSARY_PATH.write_text(
            json.dumps(glossary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def show_sphere_glossary(self):
        try:
            glossary = self._load_sphere_glossary()
        except (OSError, ValueError):
            DIAGNOSTIC_LOGGER.exception("Failed to load sphere glossary")
            self.status.setText("● Не удалось прочитать глоссарий сфер")
            return

        dialog = StyledDialog(self)
        dialog.setWindowTitle("Выбрать сферу")
        dialog.resize(700, 380)
        layout = QVBoxLayout(dialog)
        content = QHBoxLayout()
        choices = QListWidget()
        for name in glossary:
            choices.addItem(name)
        choices.setFixedWidth(280)
        content.addWidget(choices)

        details = QTextEdit()
        details.setReadOnly(True)
        details.setPlaceholderText("Выберите сферу, чтобы увидеть её координаты.")
        details.setStyleSheet(
            "QTextEdit { background:rgba(255,255,255,225); color:#171717; border:1px solid #999999; }"
        )
        content.addWidget(details, 2)
        layout.addLayout(content, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        choose_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        choose_button.setText("Выбрать")
        choose_button.setEnabled(False)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        close_button.setText("Закрыть")
        set_dialog_button_widths(choose_button, close_button)

        def update_details(current, _previous):
            if current is None:
                details.clear()
                choose_button.setEnabled(False)
                return
            data = glossary[current.text()]
            details.setPlainText(
                f"Название: {current.text()}\n"
                f"Экран: {data.get('screen', 'не указан')}\n"
                f"X: {data['x']}\nY: {data['y']}\n"
                f"Ширина: {data['width']}\nВысота: {data['height']}"
            )
            choose_button.setEnabled(True)

        def apply_choice():
            item = choices.currentItem()
            if item is None:
                return
            self._selected_sphere = {
                "name": item.text(),
                **glossary[item.text()],
            }
            self.selected_sphere_label.setText(
                f"Выбрана сфера: {item.text()} "
                f"({self._selected_sphere['width']}×{self._selected_sphere['height']})"
            )
            self._append_sphere_pseudocode(
                f"сфера({json.dumps(item.text(), ensure_ascii=False)})"
            )
            dialog.accept()

        choices.currentItemChanged.connect(update_details)
        choices.itemDoubleClicked.connect(lambda _item: apply_choice())
        choose_button.clicked.connect(apply_choice)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _append_sphere_pseudocode(self, line):
        cursor = self.automation_pseudocode.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        if self.automation_pseudocode.toPlainText() and not self.automation_pseudocode.toPlainText().endswith("\n"):
            cursor.insertBlock()
        cursor.insertText(line)
        self.automation_pseudocode.setTextCursor(cursor)
        self.automation_pseudocode.setFocus()

    def _show_constructor_notice(self, message, source_widget=None):
        popup = getattr(self, "_constructor_notice_popup", None)
        if popup is not None:
            popup.close()
        popup = QLabel(
            message,
            self,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        popup.setAlignment(Qt.AlignmentFlag.AlignCenter)
        popup.setStyleSheet(
            "QLabel { color:#ffffff; background:rgba(35,42,50,235); "
            "border:1px solid #d4af62; border-radius:8px; padding:12px 20px; "
            "font-weight:600; }"
        )
        popup.adjustSize()
        if source_widget is None:
            source_widget = self.sender()
        if isinstance(source_widget, QWidget):
            point = source_widget.mapToGlobal(
                QPoint(source_widget.width() + 8, 0)
            )
            point.setY(point.y() + (source_widget.height() - popup.height()) // 2)
        else:
            point = self.mapToGlobal(QPoint(16, 16))
        popup.move(point)
        self._constructor_notice_popup = popup
        popup.show()
        QTimer.singleShot(500, popup.close)

    def _delete_constructor_line(self):
        lines = self.automation_pseudocode.toPlainText().splitlines()
        if not lines:
            return
        line_index = self.automation_pseudocode.textCursor().blockNumber()
        line_index = min(line_index, len(lines) - 1)
        del lines[line_index]
        self.automation_pseudocode.setPlainText("\n".join(lines))
        cursor = self.automation_pseudocode.textCursor()
        cursor.movePosition(cursor.MoveOperation.Start)
        for _ in range(
            min(line_index, self.automation_pseudocode.document().blockCount() - 1)
        ):
            cursor.movePosition(cursor.MoveOperation.NextBlock)
        self.automation_pseudocode.setTextCursor(cursor)

    def _clear_constructor(self):
        self.automation_pseudocode.clear()

    def _append_sphere_apply_command(self):
        if self._sphere_before_last_action() is None:
            self._show_constructor_notice(
                "Для команды сначала выберите сферу.", self.sender()
            )
            return
        self._append_sphere_pseudocode(
            f"Применить сферу({self.sphere_repeat_count.value()})"
        )
        self.status.setText("● Команда применения добавлена в конструктор")

    def _parse_sphere_program(self):
        sphere_name = None
        actions = []
        glossary = self._load_sphere_glossary()
        for line in self.automation_pseudocode.toPlainText().splitlines():
            value = line.strip()
            sphere_match = re.fullmatch(r"сфера\((.+)\)", value, re.IGNORECASE)
            apply_match = re.fullmatch(
                r"Применить сферу\(\s*(\d+)\s*\)", value, re.IGNORECASE
            )
            search_match = re.fullmatch(
                r"Поиск свойства\(\s*(\d+)(?:\s*,\s*(.+?))?\s*\)",
                value,
                re.IGNORECASE,
            )
            if sphere_match:
                try:
                    sphere_name = json.loads(sphere_match.group(1))
                except json.JSONDecodeError as exc:
                    raise ValueError("Некорректное название сферы в псевдокоде.") from exc
                if not isinstance(sphere_name, str) or not sphere_name.strip():
                    raise ValueError("В псевдокоде указано пустое название сферы.")
                if sphere_name not in glossary:
                    raise ValueError(f"Сфера «{sphere_name}» отсутствует в глоссарии.")
            elif apply_match or search_match:
                command_match = apply_match or search_match
                if sphere_name is None:
                    command_name = (
                        "Применить сферу" if apply_match else "Поиск свойства"
                    )
                    raise ValueError(
                        f"Перед командой «{command_name}» укажите сферу."
                    )
                count = int(command_match.group(1))
                if count < 1:
                    raise ValueError("Количество применений должно быть больше нуля.")
                if search_match and search_match.group(2) is not None:
                    try:
                        preview = json.loads(search_match.group(2))
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            "Некорректный фрагмент условий в команде поиска."
                        ) from exc
                    if not isinstance(preview, str):
                        raise ValueError(
                            "Фрагмент условий в команде поиска должен быть текстом."
                        )
                actions.append({
                    "sphere": {"name": sphere_name, **glossary[sphere_name]},
                    "count": count,
                    "search": bool(search_match),
                })
                sphere_name = None
            elif value.casefold().startswith(("сфера(", "применить сферу(", "поиск свойства(")):
                raise ValueError(f"Некорректная команда конструктора: {value}")

        if not actions:
            raise ValueError(
                "Добавьте сферу и хотя бы одну команду кнопками конструктора."
            )
        return actions

    def _sphere_before_last_action(self):
        lines = [
            line.strip()
            for line in self.automation_pseudocode.toPlainText().splitlines()
            if line.strip()
        ]
        if not lines:
            self.status.setText("● Перед командой добавьте сферу в псевдокод")
            return None
        match = re.fullmatch(r"сфера\((.+)\)", lines[-1], re.IGNORECASE)
        if match is None:
            self.status.setText("● После каждой команды выберите сферу заново")
            return None
        try:
            sphere_name = json.loads(match.group(1))
        except json.JSONDecodeError:
            self.status.setText("● Некорректное название сферы в псевдокоде")
            return None
        if not isinstance(sphere_name, str) or not sphere_name.strip():
            self.status.setText("● Перед командой добавьте сферу в псевдокод")
            return None
        try:
            glossary = self._load_sphere_glossary()
        except (OSError, ValueError):
            DIAGNOSTIC_LOGGER.exception("Failed to load sphere glossary for command")
            self.status.setText("● Не удалось прочитать глоссарий сфер")
            return None
        if sphere_name not in glossary:
            self.status.setText(f"● Сфера «{sphere_name}» отсутствует в глоссарии")
            return None
        return sphere_name

    def _append_sphere_search_command(self):
        if self._sphere_before_last_action() is None:
            self._show_constructor_notice(
                "Для команды сначала выберите сферу.", self.sender()
            )
            return
        search_text = (
            self.target_editor.toPlainText()
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )
        preview = search_text.replace("\n", " ")[:20]
        self._append_sphere_pseudocode(
            f"Поиск свойства({self.sphere_repeat_count.value()}, "
            f"{json.dumps(preview, ensure_ascii=False)})"
        )
        self.status.setText("● Команда поиска добавлена в конструктор")

    def _show_search_command_details(self):
        search_text = self.target_editor.toPlainText()
        if search_text.strip():
            self._show_item_details(search_text, "Полные условия поиска")

    def _start_sphere_program(self):
        if not AUTOMATION_AVAILABLE:
            self.status.setText(
                f"● Модули автоматизации недоступны: {_AUTOMATION_IMPORT_ERROR}"
            )
            return
        if not self.refresh_license_status():
            self.status.setText("● Для запуска требуется активировать лицензию")
            return
        if self.worker and self.worker.is_busy():
            self.status.setText("● Дождитесь завершения текущей автоматизации")
            return
        try:
            actions = self._parse_sphere_program()
            searching = any(action["search"] for action in actions)
            targets = parse_targets(self.target_editor.toPlainText()) if searching else None
            if searching and not targets:
                raise ValueError("В верхнем поле «Цель» не заданы условия поиска.")
            dirty_values = {}
            if self._config_dirty_keys:
                self._collect_from_widgets()
                dirty_values = {
                    key: self.cfg[key] for key in self._config_dirty_keys
                }
            self.cfg = load_config()
            self.cfg.update(dirty_values)
            save_config(self.cfg)
            self._push_to_widgets()
            self._collect_from_widgets()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.status.setText(f"● Не удалось запустить конструктор: {exc}")
            if "Перед командой" in str(exc):
                self._show_constructor_notice(
                    "Для команды сначала выберите сферу."
                )
            return

        self.worker = AutomationWorker(
            self.cfg,
            targets,
            sphere_action=actions,
        )
        self.worker.log_line.connect(self._append_log)
        self.worker.finished_ok.connect(self._on_finished_ok)
        self.worker.finished_error.connect(self._on_finished_error)
        self.worker.finished_signal.connect(self._on_finished_signal)
        self.status.setText("● Выполняется конструктор автоматизации")
        self._append_log(f"Запуск конструктора: {len(actions)} команд.")
        self.worker.start()

    def _update_constructor_mode(self, constructor_selected):
        self.constructor_content.setEnabled(constructor_selected)
        self.constructor_opacity_effect.setOpacity(
            1.0 if constructor_selected else 0.42
        )

    def _check_ui_heartbeat(self):
        now = time.monotonic()
        stalled_for = now - self._last_ui_heartbeat
        self._last_ui_heartbeat = now
        if stalled_for >= 2.5:
            DIAGNOSTIC_LOGGER.error(
                "GUI event loop stalled for %.2f seconds; capturing thread stacks.",
                stalled_for,
            )
            _log_thread_stacks()

    # -------- automation --------

    def toggle_automation(self):
        if self.worker and self.worker.is_busy():
            if self.worker.is_paused():
                self.worker.resume()
                self.status.setText("● Выполняется")
            elif self.worker.pause():
                self.status.setText("● Пауза")
        else:
            self.start_automation()

    def start_automation(self):
        start_requested_at = time.monotonic()
        DIAGNOSTIC_LOGGER.info("Automation start requested from GUI thread")
        if not AUTOMATION_AVAILABLE:
            self.status.setText(f"● Модули автоматизации недоступны: {_AUTOMATION_IMPORT_ERROR}")
            return
        if self.worker and self.worker.is_busy():
            return
        if not self.refresh_license_status():
            self.status.setText("● Для запуска требуется активировать лицензию")
            return
        if self.automation_mode_toggle.isChecked():
            self._start_sphere_program()
            return

        try:
            dirty_values = {}
            if self._config_dirty_keys:
                self._collect_from_widgets()
                dirty_values = {
                    key: self.cfg[key] for key in self._config_dirty_keys
                }
            self.cfg = load_config()
            self.cfg.update(dirty_values)
            save_config(self.cfg)
            self._push_to_widgets()
            target_path = ensure_target_file(self.cfg)
            if self._targets_dirty:
                self._save_target_editor(target_path)
                target_text = self.target_editor.toPlainText()
            else:
                target_text = target_path.read_text(encoding="utf-8-sig")
                self._set_target_editor_text(target_text)
            targets = parse_targets(target_text)
            if not targets:
                raise ValueError("Файл target.txt пуст — добавьте целевые строки.")
            if _to_bool(self.cfg.get("PIN_MOUSE")) and (
                int(self.cfg["COLUMNS"]) > 1 or int(self.cfg["ROWS"]) > 1
            ):
                raise ValueError(
                    "При закреплённой мыши сетка должна быть 1 x 1; "
                    "иначе курсор не сможет перейти к следующим ячейкам."
                )
            if not is_grouped_targets(targets):
                required = int(self.cfg["TARGET_REQUIRED"])
                if required < 1:
                    raise ValueError("TARGET_REQUIRED должен быть не меньше 1.")
                if required > len(targets):
                    raise ValueError(
                        f"TARGET_REQUIRED ({required}) больше числа целей "
                        f"в target.txt ({len(targets)})."
                    )
            self._record_target_history(target_text)
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            DIAGNOSTIC_LOGGER.exception("Failed to load configuration or targets before F4 run")
            self._append_log(f"Не удалось перечитать config.json/target.txt: {exc}")
            self.status.setText("● Ошибка настроек или файла цели")
            return

        self.worker = AutomationWorker(self.cfg, targets)
        self.worker.clipboard_preview.connect(self._update_attempts)
        self.worker.finished_ok.connect(self._on_finished_ok)
        self.worker.finished_error.connect(self._on_finished_error)
        self.worker.finished_signal.connect(self._on_finished_signal)

        self.log_view.clear()
        self._append_log(
            f"При запуске применены настройки: столбцов={self.cfg['COLUMNS']}, "
            f"строк={self.cfg['ROWS']}, совпадений={self.cfg['TARGET_REQUIRED']}, "
            f"строгое количество={self.cfg['TARGET_EXACT']}."
        )
        self._append_log("F4 — пауза/продолжение, F10 — аварийная остановка.")
        self.status.setText("● Выполняется")
        self.worker.start()
        DIAGNOSTIC_LOGGER.info(
            "Automation worker started; preflight took %.3fs",
            time.monotonic() - start_requested_at,
        )

    def _on_finished_ok(self, msg):
        self.status.setText("● Завершено")

    def _on_finished_error(self, msg):
        self.status.setText(f"● Ошибка: {msg}")

    def _on_finished_signal(self):
        if not (self.worker and self.worker.is_busy()):
            if self.status.text() in ("● Останавливаюсь…", "● Аварийная остановка"):
                self.status.setText("● Остановлено")

    def _append_log(self, line):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.append(f"[{stamp}] {line}")

    def _update_attempts(self, timestamp, text, column, row):
        full_description = text.strip()
        if not full_description:
            return
        self._clipboard_history.append((timestamp, full_description, column, row))
        if len(self._clipboard_history) > 3000:
            del self._clipboard_history[:-3000]
        self._attempts_render_timer.start()

    def _render_attempts(self):
        query = self.attempts_search.text().strip().casefold()
        matches = []
        for attempt_number, (timestamp, text, column, row) in enumerate(
            self._clipboard_history, start=1
        ):
            folded = text.casefold()
            if query and query not in folded:
                continue

            short_description = "\n".join(
                line.strip() for line in text.splitlines() if line.strip()
            )
            if query:
                match_at = folded.find(query)
                start = max(0, match_at - 70)
                end = min(len(text), match_at + len(query) + 110)
                snippet = text[start:end].replace("\n", " ")
                if start:
                    snippet = "…" + snippet
                if end < len(text):
                    snippet += "…"
            else:
                snippet = short_description[:180]
            if not query and len(short_description) > 180:
                snippet += "…"
            matches.append((attempt_number, timestamp, column, row, snippet, text))

        while self.attempts_cards_layout.count():
            item = self.attempts_cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for attempt_number, timestamp, column, row, snippet, full_description in matches[-100:]:
            card = QFrame()
            card.setObjectName("attemptCard")
            card.setStyleSheet(
                "QFrame#attemptCard { color:#ffffff; background:rgba(11,15,20,180); border:1px solid #808080; "
                "border-radius:8px; }"
            )
            card_layout = QHBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)

            attempt_label = QLabel(
                f"Попытка: {attempt_number}\nЭлемент: {column}x{row}\n{timestamp}"
            )
            attempt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            attempt_label.setMinimumWidth(120)
            card_layout.addWidget(attempt_label)

            text_label = QPushButton(snippet or "(пустое описание)")
            text_label.setFlat(True)
            text_label.setToolTip("Нажмите, чтобы открыть полное описание предмета.")
            text_label.setStyleSheet(
                "QPushButton { color:#ffffff; border:none; text-align:left; "
                "padding:4px; background:transparent; }"
                "QPushButton:hover { text-decoration:underline; }"
            )
            text_label.clicked.connect(
                lambda checked=False, description=full_description: self._show_item_details(description)
            )
            card_layout.addWidget(text_label, 1)
            self.attempts_cards_layout.addWidget(card)

        self.attempts_cards_layout.addStretch(1)

    def _show_item_details(self, full_description, title="Полное описание предмета"):
        dialog = StyledDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(520, 420)
        layout = QVBoxLayout(dialog)
        details = QTextEdit()
        details.setReadOnly(True)
        details.setPlainText(full_description)
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Закрыть")
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def closeEvent(self, event):
        DIAGNOSTIC_LOGGER.info("Main window is closing")
        self._hotkey_poller.stop()
        self._hotkey_poller.join(0.25)
        self._ui_heartbeat_timer.stop()
        if self.worker:
            self.worker.stop()
        try:
            release_cursor_clip()
        except Exception:
            DIAGNOSTIC_LOGGER.exception("Failed to release cursor clip while closing")
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())