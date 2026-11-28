import json
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "build_output" / "search_chaos"
LOG_SOURCE_DIRS = (ROOT / "logs", ROOT / "Log")
EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    "build_output",
    "logs",
    "Log",
}


def copy_text_files(source: Path, destination: Path) -> None:
    for path in source.rglob("*.txt"):
        relative = path.relative_to(source)
        if any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller не установлен. Установите его командой: python -m pip install pyinstaller")
        return 1

    entry_point = ROOT / "search_chaos.py"
    image = ROOT / "poe_trade_background.png"
    config_path = ROOT / "config.json"
    if not entry_point.is_file():
        print(f"Не найден файл приложения: {entry_point}")
        return 1
    if not image.is_file():
        print(f"Не найден файл фона: {image}")
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    work_dir = ROOT / "build_output" / "pyinstaller_work"
    spec_dir = ROOT / "build_output" / "pyinstaller_spec"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "search_chaos",
        "--distpath",
        str(OUTPUT_DIR),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--add-data",
        f"{image};.",
        str(entry_point),
    ]
    subprocess.run(command, cwd=ROOT, check=True)

    rules_dir = OUTPUT_DIR / "rule"
    rules_dir.mkdir(parents=True, exist_ok=True)
    copy_text_files(ROOT, rules_dir)
    log_dir = OUTPUT_DIR / "Log"
    log_dir.mkdir(parents=True, exist_ok=True)

    for source_dir in LOG_SOURCE_DIRS:
        if source_dir.is_dir():
            for path in source_dir.glob("*.txt"):
                shutil.copy2(path, log_dir / path.name)

    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    target_path = Path(config.get("TARGET_FILE", "target.txt"))
    if target_path.is_absolute():
        try:
            target_path = target_path.relative_to(ROOT)
        except ValueError:
            print("TARGET_FILE должен находиться внутри папки проекта для сборки.")
            return 1
    source_target = ROOT / target_path
    output_target = OUTPUT_DIR / "target.txt"
    if output_target.exists() and not output_target.is_file():
        print(f"Путь для файла целей занят не файлом: {output_target}")
        return 1
    if not output_target.exists():
        if source_target.is_file():
            shutil.copy2(source_target, output_target)
        else:
            output_target.touch()
    config["TARGET_FILE"] = "target.txt"
    config["LOG_DIR"] = "Log"
    (OUTPUT_DIR / "config.json").write_text(
        json.dumps(config, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"\nСборка завершена: {OUTPUT_DIR / 'search_chaos.exe'}")
    print("Файл целей находится рядом с exe; журналы — в папке Log.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
