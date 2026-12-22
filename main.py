"""DartsLab desktop application entry point."""
import sys

from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("DartsLab")
    app.setOrganizationName("DartsLab")
    window = MainWindow()
    window.show_home()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
