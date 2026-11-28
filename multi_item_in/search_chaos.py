"""
Панель автоматизации PoE 2 — поиск хаоса (F6/F10)

Схема горячих клавиш и ввода — как в рабочем multi_item_in.py:
  - F6 и F10 опрашиваются через Windows API из Qt-таймера;
  - клики и движение мышью — pyautogui (как в рабочем скрипте);
  - Shift — pyautogui.keyDown("shiftleft");
  - вся автоматизация в отдельном threading.Thread.

GUI редактирует config.json, общий с multi_item_in.py.
Кнопок Start/Stop нет — только F6 / F10.

Запуск: python search_chaos.py
Зависимости: PySide6, pyautogui, pydirectinput, pyperclip, cryptography.
ВАЖНО: PyCharm и игру запускать от имени администратора.
"""

import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QTextEdit, QSpinBox, QDoubleSpinBox, QCheckBox,
    QGroupBox, QLineEdit, QFrame, QScrollArea,
)

try:
    import pyautogui
    import pydirectinput
    import pyperclip
    AUTOMATION_AVAILABLE = True
    _AUTOMATION_IMPORT_ERROR = None
except Exception as _exc:  # pragma: no cover
    AUTOMATION_AVAILABLE = False
    _AUTOMATION_IMPORT_ERROR = _exc
    pyautogui = None
    pydirectinput = None
    pyperclip = None


ROOT = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
CONFIG_PATH = APP_DIR / "config.json"
LOG_SEPARATOR = "------------------------------------------------------------"
LICENSE_PUBLIC_KEY_B64 = "gHKdQTMHcgClkUEvczJ8yhHg2aknbAhg-IZqWmbVF90"
LICENSE_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "PoeHelperSearchChaos"
LICENSE_PATH = LICENSE_DIR / "license.json"

DEFAULT_CONFIG = {
    "TARGET_FILE": "target.txt",
    "COLUMNS": 1,
    "ROWS": 1,
    "MOVE_RIGHT_PIXELS": 65,
    "MOVE_DOWN_PIXELS": 65,
    "MOVE_DURATION": 0.20,
    "TARGET_REQUIRED": 2,
    "TARGET_EXACT": False,
    "MAX_ATTEMPTS": 1000,
    "CLICK_DELAY": 0.10,
    "COPY_DELAY": 0.20,
    "LOG_DIR": "Log" if getattr(sys, "frozen", False) else "logs",
    "TARGET_LOG_FILE": "target_values.txt",
    "CLIPBOARD_LOG_FILE": "clipboard_text.txt",
}

