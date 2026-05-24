from pathlib import Path
from copy import deepcopy
import shutil

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QPixmap, QPixmapCache, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QSpinBox,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from omr.calibration import Calibration, calibrate_student_id_from_points
from omr.processor import (
    generate_annotated_image_from_array,
    get_region_bounds,
    read_image,
    read_omr_sheet,
    save_reading_debug_json,
)
from omr.template import FixedOmrTemplate
from omr.templates_manager import TemplatesManager
from ui.image_view import CalibrationImageView


class CollapsibleSection(QWidget):
    def __init__(self, title, content_widget, expanded=True):
        super().__init__()

        self.toggle_button = QToolButton()
        self.toggle_button.setText(title)
        self.toggle_button.setCheckable(True)
        self.toggle_button.setChecked(expanded)
        self.toggle_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle_button.clicked.connect(self.update_visibility)

        self.content_widget = content_widget

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.toggle_button)
        layout.addWidget(self.content_widget)
        self.setLayout(layout)

        self.update_visibility()

    def update_visibility(self):
        self.content_widget.setVisible(self.toggle_button.isChecked())


class ManualCalibrationDialog(QDialog):
    calibrationChanged = Signal()

    def __init__(self, parent, calibration, region_key):
        super().__init__(parent)
        self.calibration = calibration
        self.region_key = region_key
        self.region = calibration.get_region(region_key)
        self.original_region = deepcopy(self.region)
        self.original_digits_count = calibration.student_id_area.digits_count
        self.is_restoring = False
        self.fields = {}
        self.digits_spin_box = None

        self.setWindowTitle("الضبط اليدوي للمعايرة")
        self.setLayoutDirection(Qt.RightToLeft)
        self.build_ui()

    def build_ui(self):
        form_layout = QFormLayout()

        if self.region_key == "student_id_area":
            self.digits_spin_box = QSpinBox()
            self.digits_spin_box.setRange(1, 20)
            self.digits_spin_box.setValue(self.calibration.student_id_area.digits_count)
            self.digits_spin_box.setFixedWidth(140)
            self.digits_spin_box.valueChanged.connect(self.apply_live_values)
            form_layout.addRow("عدد خانات رقم الطالب", self.digits_spin_box)

        for key, label, minimum, maximum, step, decimals in self.field_definitions():
            spin_box = QDoubleSpinBox()
            spin_box.setRange(minimum, maximum)
            spin_box.setSingleStep(step)
            spin_box.setDecimals(decimals)
            spin_box.setValue(getattr(self.region, key))
            spin_box.setFixedWidth(140)
            spin_box.valueChanged.connect(self.apply_live_values)
            self.fields[key] = spin_box
            form_layout.addRow(label, spin_box)

        buttons_layout = QHBoxLayout()
        save_button = QPushButton("حفظ")
        cancel_button = QPushButton("إلغاء")
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(save_button)
        buttons_layout.addWidget(cancel_button)

        layout = QVBoxLayout()
        layout.addLayout(form_layout)
        layout.addLayout(buttons_layout)
        self.setLayout(layout)

    def field_definitions(self):
        gap_labels = self.gap_labels()
        return [
            ("x", "الموقع الأفقي", -2000, 3000, 1, 1),
            ("y", "الموقع العمودي", -2000, 3000, 1, 1),
            ("scale_x", "التكبير الأفقي", 0.1, 3.0, 0.01, 3),
            ("scale_y", "التكبير العمودي", 0.1, 3.0, 0.01, 3),
            ("box_width", "عرض مربع القراءة", 2, 150, 0.5, 2),
            ("box_height", "ارتفاع مربع القراءة", 2, 150, 0.5, 2),
            ("row_gap", gap_labels["row_gap"], -200, 200, 0.5, 2),
            ("option_gap", gap_labels["option_gap"], -200, 200, 0.5, 2),
        ]

    def gap_labels(self):
        if self.region_key == "student_id_area":
            return {
                "row_gap": "المسافة بين أرقام الخانة",
                "option_gap": "المسافة بين خانات رقم الطالب",
            }

        if self.region_key == "test_form_area":
            return {
                "row_gap": "المسافة بين اختيارات نموذج الاختبار",
                "option_gap": "المسافة الأفقية",
            }

        return {
            "row_gap": "المسافة بين الصفوف",
            "option_gap": "المسافة بين الخيارات",
        }

    def apply_live_values(self):
        if self.is_restoring:
            return

        for key, spin_box in self.fields.items():
            setattr(self.region, key, spin_box.value())

        if self.digits_spin_box is not None:
            self.calibration.student_id_area.digits_count = self.digits_spin_box.value()

        self.calibrationChanged.emit()

    def restore_original_values(self):
        self.is_restoring = True

        for key, value in vars(self.original_region).items():
            setattr(self.region, key, value)

        self.calibration.student_id_area.digits_count = self.original_digits_count
        self.is_restoring = False
        self.calibrationChanged.emit()

    def reject(self):
        self.restore_original_values()
        super().reject()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.selected_image_path = None
        self.annotated_image_path = None
        self.original_cv_image = None
        self.templates_manager = TemplatesManager()
        self.calibration = self.templates_manager.load_default_template()
        self.current_template_id = self.calibration.template_id
        self.selected_region_key = "student_id_area"
        self.region_inputs = {}
        self.region_input_labels = {}
        self.threshold_inputs = {}
        self.student_digits_input = None
        self.is_updating_controls = False
        self.click_calibration_enabled = False
        self.click_points = []
        self.last_reading_result = None
        self.result_labels = {}
        self.is_calibration_fullscreen = False

        self.setWindowTitle("تصحيح الأوراق الامتحانية")
        self.resize(1500, 860)

        self.template = FixedOmrTemplate()

        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(120)
        self.preview_timer.timeout.connect(self.refresh_annotated_preview)

        # نجعل اتجاه الواجهة من اليمين إلى اليسار لأن التطبيق عربي.
        self.setLayoutDirection(Qt.RightToLeft)
        self.create_actions()
        self.create_menu_bar()
        self.create_toolbar()
        self.create_status_bar()

        self.original_image_label = QLabel("لم يتم اختيار صورة بعد")
        self.original_image_label.setAlignment(Qt.AlignCenter)
        self.original_image_label.setMinimumSize(360, 420)

        self.annotated_view = CalibrationImageView()
        self.annotated_view.setMinimumSize(640, 620)
        self.annotated_view.imageClicked.connect(self.handle_image_click)
        self.annotated_view.regionDragged.connect(self.drag_selected_region)
        self.annotated_view.regionScaleRequested.connect(self.scale_selected_region)

        self.original_area = self.create_original_image_area()
        self.annotated_area = self.create_annotated_image_area()
        self.workspace_tabs = self.create_workspace_tabs()

        main_layout = QVBoxLayout()
        main_layout.addWidget(self.workspace_tabs)

        container = QWidget()
        container.setLayout(main_layout)
        self.setCentralWidget(container)
        self.create_calibration_dock()

        self.load_region_inputs()
        self.refresh_template_selector()
        self.update_manual_labels()
        self.setup_shortcuts()
        self.set_status("جاهز")

    def create_original_image_area(self):
        return self.create_image_area("الصورة الأصلية", self.original_image_label)

    def create_annotated_image_area(self):
        title_label = QLabel("الصورة المعلّمة")
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setStyleSheet("font-size: 16px; font-weight: bold;")

        layout = QVBoxLayout()
        layout.addWidget(title_label)
        layout.addWidget(self.annotated_view)

        area = QWidget()
        area.setLayout(layout)
        return area

    def create_workspace_tabs(self):
        tabs = QTabWidget()
        tabs.addTab(self.original_area, "الصورة الأصلية")
        tabs.addTab(self.annotated_area, "الصورة المعلّمة")
        tabs.addTab(self.create_compare_tab(), "مقارنة")
        tabs.setCurrentIndex(1)
        return tabs

    def create_compare_tab(self):
        widget = QWidget()
        layout = QVBoxLayout()
        layout.addWidget(self.create_results_panel())
        widget.setLayout(layout)
        return widget

    def create_actions(self):
        self.choose_image_action = QAction("اختيار صورة", self)
        self.choose_image_action.setShortcut(QKeySequence("Ctrl+O"))
        self.choose_image_action.triggered.connect(self.choose_image)

        self.open_images_folder_action = QAction("فتح مجلد صور", self)
        self.open_images_folder_action.triggered.connect(self.open_images_folder)

        self.save_template_action = QAction("حفظ نموذج الورقة", self)
        self.save_template_action.setShortcut(QKeySequence("Ctrl+S"))
        self.save_template_action.triggered.connect(self.save_template)

        self.toolbar_save_action = QAction("حفظ", self)
        self.toolbar_save_action.triggered.connect(self.save_template)

        self.save_template_as_action = QAction("حفظ نموذج الورقة باسم", self)
        self.save_template_as_action.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.save_template_as_action.triggered.connect(self.save_template_as)

        self.load_template_action = QAction("تحميل نموذج", self)
        self.load_template_action.triggered.connect(self.load_selected_template)

        self.export_annotated_action = QAction("تصدير الصورة المعلّمة", self)
        self.export_annotated_action.triggered.connect(self.export_annotated_image)

        self.exit_action = QAction("خروج", self)
        self.exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        self.exit_action.triggered.connect(self.close)

        self.undo_action = QAction("تراجع", self)
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.triggered.connect(lambda: self.set_status("لا يوجد إجراء للتراجع"))

        self.redo_action = QAction("إعادة", self)
        self.redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        self.redo_action.triggered.connect(lambda: self.set_status("لا يوجد إجراء للإعادة"))

        self.reset_region_action = QAction("إعادة ضبط المنطقة الحالية", self)
        self.reset_region_action.triggered.connect(self.reset_selected_region)

        self.reset_template_action = QAction("إعادة ضبط نموذج الورقة", self)
        self.reset_template_action.triggered.connect(self.reset_calibration)

        self.duplicate_template_action = QAction("نسخ النموذج", self)
        self.duplicate_template_action.triggered.connect(self.duplicate_template)

        self.delete_template_action = QAction("حذف النموذج", self)
        self.delete_template_action.triggered.connect(self.delete_template)

        self.zoom_in_action = QAction("تكبير", self)
        self.zoom_in_action.setShortcut(QKeySequence("Ctrl++"))
        self.zoom_in_action.triggered.connect(self.zoom_in)

        self.zoom_out_action = QAction("تصغير", self)
        self.zoom_out_action.setShortcut(QKeySequence("Ctrl+-"))
        self.zoom_out_action.triggered.connect(self.zoom_out)

        self.fit_action = QAction("ملاءمة الشاشة", self)
        self.fit_action.setShortcut(QKeySequence("Ctrl+0"))
        self.fit_action.triggered.connect(self.fit_to_screen)

        self.original_size_action = QAction("الحجم الأصلي", self)
        self.original_size_action.setShortcut(QKeySequence("Ctrl+1"))
        self.original_size_action.triggered.connect(self.original_size)

        self.fullscreen_action = QAction("ملء الشاشة", self)
        self.fullscreen_action.setShortcut(QKeySequence("F11"))
        self.fullscreen_action.triggered.connect(self.toggle_calibration_fullscreen)

        self.toggle_panel_action = QAction("إظهار/إخفاء لوحة المعايرة", self)
        self.toggle_panel_action.triggered.connect(self.toggle_calibration_panel)

        self.show_original_image_action = QAction("إظهار الصورة الأصلية", self)
        self.show_original_image_action.triggered.connect(lambda: self.workspace_tabs.setCurrentIndex(0))

        self.show_annotated_image_action = QAction("إظهار الصورة المعلّمة", self)
        self.show_annotated_image_action.triggered.connect(lambda: self.workspace_tabs.setCurrentIndex(1))

        self.show_all_regions_action = QAction("إظهار كل المناطق", self)
        self.show_all_regions_action.triggered.connect(lambda: self.set_show_all_regions(True))

        self.show_current_region_action = QAction("إظهار المنطقة الحالية فقط", self)
        self.show_current_region_action.triggered.connect(lambda: self.set_show_all_regions(False))

        self.test_reading_action = QAction("اختبار القراءة", self)
        self.test_reading_action.triggered.connect(self.test_reading)

        self.calibration_action = QAction("المعايرة", self)
        self.calibration_action.setCheckable(True)
        self.calibration_action.triggered.connect(self.toggle_calibration_panel)

        self.click_calibration_action = QAction("معايرة بالنقر", self)
        self.click_calibration_action.triggered.connect(self.start_click_calibration)

        self.compare_calibration_action = QAction("مقارنة المعايرة", self)
        self.compare_calibration_action.triggered.connect(lambda: self.workspace_tabs.setCurrentIndex(2))

        self.save_calibration_action = QAction("حفظ المعايرة", self)
        self.save_calibration_action.triggered.connect(self.save_template)

        self.load_calibration_action = QAction("تحميل المعايرة", self)
        self.load_calibration_action.triggered.connect(self.load_selected_template)

        self.set_default_template_action = QAction("تعيين النموذج كافتراضي", self)
        self.set_default_template_action.triggered.connect(self.set_default_template)

        self.manual_settings_action = QAction("الضبط اليدوي", self)
        self.manual_settings_action.triggered.connect(self.show_manual_calibration_tab)

        self.reading_settings_action = QAction("إعدادات القراءة", self)
        self.reading_settings_action.triggered.connect(self.show_reading_settings_dialog)

        self.templates_management_action = QAction("نماذج المعايرة", self)
        self.templates_management_action.triggered.connect(self.show_templates_tab)

        self.click_help_action = QAction("شرح المعايرة بالنقر", self)
        self.click_help_action.triggered.connect(self.show_click_calibration_help)

        self.shortcuts_action = QAction("اختصارات لوحة المفاتيح", self)
        self.shortcuts_action.triggered.connect(self.show_shortcuts_dialog)

        self.about_action = QAction("حول البرنامج", self)
        self.about_action.triggered.connect(lambda: QMessageBox.information(self, "حول البرنامج", "برنامج تصحيح الأوراق الامتحانية"))

    def create_menu_bar(self):
        self.menuBar().setLayoutDirection(Qt.RightToLeft)

        file_menu = self.menuBar().addMenu("ملف")
        file_menu.addAction(self.choose_image_action)
        file_menu.addAction(self.open_images_folder_action)
        file_menu.addSeparator()
        file_menu.addAction(self.save_template_action)
        file_menu.addAction(self.save_template_as_action)
        file_menu.addAction(self.export_annotated_action)
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)

        edit_menu = self.menuBar().addMenu("تحرير")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.reset_region_action)
        edit_menu.addAction(self.reset_template_action)

        view_menu = self.menuBar().addMenu("عرض")
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)
        view_menu.addAction(self.fit_action)
        view_menu.addAction(self.original_size_action)
        view_menu.addAction(self.fullscreen_action)
        view_menu.addSeparator()
        view_menu.addAction(self.show_original_image_action)
        view_menu.addAction(self.show_annotated_image_action)
        view_menu.addAction(self.show_all_regions_action)
        view_menu.addAction(self.show_current_region_action)
        view_menu.addAction(self.toggle_panel_action)

        tools_menu = self.menuBar().addMenu("أدوات")
        tools_menu.addAction(self.calibration_action)
        tools_menu.addAction(self.manual_settings_action)
        tools_menu.addAction(self.click_calibration_action)
        tools_menu.addAction(self.test_reading_action)
        tools_menu.addAction(self.reading_settings_action)
        tools_menu.addAction(self.templates_management_action)

        help_menu = self.menuBar().addMenu("مساعدة")
        help_menu.addAction(self.click_help_action)
        help_menu.addAction(self.shortcuts_action)
        help_menu.addAction(self.about_action)

    def create_toolbar(self):
        toolbar = QToolBar("شريط الأدوات")
        toolbar.setMovable(False)
        toolbar.addAction(self.choose_image_action)
        toolbar.addAction(self.test_reading_action)
        toolbar.addAction(self.calibration_action)
        toolbar.addSeparator()
        toolbar.addAction(self.zoom_in_action)
        toolbar.addAction(self.zoom_out_action)
        toolbar.addAction(self.fit_action)
        toolbar.addAction(self.toolbar_save_action)
        self.addToolBar(Qt.TopToolBarArea, toolbar)

    def create_status_bar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.update_status_bar("جاهز")

    def create_image_area(self, title, image_label):
        title_label = QLabel(title)
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setStyleSheet("font-size: 16px; font-weight: bold;")

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setAlignment(Qt.AlignCenter)
        scroll_area.setWidget(image_label)

        layout = QVBoxLayout()
        layout.addWidget(title_label)
        layout.addWidget(scroll_area)

        area = QWidget()
        area.setLayout(layout)
        return area

    def create_calibration_dock(self):
        self.calibration_dock = QDockWidget("المعايرة", self)
        self.calibration_dock.setLayoutDirection(Qt.RightToLeft)
        self.calibration_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.calibration_dock.setMinimumWidth(390)
        self.calibration_dock.visibilityChanged.connect(self.on_calibration_dock_visibility_changed)

        self.calibration_tabs = self.create_calibration_tabs()
        self.calibration_dock.setWidget(self.calibration_tabs)
        self.addDockWidget(Qt.RightDockWidgetArea, self.calibration_dock)
        self.calibration_dock.hide()

    def create_calibration_tabs(self):
        tabs = QTabWidget()
        tabs.setLayoutDirection(Qt.RightToLeft)
        tabs.addTab(self.wrap_panel_tab(self.create_templates_tab()), "نموذج الورقة")
        tabs.addTab(self.wrap_panel_tab(self.create_calibration_tab()), "المعايرة")
        tabs.addTab(self.wrap_panel_tab(self.create_manual_settings_tab()), "الضبط اليدوي")
        tabs.addTab(self.wrap_panel_tab(self.create_reading_settings_tab()), "إعدادات القراءة")
        return tabs

    def wrap_panel_tab(self, widget):
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setWidget(widget)
        return scroll_area

    def create_templates_tab(self):
        content = QWidget()
        content.setLayoutDirection(Qt.RightToLeft)

        self.template_selector = QComboBox()
        self.template_selector.currentIndexChanged.connect(self.on_template_selected)

        form_layout = QFormLayout()
        form_layout.setLabelAlignment(Qt.AlignRight)
        form_layout.addRow("قائمة نموذج الورقة", self.template_selector)

        self.new_template_button = QPushButton("نموذج جديد")
        self.new_template_button.clicked.connect(self.create_new_template)

        self.save_template_button = QPushButton("حفظ النموذج")
        self.save_template_button.clicked.connect(self.save_template)

        save_as_button = QPushButton("حفظ باسم")
        save_as_button.clicked.connect(self.save_template_as)

        load_button = QPushButton("تحميل النموذج")
        load_button.clicked.connect(self.load_selected_template)

        duplicate_button = QPushButton("نسخ النموذج")
        duplicate_button.clicked.connect(self.duplicate_template)

        delete_button = QPushButton("حذف النموذج")
        delete_button.clicked.connect(self.delete_template)

        default_button = QPushButton("تعيين كافتراضي")
        default_button.clicked.connect(self.set_default_template)

        layout = QVBoxLayout()
        layout.addLayout(form_layout)
        for button in [
            self.new_template_button,
            self.save_template_button,
            save_as_button,
            load_button,
            duplicate_button,
            delete_button,
            default_button,
        ]:
            layout.addWidget(button)
        layout.addStretch()
        content.setLayout(layout)
        return content

    def create_calibration_tab(self):
        content = QWidget()
        content.setLayoutDirection(Qt.RightToLeft)

        self.region_selector = QComboBox()
        self.region_selector.currentIndexChanged.connect(self.change_selected_region)
        self.refresh_region_selector()

        self.show_all_checkbox = QCheckBox("إظهار كل المناطق")
        self.show_all_checkbox.setChecked(False)
        self.show_all_checkbox.stateChanged.connect(self.schedule_live_preview)

        region_layout = QFormLayout()
        region_layout.setLabelAlignment(Qt.AlignRight)
        region_layout.addRow("منطقة المعايرة", self.region_selector)
        region_layout.addRow("", self.show_all_checkbox)

        self.instruction_label = QLabel("اختر منطقة المعايرة")
        self.instruction_label.setWordWrap(True)
        self.instruction_label.setStyleSheet("font-weight: bold; color: #444;")

        instruction_box = QGroupBox("تعليمات المعايرة")
        instruction_layout = QVBoxLayout()
        instruction_layout.addWidget(self.instruction_label)
        instruction_box.setLayout(instruction_layout)

        self.click_calibration_button = QPushButton("معايرة بالنقر")
        self.click_calibration_button.clicked.connect(self.start_click_calibration)

        self.cancel_click_calibration_button = QPushButton("إلغاء المعايرة بالنقر")
        self.cancel_click_calibration_button.clicked.connect(self.cancel_click_calibration)
        self.cancel_click_calibration_button.setVisible(False)

        self.click_help_button = QPushButton("شرح المعايرة بالنقر")
        self.click_help_button.clicked.connect(self.show_click_calibration_help)

        self.retest_button = QPushButton("إعادة الاختبار")
        self.retest_button.clicked.connect(self.test_reading)

        self.save_calibration_button = QPushButton("حفظ المعايرة")
        self.save_calibration_button.clicked.connect(self.save_template)

        reset_region_button = QPushButton("إعادة ضبط المنطقة الحالية")
        reset_region_button.clicked.connect(self.reset_selected_region)

        self.status_label = QLabel("جاهز")
        self.status_label.setWordWrap(True)
        status_box = QGroupBox("الحالة")
        status_layout = QVBoxLayout()
        status_layout.addWidget(self.status_label)
        status_box.setLayout(status_layout)

        layout = QVBoxLayout()
        layout.addLayout(region_layout)
        layout.addWidget(instruction_box)
        layout.addWidget(self.click_calibration_button)
        layout.addWidget(self.cancel_click_calibration_button)
        layout.addWidget(self.click_help_button)
        layout.addWidget(self.retest_button)
        layout.addWidget(self.save_calibration_button)
        layout.addWidget(reset_region_button)
        layout.addWidget(status_box)
        layout.addStretch()
        content.setLayout(layout)

        self.update_instruction_text()
        return content

    def create_manual_settings_tab(self):
        content = QWidget()
        content.setLayoutDirection(Qt.RightToLeft)

        form_layout = QFormLayout()
        form_layout.setLabelAlignment(Qt.AlignRight)
        self.add_student_digits_control(form_layout)
        self.add_region_control(form_layout, "الموقع الأفقي", "x", -2000, 3000, 1, decimals=1)
        self.add_region_control(form_layout, "الموقع العمودي", "y", -2000, 3000, 1, decimals=1)
        self.add_region_control(form_layout, "التكبير الأفقي", "scale_x", 0.1, 3.0, 0.01, decimals=3)
        self.add_region_control(form_layout, "التكبير العمودي", "scale_y", 0.1, 3.0, 0.01, decimals=3)
        self.add_region_control(form_layout, "عرض مربع القراءة", "box_width", 2, 150, 0.5, decimals=2)
        self.add_region_control(form_layout, "ارتفاع مربع القراءة", "box_height", 2, 150, 0.5, decimals=2)
        self.add_region_control(form_layout, "المسافة بين الصفوف", "row_gap", -300, 300, 0.5, decimals=2)
        self.add_region_control(form_layout, "المسافة بين الخيارات", "option_gap", -300, 300, 0.5, decimals=2)

        layout = QVBoxLayout()
        layout.addLayout(form_layout)
        layout.addStretch()
        content.setLayout(layout)
        return content

    def create_reading_settings_tab(self):
        content = QWidget()
        content.setLayoutDirection(Qt.RightToLeft)

        note_label = QLabel("لا تغيّر هذه القيم إلا عند الحاجة.")
        note_label.setWordWrap(True)

        form_layout = QFormLayout()
        form_layout.setLabelAlignment(Qt.AlignRight)
        self.add_threshold_integer_control(form_layout, "عتبة اللون الأسود", "black_pixel_threshold", 0, 255)
        self.add_threshold_decimal_control(form_layout, "حد اعتبار الدائرة مظللة", "filled_ratio_threshold", 0.0, 1.0, 0.005)
        self.add_threshold_decimal_control(form_layout, "حد الإجابة غير الواضحة", "ambiguous_delta", 0.0, 1.0, 0.005)
        self.add_threshold_decimal_control(form_layout, "حد الإجابة المتعددة", "multiple_answer_ratio", 0.0, 1.0, 0.01)

        layout = QVBoxLayout()
        layout.addWidget(note_label)
        layout.addLayout(form_layout)
        layout.addStretch()
        content.setLayout(layout)
        return content

    def create_calibration_panel_scroll(self):
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_area.setMinimumWidth(390)
        scroll_area.setWidget(self.create_calibration_panel())
        return scroll_area

    def create_calibration_panel(self):
        group_box = QGroupBox("إعدادات المعايرة")
        group_box.setMinimumWidth(340)

        panel_layout = QVBoxLayout()
        panel_layout.setSpacing(10)
        panel_layout.addWidget(self.create_templates_panel())
        panel_layout.addWidget(self.create_region_panel())
        panel_layout.addWidget(self.create_quick_calibration_panel())
        panel_layout.addWidget(self.create_status_panel())
        panel_layout.addStretch()

        group_box.setLayout(panel_layout)
        return group_box

    def create_templates_panel(self):
        content = QWidget()

        self.template_selector = QComboBox()
        self.template_selector.currentIndexChanged.connect(self.on_template_selected)

        selector_layout = QFormLayout()
        selector_layout.addRow("نموذج الورقة", self.template_selector)

        self.new_template_button = QPushButton("نموذج جديد")
        self.new_template_button.clicked.connect(self.create_new_template)

        self.save_template_button = QPushButton("حفظ")
        self.save_template_button.clicked.connect(self.save_template)

        buttons_layout = QHBoxLayout()
        buttons_layout.addWidget(self.new_template_button)
        buttons_layout.addWidget(self.save_template_button)

        layout = QVBoxLayout()
        layout.addLayout(selector_layout)
        layout.addLayout(buttons_layout)
        content.setLayout(layout)

        return CollapsibleSection("نموذج الورقة", content, expanded=True)

    def create_region_panel(self):
        content = QWidget()

        self.region_selector = QComboBox()
        self.region_selector.currentIndexChanged.connect(self.change_selected_region)
        self.refresh_region_selector()

        self.show_all_checkbox = QCheckBox("إظهار كل المناطق")
        self.show_all_checkbox.setChecked(False)
        self.show_all_checkbox.stateChanged.connect(self.schedule_live_preview)

        layout = QFormLayout()
        layout.setLabelAlignment(Qt.AlignRight)
        layout.addRow("منطقة المعايرة", self.region_selector)
        layout.addRow("", self.show_all_checkbox)
        content.setLayout(layout)

        return CollapsibleSection("منطقة المعايرة", content, expanded=True)

    def create_quick_calibration_panel(self):
        content = QWidget()

        self.instruction_label = QLabel("اختر منطقة المعايرة")
        self.instruction_label.setWordWrap(True)
        self.instruction_label.setStyleSheet("font-weight: bold; color: #444;")

        instruction_box = QGroupBox("تعليمات المعايرة بالنقر")
        instruction_layout = QVBoxLayout()
        instruction_layout.addWidget(self.instruction_label)
        instruction_box.setLayout(instruction_layout)

        self.click_calibration_button = QPushButton("معايرة بالنقر")
        self.click_calibration_button.setStyleSheet("font-weight: bold; padding: 8px;")
        self.click_calibration_button.clicked.connect(self.start_click_calibration)

        self.click_help_button = QPushButton("ما هي المعايرة بالنقر؟")
        self.click_help_button.clicked.connect(self.show_click_calibration_help)

        self.cancel_click_calibration_button = QPushButton("إلغاء المعايرة بالنقر")
        self.cancel_click_calibration_button.clicked.connect(self.cancel_click_calibration)
        self.cancel_click_calibration_button.setVisible(False)

        self.retest_button = QPushButton("إعادة اختبار")
        self.retest_button.clicked.connect(self.test_reading)

        self.save_calibration_button = QPushButton("حفظ المعايرة")
        self.save_calibration_button.clicked.connect(self.save_template)

        self.manual_dialog_button = QPushButton("ضبط يدوي")
        self.manual_dialog_button.clicked.connect(self.show_manual_calibration_dialog)

        buttons_layout = QHBoxLayout()
        buttons_layout.addWidget(self.retest_button)
        buttons_layout.addWidget(self.save_calibration_button)

        layout = QVBoxLayout()
        layout.addWidget(instruction_box)
        layout.addWidget(self.click_calibration_button)
        layout.addWidget(self.cancel_click_calibration_button)
        layout.addWidget(self.click_help_button)
        layout.addLayout(buttons_layout)
        layout.addWidget(self.manual_dialog_button)
        content.setLayout(layout)

        self.update_instruction_text()
        return CollapsibleSection("المعايرة السريعة", content, expanded=True)

    def create_manual_panel(self):
        content = QWidget()
        region_form_layout = QFormLayout()
        region_form_layout.setLabelAlignment(Qt.AlignRight)
        self.add_student_digits_control(region_form_layout)
        self.add_region_control(region_form_layout, "الموقع الأفقي", "x", -2000, 3000, 1, decimals=1)
        self.add_region_control(region_form_layout, "الموقع العمودي", "y", -2000, 3000, 1, decimals=1)
        self.add_region_control(region_form_layout, "التكبير الأفقي", "scale_x", 0.1, 3.0, 0.01, decimals=3)
        self.add_region_control(region_form_layout, "التكبير العمودي", "scale_y", 0.1, 3.0, 0.01, decimals=3)
        self.add_region_control(region_form_layout, "عرض مربع القراءة", "box_width", 2, 150, 0.5, decimals=2)
        self.add_region_control(region_form_layout, "ارتفاع مربع القراءة", "box_height", 2, 150, 0.5, decimals=2)
        self.add_region_control(region_form_layout, "المسافة بين الصفوف", "row_gap", 0, 200, 0.5, decimals=2)
        self.add_region_control(region_form_layout, "المسافة بين الخيارات", "option_gap", 0, 200, 0.5, decimals=2)
        content.setLayout(region_form_layout)
        return CollapsibleSection("الضبط اليدوي", content, expanded=False)

    def create_reading_settings_panel(self):
        content = QWidget()
        note_label = QLabel("لا تغيّر هذه القيم إلا عند الحاجة.")
        note_label.setWordWrap(True)
        thresholds_form_layout = QFormLayout()
        thresholds_form_layout.setLabelAlignment(Qt.AlignRight)
        self.add_threshold_integer_control(thresholds_form_layout, "عتبة اللون الأسود", "black_pixel_threshold", 0, 255)
        self.add_threshold_decimal_control(thresholds_form_layout, "حد اعتبار الدائرة مظللة", "filled_ratio_threshold", 0.0, 1.0, 0.005)
        self.add_threshold_decimal_control(thresholds_form_layout, "حد الإجابة غير الواضحة", "ambiguous_delta", 0.0, 1.0, 0.005)
        self.add_threshold_decimal_control(thresholds_form_layout, "حد الإجابة المتعددة", "multiple_answer_ratio", 0.0, 1.0, 0.01)
        layout = QVBoxLayout()
        layout.addWidget(note_label)
        layout.addLayout(thresholds_form_layout)
        content.setLayout(layout)
        return CollapsibleSection("إعدادات القراءة", content, expanded=False)

    def create_status_panel(self):
        group_box = QGroupBox("الحالة")
        self.status_label = QLabel("اختر منطقة المعايرة")
        self.status_label.setWordWrap(True)
        layout = QVBoxLayout()
        layout.addWidget(self.status_label)
        group_box.setLayout(layout)
        return group_box

    def refresh_template_selector(self):
        if not hasattr(self, "template_selector"):
            return

        self.is_updating_controls = True
        self.template_selector.clear()

        for entry in self.templates_manager.list_templates():
            label = entry.template_name
            if entry.is_default:
                label = f"{label} - افتراضي"
            self.template_selector.addItem(label, entry.template_id)

        index = self.template_selector.findData(self.current_template_id)
        if index >= 0:
            self.template_selector.setCurrentIndex(index)

        self.is_updating_controls = False

    def refresh_region_selector(self):
        if not hasattr(self, "region_selector"):
            return

        self.is_updating_controls = True
        self.region_selector.clear()
        self.region_selector.addItem("رقم الطالب", "student_id_area")
        self.region_selector.addItem("نموذج الاختبار", "test_form_area")

        for key, block in self.calibration.answers_blocks.items():
            self.region_selector.addItem(f"الأسئلة {block.first_question} - {block.last_question}", key)

        index = self.region_selector.findData(self.selected_region_key)
        if index < 0:
            self.selected_region_key = "student_id_area"
            index = self.region_selector.findData(self.selected_region_key)

        self.region_selector.setCurrentIndex(index)
        self.is_updating_controls = False

    def on_template_selected(self, *_args):
        if self.is_updating_controls:
            return

        self.load_selected_template()

    def create_new_template(self):
        values = self.show_template_dialog("نموذج جديد")

        if values is None:
            return

        entry = self.templates_manager.create_template(
            values["template_name"],
            values["questions_count"],
            values["options_count"],
            values["student_id_digits_count"],
            values["forms"],
        )
        self.load_template_by_id(entry.template_id)
        self.set_status("تم إنشاء نموذج معايرة جديد")
        QMessageBox.information(self, "تم", "تم إنشاء نموذج معايرة جديد")

    def save_template(self):
        if self.calibration is None:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        self.update_region_from_inputs()
        self.update_thresholds_from_inputs()
        if self.student_digits_input is not None:
            self.calibration.student_id_area.digits_count = self.student_digits_input.value()

        self.templates_manager.save_template(self.calibration)
        self.refresh_template_selector()
        self.set_status("تم حفظ المعايرة")
        QMessageBox.information(self, "تم", "تم حفظ نموذج المعايرة بنجاح")

    def save_template_as(self):
        if self.calibration is None:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        values = self.show_template_name_dialog("حفظ باسم")

        if values is None:
            return

        entry = self.templates_manager.save_as(self.calibration, values)
        self.load_template_by_id(entry.template_id)
        self.set_status("تم حفظ المعايرة")
        QMessageBox.information(self, "تم", "تم حفظ نسخة جديدة من نموذج المعايرة")

    def load_selected_template(self):
        template_id = self.template_selector.currentData()

        if not template_id:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        self.load_template_by_id(template_id)
        self.set_status("تم تحميل النموذج")
        QMessageBox.information(self, "تم", "تم تحميل نموذج المعايرة")

    def load_template_by_id(self, template_id):
        self.calibration = self.templates_manager.load_template(template_id)
        self.current_template_id = self.calibration.template_id
        self.selected_region_key = "student_id_area"
        self.refresh_template_selector()
        self.refresh_region_selector()
        self.load_region_inputs()
        self.update_manual_labels()
        self.update_threshold_inputs()
        self.schedule_live_preview()

    def duplicate_template(self):
        template_id = self.template_selector.currentData()

        if not template_id:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        entry = self.templates_manager.duplicate_template(template_id)
        self.load_template_by_id(entry.template_id)
        self.set_status("تم حفظ المعايرة")
        QMessageBox.information(self, "تم", "تم حفظ نسخة جديدة من نموذج المعايرة")

    def delete_template(self):
        template_id = self.template_selector.currentData()

        if not template_id:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        answer = QMessageBox.question(
            self,
            "تأكيد",
            "هل أنت متأكد من حذف نموذج المعايرة؟",
        )

        if answer != QMessageBox.Yes:
            return

        try:
            self.templates_manager.delete_template(template_id)
            self.calibration = self.templates_manager.load_default_template()
            self.current_template_id = self.calibration.template_id
            self.refresh_template_selector()
            self.refresh_region_selector()
            self.load_region_inputs()
            self.update_threshold_inputs()
            self.schedule_live_preview()
            self.set_status("تم حذف نموذج المعايرة")
            QMessageBox.information(self, "تم", "تم حذف نموذج المعايرة")
        except ValueError as error:
            self.set_status(str(error))
            QMessageBox.warning(self, "تنبيه", str(error))

    def set_default_template(self):
        template_id = self.template_selector.currentData()

        if not template_id:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار نموذج معايرة أولًا")
            self.set_status("يرجى اختيار نموذج معايرة أولًا")
            return

        self.templates_manager.set_default_template(template_id)
        self.refresh_template_selector()
        self.set_status("تم تعيين النموذج كافتراضي")
        QMessageBox.information(self, "تم", "تم تعيين النموذج كافتراضي")

    def show_template_name_dialog(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setLayoutDirection(Qt.RightToLeft)

        name_input = QLineEdit()
        name_input.setText(f"{self.calibration.template_name} - نسخة")

        layout = QVBoxLayout()
        form_layout = QFormLayout()
        form_layout.addRow("اسم النموذج", name_input)

        buttons_layout = QHBoxLayout()
        ok_button = QPushButton("موافق")
        cancel_button = QPushButton("إلغاء")
        ok_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        buttons_layout.addWidget(ok_button)
        buttons_layout.addWidget(cancel_button)

        layout.addLayout(form_layout)
        layout.addLayout(buttons_layout)
        dialog.setLayout(layout)

        if dialog.exec() != QDialog.Accepted:
            return None

        template_name = name_input.text().strip()
        return template_name or None

    def show_template_dialog(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setLayoutDirection(Qt.RightToLeft)

        name_input = QLineEdit()
        name_input.setText("نموذج جديد")

        questions_input = QSpinBox()
        questions_input.setRange(1, 200)
        questions_input.setValue(200)

        options_input = QSpinBox()
        options_input.setRange(4, 5)
        options_input.setValue(5)

        digits_input = QSpinBox()
        digits_input.setRange(1, 20)
        digits_input.setValue(10)

        forms_input = QLineEdit()
        forms_input.setText("A,B,C,D")

        form_layout = QFormLayout()
        form_layout.addRow("اسم النموذج", name_input)
        form_layout.addRow("عدد الأسئلة", questions_input)
        form_layout.addRow("عدد الخيارات", options_input)
        form_layout.addRow("عدد خانات رقم الطالب", digits_input)
        form_layout.addRow("النماذج المستخدمة", forms_input)

        buttons_layout = QHBoxLayout()
        ok_button = QPushButton("موافق")
        cancel_button = QPushButton("إلغاء")
        ok_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        buttons_layout.addWidget(ok_button)
        buttons_layout.addWidget(cancel_button)

        layout = QVBoxLayout()
        layout.addLayout(form_layout)
        layout.addLayout(buttons_layout)
        dialog.setLayout(layout)

        if dialog.exec() != QDialog.Accepted:
            return None

        template_name = name_input.text().strip()
        forms = [
            form.strip()
            for form in forms_input.text().split(",")
            if form.strip()
        ]

        if not template_name:
            return None

        return {
            "template_name": template_name,
            "questions_count": questions_input.value(),
            "options_count": options_input.value(),
            "student_id_digits_count": digits_input.value(),
            "forms": forms or ["A", "B", "C", "D"],
        }

    def create_results_panel(self):
        group_box = QGroupBox("نتيجة القراءة")

        summary_layout = QFormLayout()
        summary_layout.setLabelAlignment(Qt.AlignRight)

        for key, label_text in [
            ("test_form", "نموذج الاختبار المقروء"),
            ("student_number", "رقم الطالب المقروء"),
            ("read_answers_count", "عدد الإجابات المقروءة"),
            ("empty_answers_count", "عدد الإجابات الفارغة"),
            ("unclear_answers_count", "عدد الإجابات غير الواضحة"),
            ("multiple_answers_count", "عدد الإجابات المتعددة"),
            ("overall_confidence", "نسبة الثقة العامة"),
        ]:
            value_label = QLabel("لا يوجد")
            self.result_labels[key] = value_label
            summary_layout.addRow(label_text, value_label)

        self.answers_table = QTableWidget(0, 4)
        self.answers_table.setHorizontalHeaderLabels([
            "رقم السؤال",
            "الإجابة المقروءة",
            "الحالة",
            "نسبة الثقة",
        ])
        self.answers_table.setMinimumHeight(210)

        layout = QVBoxLayout()
        layout.addLayout(summary_layout)
        layout.addWidget(self.answers_table)

        group_box.setLayout(layout)
        return group_box

    def add_region_control(self, form_layout, label, key, minimum, maximum, step, decimals):
        label_widget = QLabel(label)
        label_widget.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        spin_box = QDoubleSpinBox()
        spin_box.setRange(minimum, maximum)
        spin_box.setSingleStep(step)
        spin_box.setDecimals(decimals)
        spin_box.setFixedWidth(120)
        spin_box.valueChanged.connect(lambda _value, field_key=key: self.on_region_value_changed(field_key))
        self.region_inputs[key] = spin_box
        self.region_input_labels[key] = label_widget
        form_layout.addRow(label_widget, spin_box)

    def add_student_digits_control(self, form_layout):
        spin_box = QSpinBox()
        spin_box.setRange(1, 20)
        spin_box.setValue(self.calibration.student_id_area.digits_count)
        spin_box.setFixedWidth(120)
        spin_box.valueChanged.connect(self.on_student_digits_changed)
        self.student_digits_input = spin_box
        form_layout.addRow("عدد خانات رقم الطالب", spin_box)

    def add_threshold_integer_control(self, form_layout, label, key, minimum, maximum):
        spin_box = QSpinBox()
        spin_box.setRange(minimum, maximum)
        spin_box.setValue(getattr(self.calibration.thresholds, key))
        spin_box.setFixedWidth(120)
        spin_box.valueChanged.connect(lambda _value, field_key=key: self.on_threshold_value_changed(field_key))
        self.threshold_inputs[key] = spin_box
        form_layout.addRow(label, spin_box)

    def add_threshold_decimal_control(self, form_layout, label, key, minimum, maximum, step):
        spin_box = QDoubleSpinBox()
        spin_box.setRange(minimum, maximum)
        spin_box.setSingleStep(step)
        spin_box.setDecimals(3)
        spin_box.setValue(getattr(self.calibration.thresholds, key))
        spin_box.setFixedWidth(120)
        spin_box.valueChanged.connect(lambda _value, field_key=key: self.on_threshold_value_changed(field_key))
        self.threshold_inputs[key] = spin_box
        form_layout.addRow(label, spin_box)

    def setup_shortcuts(self):
        self.left_shortcut = QShortcut(QKeySequence("Left"), self)
        self.left_shortcut.setContext(Qt.ApplicationShortcut)
        self.left_shortcut.activated.connect(lambda: self.move_selected_region(-1, 0))

        self.right_shortcut = QShortcut(QKeySequence("Right"), self)
        self.right_shortcut.setContext(Qt.ApplicationShortcut)
        self.right_shortcut.activated.connect(lambda: self.move_selected_region(1, 0))

        self.up_shortcut = QShortcut(QKeySequence("Up"), self)
        self.up_shortcut.setContext(Qt.ApplicationShortcut)
        self.up_shortcut.activated.connect(lambda: self.move_selected_region(0, -1))

        self.down_shortcut = QShortcut(QKeySequence("Down"), self)
        self.down_shortcut.setContext(Qt.ApplicationShortcut)
        self.down_shortcut.activated.connect(lambda: self.move_selected_region(0, 1))

        self.shift_left_shortcut = QShortcut(QKeySequence("Shift+Left"), self)
        self.shift_left_shortcut.setContext(Qt.ApplicationShortcut)
        self.shift_left_shortcut.activated.connect(lambda: self.move_selected_region(-10, 0))

        self.shift_right_shortcut = QShortcut(QKeySequence("Shift+Right"), self)
        self.shift_right_shortcut.setContext(Qt.ApplicationShortcut)
        self.shift_right_shortcut.activated.connect(lambda: self.move_selected_region(10, 0))

        self.shift_up_shortcut = QShortcut(QKeySequence("Shift+Up"), self)
        self.shift_up_shortcut.setContext(Qt.ApplicationShortcut)
        self.shift_up_shortcut.activated.connect(lambda: self.move_selected_region(0, -10))

        self.shift_down_shortcut = QShortcut(QKeySequence("Shift+Down"), self)
        self.shift_down_shortcut.setContext(Qt.ApplicationShortcut)
        self.shift_down_shortcut.activated.connect(lambda: self.move_selected_region(0, 10))

        self.exit_fullscreen_shortcut = QShortcut(QKeySequence("Esc"), self)
        self.exit_fullscreen_shortcut.setContext(Qt.ApplicationShortcut)
        self.exit_fullscreen_shortcut.activated.connect(self.handle_escape_key)

    def choose_image(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "اختيار صورة",
            "",
            "ملفات الصور (*.png *.jpg *.jpeg *.bmp)",
        )

        if not file_path:
            return

        source_path = Path(file_path)
        upload_path = self.copy_to_uploads(source_path)
        original_cv_image = read_image(upload_path)

        if original_cv_image is None:
            QMessageBox.critical(self, "خطأ", "تعذر قراءة الصورة المختارة")
            return

        self.selected_image_path = upload_path
        self.annotated_image_path = None
        self.original_cv_image = original_cv_image

        self.show_image(self.original_image_label, upload_path)
        self.refresh_annotated_preview()

    def copy_to_uploads(self, source_path):
        uploads_folder = Path("storage/uploads")
        uploads_folder.mkdir(parents=True, exist_ok=True)

        destination_path = uploads_folder / source_path.name

        # إذا كان الملف موجودا سابقا نضيف رقما بسيطا حتى لا نستبدله.
        counter = 1
        while destination_path.exists():
            destination_path = uploads_folder / f"{source_path.stem}_{counter}{source_path.suffix}"
            counter += 1

        shutil.copy2(source_path, destination_path)
        return destination_path

    def change_selected_region(self, *_args):
        if self.is_updating_controls:
            return

        self.selected_region_key = self.region_selector.currentData()
        self.click_calibration_enabled = False
        self.click_points = []
        self.annotated_view.set_click_mode(False)
        self.annotated_view.clear_first_click_marker()
        if hasattr(self, "cancel_click_calibration_button"):
            self.cancel_click_calibration_button.setVisible(False)
        self.load_region_inputs()
        if hasattr(self, "instruction_label"):
            self.update_instruction_text()
        self.update_manual_labels()
        self.set_status("اختر منطقة المعايرة")
        self.schedule_live_preview()

    def load_region_inputs(self):
        self.is_updating_controls = True
        region = self.calibration.get_region(self.selected_region_key)

        if self.student_digits_input is not None:
            self.student_digits_input.setValue(self.calibration.student_id_area.digits_count)

        for key, spin_box in self.region_inputs.items():
            spin_box.setValue(getattr(region, key))

        self.is_updating_controls = False

    def update_region_from_inputs(self):
        region = self.calibration.get_region(self.selected_region_key)

        for key, spin_box in self.region_inputs.items():
            setattr(region, key, spin_box.value())

    def update_thresholds_from_inputs(self):
        for key, spin_box in self.threshold_inputs.items():
            setattr(self.calibration.thresholds, key, spin_box.value())

    def update_threshold_inputs(self):
        self.is_updating_controls = True
        for key, spin_box in self.threshold_inputs.items():
            spin_box.setValue(getattr(self.calibration.thresholds, key))
        self.is_updating_controls = False

    def on_region_value_changed(self, key):
        if self.is_updating_controls:
            return

        self.update_region_from_inputs()
        self.schedule_live_preview()

    def on_student_digits_changed(self, value):
        if self.is_updating_controls:
            return

        self.calibration.student_id_area.digits_count = value
        self.schedule_live_preview()

    def on_threshold_value_changed(self, key):
        if self.is_updating_controls:
            return

        self.update_thresholds_from_inputs()

    def update_manual_labels(self):
        if not hasattr(self, "region_input_labels"):
            return

        if self.selected_region_key == "student_id_area":
            row_gap_label = "المسافة بين أرقام الخانة"
            option_gap_label = "المسافة بين خانات رقم الطالب"
        elif self.selected_region_key == "test_form_area":
            row_gap_label = "المسافة بين اختيارات نموذج الاختبار"
            option_gap_label = "المسافة الأفقية"
        else:
            row_gap_label = "المسافة بين الصفوف"
            option_gap_label = "المسافة بين الخيارات"

        if "row_gap" in self.region_input_labels:
            self.region_input_labels["row_gap"].setText(row_gap_label)

        if "option_gap" in self.region_input_labels:
            self.region_input_labels["option_gap"].setText(option_gap_label)

    def test_reading(self):
        self.update_region_from_inputs()
        self.update_thresholds_from_inputs()

        if self.selected_image_path is None:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار صورة أولا")
            return

        try:
            if self.original_cv_image is None:
                self.original_cv_image = read_image(self.selected_image_path)

            if self.original_cv_image is None:
                raise ValueError("تعذر قراءة الصورة المختارة")

            self.last_reading_result = read_omr_sheet(self.original_cv_image, self.calibration)
            save_reading_debug_json(self.last_reading_result)
            self.update_reading_results_panel()

            self.annotated_image_path = self.create_annotated_path(self.selected_image_path)
            generate_annotated_image_from_array(
                self.original_cv_image,
                self.annotated_image_path,
                self.calibration,
                selected_region_key=self.selected_region_key,
                visibility=self.current_visibility(),
                reading_result=self.last_reading_result,
            )
            self.annotated_view.set_image(self.annotated_image_path)
            self.update_active_region_rect()
            QMessageBox.information(self, "تم", "تمت قراءة الورقة بنجاح")
        except Exception as error:
            QMessageBox.critical(self, "خطأ", f"فشل اختبار القراءة\n{error}")

    def schedule_live_preview(self, *_args):
        if self.selected_image_path is None:
            return

        self.preview_timer.start()

    def refresh_annotated_preview(self):
        self.update_region_from_inputs()
        self.regenerate_annotated_image(show_success=False)

    def regenerate_annotated_image(self, show_success):
        if self.selected_image_path is None:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار صورة أولا")
            return

        try:
            if self.original_cv_image is None:
                self.original_cv_image = read_image(self.selected_image_path)

            if self.original_cv_image is None:
                raise ValueError("تعذر قراءة الصورة المختارة")

            self.annotated_image_path = self.create_annotated_path(self.selected_image_path)
            generate_annotated_image_from_array(
                self.original_cv_image,
                self.annotated_image_path,
                self.calibration,
                selected_region_key=self.selected_region_key,
                visibility=self.current_visibility(),
            )
            self.annotated_view.set_image(self.annotated_image_path)
            self.update_active_region_rect()

            if show_success:
                QMessageBox.information(self, "تم", "تم إنشاء الصورة المعلّمة بنجاح")
        except Exception as error:
            QMessageBox.critical(self, "خطأ", f"فشل إنشاء الصورة المعلّمة\n{error}")

    def update_reading_results_panel(self):
        result = self.last_reading_result

        if result is None:
            return

        test_form_text = result.test_form.form if result.test_form.status == "valid" else result.test_form.message
        student_number_text = result.student_id.student_number if result.student_id.success else result.student_id.message

        self.result_labels["test_form"].setText(test_form_text)
        self.result_labels["student_number"].setText(student_number_text)
        self.result_labels["read_answers_count"].setText(str(result.summary["read_answers_count"]))
        self.result_labels["empty_answers_count"].setText(str(result.summary["empty_answers_count"]))
        self.result_labels["unclear_answers_count"].setText(str(result.summary["unclear_answers_count"]))
        self.result_labels["multiple_answers_count"].setText(str(result.summary["multiple_answers_count"]))
        self.result_labels["overall_confidence"].setText(self.format_confidence(result.summary["overall_confidence"]))

        self.answers_table.setRowCount(len(result.answers))

        for row, answer in enumerate(result.answers):
            self.answers_table.setItem(row, 0, QTableWidgetItem(str(answer.question_number)))
            self.answers_table.setItem(row, 1, QTableWidgetItem(answer.answer or "لا يوجد"))
            self.answers_table.setItem(row, 2, QTableWidgetItem(self.answer_status_text(answer.status)))
            self.answers_table.setItem(row, 3, QTableWidgetItem(self.format_confidence(answer.confidence)))

    def answer_status_text(self, status):
        status_map = {
            "valid": "واضحة",
            "empty": "فارغة",
            "unclear": "غير واضحة",
            "multiple_answers": "إجابة متعددة",
        }

        return status_map.get(status, "غير واضحة")

    def format_confidence(self, confidence):
        return f"{confidence * 100:.1f}٪"

    def set_status(self, text):
        if hasattr(self, "status_label"):
            self.status_label.setText(text)
        self.update_status_bar(text)

    def update_status_bar(self, message):
        if not hasattr(self, "status_bar"):
            return

        template_name = self.calibration.template_name
        region_name = self.current_region_name()
        zoom_percent = int(round(self.annotated_view.zoom_factor * 100)) if hasattr(self, "annotated_view") else 100
        self.status_bar.showMessage(
            f"النموذج: {template_name} | المنطقة: {region_name} | التكبير: {zoom_percent}% | {message}"
        )

    def current_region_name(self):
        if hasattr(self, "region_selector"):
            text = self.region_selector.currentText()
            if text:
                return text

        return "رقم الطالب"

    def open_images_folder(self):
        folder_path = QFileDialog.getExistingDirectory(self, "فتح مجلد صور")
        if folder_path:
            self.set_status("تم اختيار مجلد الصور")

    def export_annotated_image(self):
        if self.annotated_image_path is None or not Path(self.annotated_image_path).exists():
            QMessageBox.warning(self, "تنبيه", "لا توجد صورة معلّمة للتصدير")
            return

        output_path, _ = QFileDialog.getSaveFileName(
            self,
            "تصدير الصورة المعلّمة",
            "الصورة_المعلّمة.png",
            "ملفات الصور (*.png *.jpg *.jpeg)",
        )

        if not output_path:
            return

        shutil.copy2(self.annotated_image_path, output_path)
        self.set_status("تم تصدير الصورة المعلّمة")

    def toggle_calibration_panel(self, *_args):
        if not hasattr(self, "calibration_dock"):
            return

        if self.calibration_dock.isVisible():
            self.calibration_dock.hide()
        else:
            self.show_calibration_panel()

    def show_calibration_panel(self, tab_index=None):
        self.calibration_dock.show()
        self.calibration_dock.raise_()
        if tab_index is not None:
            self.calibration_tabs.setCurrentIndex(tab_index)
        self.set_status("تم إظهار لوحة المعايرة")

    def show_templates_tab(self):
        self.show_calibration_panel(0)

    def show_manual_calibration_tab(self):
        self.show_calibration_panel(2)

    def on_calibration_dock_visibility_changed(self, visible):
        if hasattr(self, "calibration_action"):
            self.calibration_action.setChecked(visible)

        if visible:
            self.set_status("تم إظهار لوحة المعايرة")
        else:
            self.set_status("تم إخفاء لوحة المعايرة")

    def set_show_all_regions(self, show_all):
        if hasattr(self, "show_all_checkbox"):
            self.show_all_checkbox.setChecked(show_all)
        self.schedule_live_preview()
        if show_all:
            self.set_status("إظهار كل المناطق")
        else:
            self.set_status("إظهار المنطقة الحالية فقط")

    def show_shortcuts_dialog(self):
        QMessageBox.information(
            self,
            "اختصارات لوحة المفاتيح",
            "اختيار صورة: Ctrl+O\nحفظ نموذج الورقة: Ctrl+S\nحفظ نموذج الورقة باسم: Ctrl+Shift+S\nتكبير: Ctrl++\nتصغير: Ctrl+-\nملاءمة الشاشة: Ctrl+0\nالحجم الأصلي: Ctrl+1\nملء الشاشة: F11\nإلغاء المعايرة بالنقر أو الخروج من ملء الشاشة: Esc\nخروج: Ctrl+Q",
        )

    def show_manual_calibration_dialog(self):
        dialog = ManualCalibrationDialog(self, self.calibration, self.selected_region_key)
        dialog.calibrationChanged.connect(self.on_manual_calibration_changed)

        if dialog.exec() != QDialog.Accepted:
            return

        self.save_template()

    def on_manual_calibration_changed(self):
        self.load_region_inputs()
        self.schedule_live_preview()
        self.set_status("تم تحديث المعايرة")

    def show_reading_settings_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("إعدادات القراءة")
        dialog.setLayoutDirection(Qt.RightToLeft)

        note_label = QLabel("لا تغيّر هذه القيم إلا عند الحاجة.")
        note_label.setWordWrap(True)

        thresholds = self.calibration.thresholds
        fields = {}

        black_threshold = QSpinBox()
        black_threshold.setRange(0, 255)
        black_threshold.setValue(thresholds.black_pixel_threshold)
        fields["black_pixel_threshold"] = black_threshold

        form_layout = QFormLayout()
        form_layout.addRow("عتبة اللون الأسود", black_threshold)

        for key, label, step in [
            ("filled_ratio_threshold", "حد اعتبار الدائرة مظللة", 0.005),
            ("ambiguous_delta", "حد الإجابة غير الواضحة", 0.005),
            ("multiple_answer_ratio", "حد الإجابة المتعددة", 0.01),
        ]:
            spin_box = QDoubleSpinBox()
            spin_box.setRange(0.0, 1.0)
            spin_box.setDecimals(3)
            spin_box.setSingleStep(step)
            spin_box.setValue(getattr(thresholds, key))
            fields[key] = spin_box
            form_layout.addRow(label, spin_box)

        buttons_layout = QHBoxLayout()
        save_button = QPushButton("حفظ")
        cancel_button = QPushButton("إلغاء")
        reset_button = QPushButton("إعادة الضبط")
        save_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        reset_button.clicked.connect(lambda: self.reset_reading_settings_fields(fields))
        buttons_layout.addWidget(save_button)
        buttons_layout.addWidget(cancel_button)
        buttons_layout.addWidget(reset_button)

        layout = QVBoxLayout()
        layout.addWidget(note_label)
        layout.addLayout(form_layout)
        layout.addLayout(buttons_layout)
        dialog.setLayout(layout)

        if dialog.exec() != QDialog.Accepted:
            return

        thresholds.black_pixel_threshold = fields["black_pixel_threshold"].value()
        thresholds.filled_ratio_threshold = fields["filled_ratio_threshold"].value()
        thresholds.ambiguous_delta = fields["ambiguous_delta"].value()
        thresholds.multiple_answer_ratio = fields["multiple_answer_ratio"].value()
        self.update_threshold_inputs()
        self.set_status("تم حفظ المعايرة")

    def reset_reading_settings_fields(self, fields):
        default_thresholds = Calibration.defaults().thresholds
        fields["black_pixel_threshold"].setValue(default_thresholds.black_pixel_threshold)
        fields["filled_ratio_threshold"].setValue(default_thresholds.filled_ratio_threshold)
        fields["ambiguous_delta"].setValue(default_thresholds.ambiguous_delta)
        fields["multiple_answer_ratio"].setValue(default_thresholds.multiple_answer_ratio)

    def current_visibility(self):
        show_all = self.show_all_checkbox.isChecked() if hasattr(self, "show_all_checkbox") else False
        return {
            "show_student_id": show_all,
            "show_test_form": show_all,
            "show_answers": show_all,
            "show_all": show_all,
        }

    def update_active_region_rect(self):
        if self.original_cv_image is None:
            self.annotated_view.set_active_region_rect(None)
            return

        image_height, image_width = self.original_cv_image.shape[:2]
        rect = get_region_bounds(
            image_width,
            image_height,
            self.calibration,
            self.selected_region_key,
        )
        self.annotated_view.set_active_region_rect(rect)

    def start_click_calibration(self):
        if hasattr(self, "calibration_dock"):
            self.show_calibration_panel(1)

        if self.selected_image_path is None:
            QMessageBox.warning(self, "تنبيه", "يرجى اختيار صورة أولا")
            self.set_status("يرجى اختيار صورة أولا")
            return

        self.click_calibration_enabled = True
        self.click_points = []
        self.annotated_view.set_click_mode(True)
        self.annotated_view.clear_first_click_marker()
        if hasattr(self, "cancel_click_calibration_button"):
            self.cancel_click_calibration_button.setVisible(True)
        self.schedule_live_preview()

        instruction = self.first_click_instruction()
        self.instruction_label.setText(instruction)
        self.set_status(instruction)

    def update_instruction_text(self):
        if self.click_calibration_enabled:
            self.instruction_label.setText(self.first_click_instruction())
            return

        if self.is_answer_region(self.selected_region_key):
            self.instruction_label.setText(
                f"اضغط على زر معايرة بالنقر. {self.first_click_instruction()} ثم {self.second_click_instruction()}"
            )
            return

        if self.selected_region_key == "student_id_area":
            self.instruction_label.setText(
                "اضغط على زر معايرة بالنقر. اضغط على مركز دائرة الرقم 0 في أول خانة، ثم مركز دائرة الرقم 9 في آخر خانة."
            )
            return

        self.instruction_label.setText(
            "اضغط على زر معايرة بالنقر. اضغط على مركز دائرة A، ثم مركز دائرة D."
        )

    def handle_image_click(self, image_x, image_y):
        if not self.click_calibration_enabled or self.original_cv_image is None:
            return

        image_height, image_width = self.original_cv_image.shape[:2]
        reference_x = self.template.image_to_reference_x(image_x, image_width)
        reference_y = self.template.image_to_reference_y(image_y, image_height)

        self.click_points.append((reference_x, reference_y))

        if len(self.click_points) == 1:
            self.annotated_view.set_first_click_marker((image_x, image_y))
            instruction = f"النقطة الأولى محددة، اختر النقطة الثانية. {self.second_click_instruction()}"
            self.instruction_label.setText(instruction)
            self.set_status(instruction)
            return

        self.finish_click_calibration()

    def first_click_instruction(self):
        if self.selected_region_key == "student_id_area":
            return "اضغط على مركز دائرة الرقم 0 في أول خانة من رقم الطالب."

        if self.selected_region_key == "test_form_area":
            return "اضغط على مركز دائرة A في نموذج الاختبار."

        block = self.calibration.answers_blocks[self.selected_region_key]
        return f"اضغط على مركز الخيار A في السؤال {block.first_question}."

    def second_click_instruction(self):
        if self.selected_region_key == "student_id_area":
            return "اضغط على مركز دائرة الرقم 9 في آخر خانة من رقم الطالب."

        if self.selected_region_key == "test_form_area":
            return "اضغط على مركز دائرة D في نموذج الاختبار."

        block = self.calibration.answers_blocks[self.selected_region_key]
        return f"اضغط على مركز الخيار {self.last_answer_option()} في السؤال {block.last_question}."

    def click_success_message(self):
        if self.selected_region_key == "student_id_area":
            return "تمت معايرة رقم الطالب بنجاح"

        if self.selected_region_key == "test_form_area":
            return "تمت معايرة نموذج الاختبار بنجاح"

        block = self.calibration.answers_blocks[self.selected_region_key]
        return f"تمت معايرة الأسئلة {block.first_question} - {block.last_question} بنجاح"

    def finish_click_calibration(self):
        first_point, last_point = self.click_points
        region = self.calibration.get_region(self.selected_region_key)

        if self.is_answer_region(self.selected_region_key):
            self.apply_answer_click_calibration(region, first_point, last_point)
        elif self.selected_region_key == "student_id_area":
            self.apply_student_id_click_calibration(region, first_point, last_point)
        else:
            self.apply_test_form_click_calibration(region, first_point, last_point)

        success_message = self.click_success_message()

        self.click_calibration_enabled = False
        self.click_points = []
        self.annotated_view.set_click_mode(False)
        self.annotated_view.clear_first_click_marker()
        if hasattr(self, "cancel_click_calibration_button"):
            self.cancel_click_calibration_button.setVisible(False)
        self.load_region_inputs()
        self.schedule_live_preview()
        self.instruction_label.setText(success_message)
        self.set_status(success_message)

    def cancel_click_calibration(self):
        self.click_calibration_enabled = False
        self.click_points = []
        self.annotated_view.set_click_mode(False)
        self.annotated_view.clear_first_click_marker()
        if hasattr(self, "cancel_click_calibration_button"):
            self.cancel_click_calibration_button.setVisible(False)
        self.update_instruction_text()
        self.set_status("تم إلغاء المعايرة بالنقر")

    def show_click_calibration_help(self):
        QMessageBox.information(
            self,
            "شرح المعايرة بالنقر",
            "المعايرة بالنقر تعني أنك تحدد نقطتين واضحتين على الورقة، والبرنامج يحسب أماكن باقي الدوائر تلقائيًا.\n\n"
            "رقم الطالب: اضغط على 0 في أول خانة، ثم 9 في آخر خانة.\n"
            "نموذج الاختبار: اضغط على A ثم D.\n"
            "أعمدة الإجابات: اضغط على A في أول سؤال من العمود، ثم E في آخر سؤال من العمود.",
        )

    def handle_escape_key(self):
        if self.click_calibration_enabled:
            self.cancel_click_calibration()
            return

        self.exit_calibration_fullscreen()

    def apply_answer_click_calibration(self, region, first_point, last_point):
        first_x, first_y = first_point
        last_x, last_y = last_point

        option_gaps_count = max(1, self.calibration.options_count - 1)
        question_gaps_count = max(1, region.last_question - region.first_question)
        option_gap = (last_x - first_x) / option_gaps_count
        row_gap = (last_y - first_y) / question_gaps_count

        region.x = first_x
        region.y = first_y
        region.option_gap = option_gap
        region.row_gap = row_gap
        self.update_box_size_from_gaps(region)

    def apply_student_id_click_calibration(self, region, first_point, last_point):
        first_x, first_y = first_point
        last_x, last_y = last_point

        calibrate_student_id_from_points(region, (first_x, first_y), (last_x, last_y))
        self.update_box_size_from_gaps(region)

    def apply_test_form_click_calibration(self, region, first_point, last_point):
        first_x, first_y = first_point
        last_x, last_y = last_point

        region.x = first_x
        region.y = first_y
        region.option_gap = 0
        region.row_gap = (last_y - first_y) / 3
        self.update_box_size_from_gaps(region)

    def update_box_size_from_gaps(self, region):
        useful_gap = max(6, min(abs(region.row_gap), abs(region.option_gap or region.row_gap)))
        region.box_width = max(6, useful_gap * 0.75)
        region.box_height = max(6, useful_gap * 0.75)

    def drag_selected_region(self, image_dx, image_dy, fast_move):
        if self.original_cv_image is None:
            return

        image_height, image_width = self.original_cv_image.shape[:2]
        reference_dx = image_dx / image_width * self.template.reference_width
        reference_dy = image_dy / image_height * self.template.reference_height

        if fast_move:
            reference_dx *= 3
            reference_dy *= 3

        self.move_selected_region(reference_dx, reference_dy)

    def scale_selected_region(self, factor):
        region = self.calibration.get_region(self.selected_region_key)
        region.scale_x = max(0.1, min(3.0, region.scale_x * factor))
        region.scale_y = max(0.1, min(3.0, region.scale_y * factor))
        self.load_region_inputs()
        self.schedule_live_preview()

    def move_selected_region(self, x_change, y_change):
        region = self.calibration.get_region(self.selected_region_key)
        region.x += x_change
        region.y += y_change
        self.load_region_inputs()
        self.schedule_live_preview()

    def zoom_in(self):
        self.annotated_view.zoom_in()
        self.update_status_bar("تم التكبير")

    def zoom_out(self):
        self.annotated_view.zoom_out()
        self.update_status_bar("تم التصغير")

    def fit_to_screen(self):
        self.annotated_view.fit_to_screen()
        self.update_status_bar("تمت ملاءمة الشاشة")

    def original_size(self):
        self.annotated_view.original_size()
        self.update_status_bar("تم عرض الحجم الأصلي")

    def toggle_calibration_fullscreen(self):
        if self.is_calibration_fullscreen:
            self.exit_calibration_fullscreen()
        else:
            self.enter_calibration_fullscreen()

    def enter_calibration_fullscreen(self):
        self.is_calibration_fullscreen = True
        self.workspace_tabs.setCurrentIndex(1)
        self.fullscreen_action.setText("الخروج من ملء الشاشة")
        self.update_status_bar("تم تشغيل ملء الشاشة")
        self.showFullScreen()

    def exit_calibration_fullscreen(self):
        if not self.is_calibration_fullscreen:
            return

        self.is_calibration_fullscreen = False
        self.fullscreen_action.setText("ملء الشاشة")
        self.update_status_bar("تم الخروج من ملء الشاشة")
        self.showNormal()

    def is_answer_region(self, region_key):
        return region_key in self.calibration.answers_blocks

    def last_answer_option(self):
        options = ["A", "B", "C", "D", "E"]
        return options[min(self.calibration.options_count, len(options)) - 1]

    def save_calibration(self):
        self.save_template()

    def load_calibration(self):
        self.load_selected_template()

    def reset_selected_region(self):
        default_calibration = Calibration.defaults(
            template_id=self.calibration.template_id,
            template_name=self.calibration.template_name,
            questions_count=self.calibration.questions_count,
            options_count=self.calibration.options_count,
            student_id_digits_count=self.calibration.student_id_area.digits_count,
            forms=self.calibration.forms,
        )

        if self.selected_region_key == "student_id_area":
            self.calibration.student_id_area = deepcopy(default_calibration.student_id_area)
        elif self.selected_region_key == "test_form_area":
            self.calibration.test_form_area = deepcopy(default_calibration.test_form_area)
        elif self.selected_region_key in default_calibration.answers_blocks:
            self.calibration.answers_blocks[self.selected_region_key] = deepcopy(
                default_calibration.answers_blocks[self.selected_region_key]
            )

        self.load_region_inputs()
        self.schedule_live_preview()
        self.set_status("تمت معايرة المنطقة بنجاح")

    def reset_calibration(self):
        old_calibration = self.calibration
        self.calibration = Calibration.defaults(
            template_id=old_calibration.template_id,
            template_name=old_calibration.template_name,
            questions_count=old_calibration.questions_count,
            options_count=old_calibration.options_count,
            student_id_digits_count=old_calibration.student_id_area.digits_count,
            forms=old_calibration.forms,
        )
        self.load_region_inputs()
        self.update_threshold_inputs()
        self.refresh_region_selector()
        self.schedule_live_preview()

    def create_annotated_path(self, image_path):
        annotated_folder = Path("storage/annotated")
        annotated_folder.mkdir(parents=True, exist_ok=True)

        image_path = Path(image_path)
        return annotated_folder / f"{image_path.stem}_annotated_preview.png"

    def show_image(self, label, image_path):
        QPixmapCache.clear()
        pixmap = QPixmap(str(image_path))

        if pixmap.isNull():
            label.setText("تعذر عرض الصورة")
            return

        scaled_pixmap = pixmap.scaled(
            360,
            620,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )

        label.setPixmap(scaled_pixmap)
