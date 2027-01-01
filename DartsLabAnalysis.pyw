"""Double-clickable Windows launcher for the separate analysis experiment."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)

if os.name == "nt":
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if pythonw.is_file() and Path(sys.executable).resolve() != pythonw.resolve():
        try:
            subprocess.Popen([str(pythonw), str(Path(__file__).resolve())], cwd=ROOT)
            sys.exit(0)
        except OSError as exc:
            import tkinter.messagebox
            tkinter.messagebox.showerror("DartsLab", str(exc))
            sys.exit(1)

try:
    from experiments.companion.analysis_app import main
except ImportError as exc:
    import tkinter.messagebox
    tkinter.messagebox.showerror("DartsLab", f"仮想環境の依存ライブラリを確認してください。\n{exc}")
    sys.exit(1)

sys.exit(main())
