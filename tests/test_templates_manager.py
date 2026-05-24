import tempfile
import unittest

import numpy as np

from omr.calibration import Calibration
from omr.processor import generate_annotated_image_from_array, read_answers, read_image
from omr.template import FixedOmrTemplate
from omr.templates_manager import TemplatesManager


class TemplatesManagerTests(unittest.TestCase):
    def create_manager(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        return TemplatesManager(self.temp_dir.name)

    def tearDown(self):
        if hasattr(self, "temp_dir"):
            self.temp_dir.cleanup()

    def test_create_new_template(self):
        manager = self.create_manager()
        entry = manager.create_template("نموذج اختبار", questions_count=100, options_count=4, student_id_digits_count=10)

        loaded = manager.load_template(entry.template_id)

        self.assertEqual(loaded.template_name, "نموذج اختبار")
        self.assertEqual(loaded.questions_count, 100)
        self.assertEqual(loaded.options_count, 4)

    def test_save_template(self):
        manager = self.create_manager()
        calibration = manager.load_default_template()
        calibration.thresholds.black_pixel_threshold = 90

        manager.save_template(calibration)
        loaded = manager.load_template(calibration.template_id)

        self.assertEqual(loaded.thresholds.black_pixel_threshold, 90)

    def test_load_template(self):
        manager = self.create_manager()
        entry = manager.create_template("نموذج خمسين سؤال", questions_count=50, options_count=5, student_id_digits_count=8)

        loaded = manager.load_template(entry.template_id)

        self.assertEqual(loaded.questions_count, 50)
        self.assertEqual(loaded.student_id_area.digits_count, 8)

    def test_duplicate_template(self):
        manager = self.create_manager()
        original = manager.load_default_template()

        entry = manager.duplicate_template(original.template_id)
        loaded = manager.load_template(entry.template_id)

        self.assertNotEqual(entry.template_id, original.template_id)
        self.assertIn("نسخة", loaded.template_name)

    def test_delete_template(self):
        manager = self.create_manager()
        entry = manager.create_template("نموذج للحذف")

        manager.delete_template(entry.template_id)

        self.assertIsNone(manager.find_entry(entry.template_id))

    def test_prevent_delete_last_template(self):
        manager = self.create_manager()
        only_entry = manager.list_templates()[0]

        with self.assertRaises(ValueError):
            manager.delete_template(only_entry.template_id)

    def test_set_default_template(self):
        manager = self.create_manager()
        entry = manager.create_template("النموذج الافتراضي الجديد")

        manager.set_default_template(entry.template_id)
        default = manager.get_default_entry()

        self.assertEqual(default.template_id, entry.template_id)

    def test_reading_uses_selected_template(self):
        manager = self.create_manager()
        entry = manager.create_template("نموذج خمسين سؤال", questions_count=50, options_count=4, student_id_digits_count=10)
        calibration = manager.load_template(entry.template_id)
        image = np.full((1400, 1000, 3), 255, dtype=np.uint8)

        answers = read_answers(image, calibration)

        self.assertEqual(len(answers), 50)

    def test_annotated_image_uses_selected_template(self):
        manager = self.create_manager()
        entry = manager.create_template("نموذج أربع خيارات", questions_count=50, options_count=4, student_id_digits_count=10)
        calibration = manager.load_template(entry.template_id)
        image = np.full((1400, 1000, 3), 255, dtype=np.uint8)
        output_path = f"{self.temp_dir.name}/annotated.png"

        generate_annotated_image_from_array(image, output_path, calibration, selected_region_key="1_50")
        annotated = read_image(output_path)
        grid = FixedOmrTemplate().get_scaled_template(1000, 1400, calibration)["1_50"]

        self.assertIsNotNone(annotated)
        self.assertEqual(grid.columns, 4)


if __name__ == "__main__":
    unittest.main()
