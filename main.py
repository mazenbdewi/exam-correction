from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main():
    app = QApplication([])
    app.setLayoutDirection(Qt.RightToLeft)

    window = MainWindow()
    window.show()

    app.exec()


if __name__ == "__main__":
    main()