EDITABLE_FIELDS = [
    ("COLUMNS", "Столбцы", "int"),
    ("ROWS", "Строки", "int"),
    ("TARGET_REQUIRED", "Нужных совпадений", "int"),
    ("TARGET_EXACT", "Ровно N совпадений", "bool"),
    ("MAX_ATTEMPTS", "Попыток на предмет", "int"),
    ("MOVE_RIGHT_PIXELS", "Шаг вправо (пикс.)", "int"),
    ("MOVE_DOWN_PIXELS", "Шаг вниз (пикс.)", "int"),
    ("CLICK_DELAY", "Задержка клика (с)", "float"),
    ("COPY_DELAY", "Ожидание буфера (с)", "float"),
    ("MOVE_DURATION", "Длительность перемещения (с)", "float"),
]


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
    for char in mask:
        if char in (".", "*"):
            parts.append(".")
        elif char == "?":
            parts.append(".*")
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def target_match_count(text: str, target: str) -> int:
    comparisons = list(re.finditer(r"([<>])\s*([+-]?\d+(?:[.,]\d+)?)", target))
    if not comparisons:
        if any(char in target for char in (".", "*", "?")):
            return sum(1 for _ in re.finditer(mask_to_regex(target), text))
        return text.count(target)

    pattern_parts = []
    thresholds = []
    cursor = 0
    number_pattern = r"(?:[<>]\s*)?([+-]?\d+(?:[.,]\d+)?)(?![\d.,])"
    for comparison in comparisons:
        pattern_parts.append(mask_to_regex(target[cursor:comparison.start()]))
        pattern_parts.append(number_pattern)
        thresholds.append((comparison.group(1), float(comparison.group(2).replace(",", "."))))
        cursor = comparison.end()
    pattern_parts.append(mask_to_regex(target[cursor:]))

    match_count = 0
    for match in re.finditer("".join(pattern_parts), text):
        values = [float(value.replace(",", ".")) for value in match.groups()]
        if all(
            value > threshold if operator == ">" else value < threshold
            for value, (operator, threshold) in zip(values, thresholds)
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
    clipboard_preview = Signal(str, str)
    finished_ok = Signal(str)
    finished_error = Signal(str)
    finished_signal = Signal()

    def __init__(self, cfg: dict, targets=None):
        super().__init__()
        self.cfg = dict(cfg)
        self.targets = targets
        self.running = False
        self.busy = False
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._pause_lock = threading.Lock()
        self._clipboard_queue = Queue()
        self._clipboard_thread = None
        self._clipboard_started = False
        self._thread = None

    def is_busy(self):
        return self.busy

    def start(self):
        if self.busy:
            self.log_line.emit("Автоматизация уже выполняется. Нажмите F6 для паузы или продолжения.")
            return
        self.busy = True
        self._resume_event.set()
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
            # Как в рабочем скрипте: pyautogui.click()
            pyautogui.click()
            attempts += 1
            time.sleep(click_delay)

            if not self._wait_until_resumed():
                break
            text = self._read_item_text()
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

    def _run(self):
        try:
            if not AUTOMATION_AVAILABLE:
                self.finished_error.emit(f"Модули автоматизации не установлены: {_AUTOMATION_IMPORT_ERROR}")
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

            self.running = True
            self._resume_event.set()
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
            self.finished_error.emit("Сработала защита PyAutoGUI.")
        except Exception as exc:
            self.finished_error.emit(f"Остановка из-за ошибки: {exc}")
        finally:
            try:
                pyautogui.keyUp("shiftleft")
            except Exception:
                pass
            self.running = False
            self.busy = False
            self.finished_signal.emit()


# -------------------------------- GUI --------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.worker = None
        self._f6_was_down = False
        self._f10_was_down = False
        self._clipboard_history = []
        self._targets_dirty = False
        self._config_dirty_keys = set()

        self.setWindowTitle("Панель автоматизации PoE 2")
        self.setStyleSheet("""
            QWidget { background:transparent; color:#ffffff; font-family:Segoe UI; font-size:10pt; }
            QGroupBox { background:rgba(15,22,31,98); border:1px solid rgba(204,218,233,55); border-radius:10px; margin-top:10px; padding:7px; font-weight:600; }
            QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 4px; color:#ffffff; }
            QPushButton { color:#ffffff; background:rgba(45,57,70,255); border:1px solid #364a63; border-radius:8px; padding:6px 12px; }
            QPushButton:hover { background:rgba(92,71,47,255); }
            QPushButton:disabled { background:rgba(26,34,46,216); color:#ffffff; }
            QPushButton#primaryButton { color:#ffffff; background:rgba(155,113,62,255); border-color:#d7a45d; font-weight:600; }
            QTextEdit { color:#ffffff; background:rgba(34,45,58,178); border:1px solid #273241; border-radius:8px; padding:5px; }
            QLineEdit, QSpinBox, QDoubleSpinBox { color:#ffffff; background:rgba(34,45,58,178); border:1px solid #273241; border-radius:8px; padding:1px 8px; }
            QScrollArea { background:transparent; border:none; }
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
            "border:1px solid rgba(204,218,233,55); border-radius:10px; }"
        )
        header = QHBoxLayout(header_panel)
        titlecol = QVBoxLayout()
        title = QLabel("АВТОМАТИЗАЦИЯ POE 2")
        title.setStyleSheet("color:#d4af62;font-size:16pt;font-weight:700;letter-spacing:1px;")
        subtitle = QLabel("F6 — запуск/пауза/продолжение • F10 — аварийная остановка")
        subtitle.setObjectName("muted")
        titlecol.addWidget(title)
        titlecol.addWidget(subtitle)
        header.addLayout(titlecol)
        header.addStretch()
        self.status = QLabel("● Интерфейс готов")
        self.status.setStyleSheet("color:#ffffff;font-weight:600;")
        header.addWidget(self.status)
        layout.addWidget(header_panel)

        license_box = QGroupBox("Лицензия")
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
        license_field_width = int(window_width) if screen is not None else 1200
        self.fingerprint_input.setMaximumWidth(license_field_width)
        copy_fingerprint_button = QPushButton("Копировать ID")
        copy_fingerprint_button.clicked.connect(self.copy_fingerprint)
        license_layout.addWidget(fingerprint_label, 1, 0)
        license_layout.addWidget(
            self.fingerprint_input, 1, 1,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        license_layout.addWidget(copy_fingerprint_button, 1, 2)

        key_label = QLabel("Лицензионный ключ")
        self.license_key_input = QLineEdit()
        self.license_key_input.setPlaceholderText("Вставьте ключ лицензии")
        self.license_key_input.setClearButtonEnabled(True)
        self.license_key_input.setMaximumWidth(license_field_width)
        activate_button = QPushButton("Активировать")
        activate_button.setObjectName("primaryButton")
        activate_button.clicked.connect(self.activate_license_from_ui)
        license_layout.addWidget(key_label, 2, 0)
        license_layout.addWidget(
            self.license_key_input, 2, 1,
            alignment=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        license_layout.addWidget(activate_button, 2, 2)
        license_layout.setColumnStretch(1, 1)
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

        savebtn = QPushButton("Сохранить")
        savebtn.clicked.connect(self.save_settings)
        resetbtn = QPushButton("Сбросить")
        resetbtn.clicked.connect(self.reset_settings)
        sg.addWidget(savebtn, row, 0)
        sg.addWidget(resetbtn, row, 1)
        body.addWidget(settings, 0, 0, 2, 1)

        run_box = QGroupBox("Журнал автоматизации")
        rb = QVBoxLayout(run_box)
        self.run_hint = QLabel(
            "Цели задаются в блоке «Цель» ниже.\n"
            "Управление: F6 — запуск/пауза/продолжение, F10 — аварийная остановка."
        )
        self.run_hint.setObjectName("muted")
        self.run_hint.setWordWrap(True)
        rb.addWidget(self.run_hint)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Здесь появятся сообщения автоматизации…")
        rb.addWidget(self.log_view)

        run_column = QWidget()
        run_column_layout = QVBoxLayout(run_column)
        run_column_layout.setContentsMargins(0, 0, 0, 0)
        run_column_layout.setSpacing(8)
        run_column_layout.addWidget(run_box, 3)

        targets_box = QGroupBox("Цель")
        targets_layout = QVBoxLayout(targets_box)
        self.target_editor = QTextEdit()
        self.target_editor.setPlaceholderText(
            "Введите целевые строки — формат такой же, как в target.txt."
        )
        self.target_editor.textChanged.connect(self._on_targets_edited)
        targets_layout.addWidget(self.target_editor, 1)
        target_actions = QHBoxLayout()
        self.target_file_label = QLabel()
        self.target_file_label.setObjectName("muted")
        target_actions.addWidget(self.target_file_label, 1)
        save_targets_button = QPushButton("Сохранить цель")
        save_targets_button.clicked.connect(self.save_targets_from_ui)
        target_actions.addWidget(save_targets_button)
        targets_layout.addLayout(target_actions)
        run_column_layout.addWidget(targets_box, 2)
        body.addWidget(run_column, 0, 1, 2, 1)

        attempts_box = QGroupBox("Попытки")
        attempts_box.setObjectName("attemptsBox")
        attempts_layout = QVBoxLayout(attempts_box)
        self.attempts_search = QLineEdit()
        self.attempts_search.setPlaceholderText("Поиск по записям…")
        self.attempts_search.textChanged.connect(self._render_attempts)
        attempts_layout.addWidget(self.attempts_search)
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
        no_search_button = QPushButton("Не искать")
        no_search_button.setObjectName("insertForbiddenMarker")
        no_search_button.setToolTip("Вставить маркер ### для свойств, которые не должны встречаться.")
        no_search_button.clicked.connect(self.insert_forbidden_marker)
        functions_layout.addWidget(no_search_button)
        functions_layout.addStretch(1)

        side_column = QWidget()
        side_column_layout = QVBoxLayout(side_column)
        side_column_layout.setContentsMargins(0, 0, 0, 0)
        side_column_layout.setSpacing(8)
        side_column_layout.addWidget(attempts_box, 2)
        side_column_layout.addWidget(functions_box, 1)
        body.addWidget(side_column, 0, 2, 2, 1)

        body.setColumnStretch(0, 12)
        body.setColumnStretch(1, 25)
        body.setColumnStretch(2, 63)
        body.setRowStretch(0, 1)
        body.setRowStretch(1, 1)
        layout.addLayout(body)

        footer = QLabel(
            "F6 — запуск/пауза/продолжение. F10 — аварийная остановка без выхода из приложения."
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
        self._reload_target_editor()
        self.refresh_license_status()

        if not AUTOMATION_AVAILABLE:
            self.status.setText("● Горячие клавиши недоступны: проверьте модули автоматизации")

        # Poll global keys from the responsive Qt thread, independently of automation.
        self._f10_timer = QTimer(self)
        self._f10_timer.setInterval(20)
        self._f10_timer.timeout.connect(self._poll_hotkeys)
        self._f10_timer.start()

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

    def save_settings(self):
        self._collect_from_widgets()
        save_config(self.cfg)
        self._config_dirty_keys.clear()
        self._append_log("Настройки сохранены в config.json.")
        self.status.setText("● Настройки сохранены — перечитаются при запуске по F6")

    def _on_targets_edited(self):
        self._targets_dirty = True

    def insert_forbidden_marker(self):
        cursor = self.target_editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        target_text = self.target_editor.toPlainText()
        if target_text and not target_text.endswith("\n"):
            cursor.insertText("\n")
        cursor.insertText("###\n")
        self.target_editor.setTextCursor(cursor)
        self.target_editor.setFocus()

    def _set_target_editor_text(self, text):
        self.target_editor.blockSignals(True)
        self.target_editor.setPlainText(text)
        self.target_editor.blockSignals(False)
        self._targets_dirty = False

    def _reload_target_editor(self):
        target_path = ensure_target_file(self.cfg)
        self.target_file_label.setText(f"Файл: {target_path}")
        self._set_target_editor_text(
            target_path.read_text(encoding="utf-8-sig")
        )

    def _save_target_editor(self, target_path):
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(self.target_editor.toPlainText(), encoding="utf-8")
        self._targets_dirty = False
        self.target_file_label.setText(f"Файл: {target_path}")

    def save_targets_from_ui(self):
        try:
            target_path = ensure_target_file(self.cfg)
            self._save_target_editor(target_path)
        except (OSError, TypeError, ValueError) as exc:
            self._append_log(f"Не удалось сохранить target.txt: {exc}")
            self.status.setText("● Ошибка сохранения цели")
            return
        self._append_log(f"Цели сохранены в {target_path}.")
        self.status.setText("● Цели сохранены")

    def refresh_license_status(self):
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

    def _poll_hotkeys(self):
        try:
            user32 = ctypes.windll.user32
        except Exception:
            return
        f6_is_down = bool(user32.GetAsyncKeyState(0x75) & 0x8000)
        if f6_is_down and not self._f6_was_down:
            self.toggle_automation()
        self._f6_was_down = f6_is_down

        f10_is_down = bool(user32.GetAsyncKeyState(0x79) & 0x8000)
        if f10_is_down and not self._f10_was_down:
            self._on_f10()
        self._f10_was_down = f10_is_down

    def _on_f10(self):
        if self.worker:
            self.worker.emergency_exit()
        self.status.setText("● Аварийная остановка")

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
        if not AUTOMATION_AVAILABLE:
            self.status.setText(f"● Модули автоматизации недоступны: {_AUTOMATION_IMPORT_ERROR}")
            return
        if self.worker and self.worker.is_busy():
            return
        if not self.refresh_license_status():
            self.status.setText("● Для запуска требуется активировать лицензию")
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
            if dirty_values:
                save_config(self.cfg)
            self._push_to_widgets()
            target_path = ensure_target_file(self.cfg)
            if self._targets_dirty:
                self._save_target_editor(target_path)
                target_text = self.target_editor.toPlainText()
            else:
                target_text = target_path.read_text(encoding="utf-8-sig")
                self._set_target_editor_text(target_text)
                self.target_file_label.setText(f"Файл: {target_path}")
            targets = parse_targets(target_text)
            if not targets:
                raise ValueError("Файл target.txt пуст — добавьте целевые строки.")
            if not is_grouped_targets(targets):
                required = int(self.cfg["TARGET_REQUIRED"])
                if required < 1:
                    raise ValueError("TARGET_REQUIRED должен быть не меньше 1.")
                if required > len(targets):
                    raise ValueError(
                        f"TARGET_REQUIRED ({required}) больше числа целей "
                        f"в target.txt ({len(targets)})."
                    )
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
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
        self._append_log("F6 — пауза/продолжение, F10 — аварийная остановка.")
        self.status.setText("● Выполняется")
        self.worker.start()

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

    def _update_attempts(self, timestamp, text):
        lines = text.splitlines(keepends=True)
        marker_index = next(
            (index for index, line in enumerate(lines) if "уровень предмета" in line.casefold()),
            None,
        )
        if marker_index is None:
            return
        item_details = "".join(lines[marker_index + 1:]).strip()
        if not item_details:
            return
        self._clipboard_history.append((timestamp, item_details))
        self._render_attempts()

    def _render_attempts(self):
        query = self.attempts_search.text().strip().casefold()
        matches = []
        for attempt_number, (timestamp, text) in enumerate(self._clipboard_history, start=1):
            folded = text.casefold()
            if query and query not in folded:
                continue

            if query:
                match_at = folded.find(query)
                start = max(0, match_at - 120)
                end = min(len(text), match_at + len(query) + 180)
                snippet = text[start:end]
                if start:
                    snippet = "…" + snippet
                if end < len(text):
                    snippet += "…"
            else:
                snippet = text[:300]
                if len(text) > 300:
                    snippet += "…"
            matches.append((attempt_number, timestamp, snippet))

        while self.attempts_cards_layout.count():
            item = self.attempts_cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for attempt_number, timestamp, snippet in matches:
            card = QFrame()
            card.setObjectName("attemptCard")
            card.setStyleSheet(
                "QFrame#attemptCard { color:#ffffff; background:rgba(11,15,20,180); border:1px solid #2b3442; "
                "border-radius:8px; }"
            )
            card_layout = QHBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)

            attempt_label = QLabel(f"Попытка: {attempt_number}/\n{timestamp}")
            attempt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            attempt_label.setMinimumWidth(120)
            card_layout.addWidget(attempt_label)

            text_label = QLabel(snippet)
            text_label.setWordWrap(True)
            text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card_layout.addWidget(text_label, 1)
            self.attempts_cards_layout.addWidget(card)

        self.attempts_cards_layout.addStretch(1)

    def closeEvent(self, event):
        if self.worker:
            self.worker.stop()
        event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())