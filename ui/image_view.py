from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QScrollArea


class ImageCanvas(QLabel):
    imageClicked = Signal(float, float)
    regionDragged = Signal(float, float, bool)
    regionScaleRequested = Signal(float)

    def __init__(self, parent_view):
        super().__init__()
        self.parent_view = parent_view
        self.zoom_factor = 1.0
        self.active_region_rect = None
        self.click_mode = False
        self.first_click_marker = None
        self.last_mouse_position = QPoint()
        self.mouse_moved = False
        self.dragging_region = False
        self.panning = False

        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setMouseTracking(True)

    def set_active_region_rect(self, rect):
        self.active_region_rect = rect

    def set_click_mode(self, enabled):
        self.click_mode = enabled
        self.setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)

    def set_first_click_marker(self, image_point):
        self.first_click_marker = image_point
        self.update()

    def clear_first_click_marker(self):
        self.first_click_marker = None
        self.update()

    def image_position_from_widget(self, position):
        return position.x() / self.zoom_factor, position.y() / self.zoom_factor

    def is_over_active_region(self, position):
        if self.active_region_rect is None:
            return False

        image_x, image_y = self.image_position_from_widget(position)
        left, top, right, bottom = self.active_region_rect

        return left <= image_x <= right and top <= image_y <= bottom

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return

        self.last_mouse_position = event.position().toPoint()
        self.mouse_moved = False

        if self.click_mode:
            return

        if self.is_over_active_region(self.last_mouse_position):
            self.dragging_region = True
        else:
            self.panning = True

    def mouseMoveEvent(self, event):
        current_position = event.position().toPoint()
        movement = current_position - self.last_mouse_position

        if movement.manhattanLength() > 2:
            self.mouse_moved = True

        if self.dragging_region:
            fast_move = bool(event.modifiers() & Qt.ShiftModifier)
            image_dx = movement.x() / self.zoom_factor
            image_dy = movement.y() / self.zoom_factor
            self.regionDragged.emit(image_dx, image_dy, fast_move)

        if self.panning:
            self.parent_view.horizontalScrollBar().setValue(
                self.parent_view.horizontalScrollBar().value() - movement.x()
            )
            self.parent_view.verticalScrollBar().setValue(
                self.parent_view.verticalScrollBar().value() - movement.y()
            )

        self.last_mouse_position = current_position

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return

        if self.click_mode and not self.mouse_moved:
            image_x, image_y = self.image_position_from_widget(event.position().toPoint())
            self.imageClicked.emit(image_x, image_y)

        self.dragging_region = False
        self.panning = False

    def wheelEvent(self, event):
        position = event.position().toPoint()

        if self.is_over_active_region(position):
            if event.angleDelta().y() > 0:
                self.regionScaleRequested.emit(1.02)
            else:
                self.regionScaleRequested.emit(0.98)

            event.accept()
            return

        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)

        if self.first_click_marker is None:
            return

        image_x, image_y = self.first_click_marker
        marker_x = image_x * self.zoom_factor
        marker_y = image_y * self.zoom_factor

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(220, 20, 60), 3))
        radius = 9
        painter.drawEllipse(QPoint(int(marker_x), int(marker_y)), radius, radius)
        painter.drawLine(int(marker_x - 14), int(marker_y), int(marker_x + 14), int(marker_y))
        painter.drawLine(int(marker_x), int(marker_y - 14), int(marker_x), int(marker_y + 14))


class CalibrationImageView(QScrollArea):
    imageClicked = Signal(float, float)
    regionDragged = Signal(float, float, bool)
    regionScaleRequested = Signal(float)

    def __init__(self):
        super().__init__()

        self.canvas = ImageCanvas(self)
        self.original_pixmap = None
        self.zoom_factor = 1.0

        self.setWidget(self.canvas)
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.canvas.imageClicked.connect(self.imageClicked)
        self.canvas.regionDragged.connect(self.regionDragged)
        self.canvas.regionScaleRequested.connect(self.regionScaleRequested)

    def set_image(self, image_path):
        pixmap = QPixmap(str(image_path))

        if pixmap.isNull():
            self.canvas.setText("تعذر عرض الصورة")
            return

        self.original_pixmap = pixmap
        self.update_scaled_pixmap()

    def update_scaled_pixmap(self):
        if self.original_pixmap is None:
            return

        width = max(1, int(self.original_pixmap.width() * self.zoom_factor))
        height = max(1, int(self.original_pixmap.height() * self.zoom_factor))

        scaled_pixmap = self.original_pixmap.scaled(
            width,
            height,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

        self.canvas.zoom_factor = self.zoom_factor
        self.canvas.setPixmap(scaled_pixmap)
        self.canvas.resize(scaled_pixmap.size())

    def zoom_in(self):
        self.zoom_factor = min(5.0, self.zoom_factor * 1.25)
        self.update_scaled_pixmap()

    def zoom_out(self):
        self.zoom_factor = max(0.1, self.zoom_factor / 1.25)
        self.update_scaled_pixmap()

    def fit_to_screen(self):
        if self.original_pixmap is None:
            return

        available_width = max(1, self.viewport().width() - 20)
        available_height = max(1, self.viewport().height() - 20)

        width_ratio = available_width / self.original_pixmap.width()
        height_ratio = available_height / self.original_pixmap.height()

        self.zoom_factor = max(0.1, min(width_ratio, height_ratio))
        self.update_scaled_pixmap()

    def original_size(self):
        self.zoom_factor = 1.0
        self.update_scaled_pixmap()

    def set_active_region_rect(self, rect):
        self.canvas.set_active_region_rect(rect)

    def set_click_mode(self, enabled):
        self.canvas.set_click_mode(enabled)

    def set_first_click_marker(self, image_point):
        self.canvas.set_first_click_marker(image_point)

    def clear_first_click_marker(self):
        self.canvas.clear_first_click_marker()
