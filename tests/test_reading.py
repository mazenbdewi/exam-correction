import unittest

import cv2
import numpy as np

from omr.calibration import Calibration
from omr.processor import read_answers, read_omr_sheet, read_student_number, read_test_form
from omr.template import FixedOmrTemplate


class ReadingTests(unittest.TestCase):
    def create_calibration(self):
        calibration = Calibration.defaults()
        calibration.thresholds.filled_ratio_threshold = 0.5
        calibration.thresholds.ambiguous_delta = 0.1
        calibration.thresholds.multiple_answer_ratio = 0.7
        return calibration

    def create_white_image(self):
        return np.full((1400, 1000, 3), 255, dtype=np.uint8)

    def template(self, calibration):
        return FixedOmrTemplate().get_scaled_template(1000, 1400, calibration)

    def fill_box(self, image, center_x, center_y, box_width, box_height, ratio=1.0):
        half_width = box_width / 2
        half_height = box_height / 2
        left = int(round(center_x - half_width))
        top = int(round(center_y - half_height))
        right = int(round(center_x + half_width))
        bottom = int(round(center_y + half_height))

        if ratio >= 1.0:
            cv2.rectangle(image, (left, top), (right, bottom), (0, 0, 0), -1)
            return

        width = max(1, right - left)
        height = max(1, bottom - top)
        fill_width = max(1, int(width * ratio))
        cv2.rectangle(image, (left, top), (left + fill_width, bottom), (0, 0, 0), -1)

    def fill_form(self, image, grid, row, ratio=1.0):
        self.fill_box(
            image,
            grid.center_x,
            grid.center_y + row * grid.row_gap,
            grid.box_width,
            grid.box_height,
            ratio,
        )

    def fill_student_digit(self, image, grid, column, digit):
        self.fill_box(
            image,
            grid.center_x + column * grid.option_gap,
            grid.center_y + digit * grid.row_gap,
            grid.box_width,
            grid.box_height,
        )

    def fill_answer(self, image, grid, row, column, ratio=1.0):
        self.fill_box(
            image,
            grid.center_x + column * grid.option_gap,
            grid.center_y + row * grid.row_gap,
            grid.box_width,
            grid.box_height,
            ratio,
        )

    def test_read_test_form_a_b_c_d(self):
        for row, expected_form in enumerate(["A", "B", "C", "D"]):
            calibration = self.create_calibration()
            image = self.create_white_image()
            grid = self.template(calibration)["test_form_area"]
            self.fill_form(image, grid, row)

            result = read_test_form(image, calibration)

            self.assertEqual(result.status, "valid")
            self.assertEqual(result.form, expected_form)

    def test_unclear_test_form(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["test_form_area"]
        self.fill_form(image, grid, 0, ratio=0.42)

        result = read_test_form(image, calibration)

        self.assertEqual(result.status, "unclear")
        self.assertIsNone(result.form)
        self.assertEqual(result.message, "نموذج الاختبار غير واضح")

    def test_reading_exactly_10_student_id_digits(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["student_id_area"]
        expected_number = "2023123456"

        for column, digit_text in enumerate(expected_number):
            self.fill_student_digit(image, grid, column, int(digit_text))

        result = read_student_number(image, calibration)

        self.assertTrue(result.success)
        self.assertEqual(result.student_number, expected_number)
        self.assertEqual(len(result.student_number), 10)

    def test_incomplete_student_id_marked_unclear(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["student_id_area"]

        for column, digit_text in enumerate("2023123456"):
            if column != 8:
                self.fill_student_digit(image, grid, column, int(digit_text))

        result = read_student_number(image, calibration)

        self.assertFalse(result.success)
        self.assertEqual(result.message, "رقم الطالب ناقص")

    def test_multiple_digit_selection_marked_unclear(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["student_id_area"]

        for column, digit_text in enumerate("2023123456"):
            self.fill_student_digit(image, grid, column, int(digit_text))

        self.fill_student_digit(image, grid, 2, 9)

        result = read_student_number(image, calibration)

        self.assertFalse(result.success)
        self.assertEqual(result.message, "يوجد أكثر من اختيار في إحدى خانات رقم الطالب")

    def test_valid_answer_detection(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["1_50"]
        self.fill_answer(image, grid, row=0, column=2)

        result = read_answers(image, calibration)[0]

        self.assertEqual(result.status, "valid")
        self.assertEqual(result.answer, "C")

    def test_empty_answer_detection(self):
        calibration = self.create_calibration()
        image = self.create_white_image()

        result = read_answers(image, calibration)[0]

        self.assertEqual(result.status, "empty")
        self.assertIsNone(result.answer)

    def test_multiple_answer_detection(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["1_50"]
        self.fill_answer(image, grid, row=0, column=1)
        self.fill_answer(image, grid, row=0, column=3)

        result = read_answers(image, calibration)[0]

        self.assertEqual(result.status, "multiple_answers")
        self.assertIsNone(result.answer)

    def test_unclear_answer_detection(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        grid = self.template(calibration)["1_50"]
        self.fill_answer(image, grid, row=0, column=4, ratio=0.42)

        result = read_answers(image, calibration)[0]

        self.assertEqual(result.status, "unclear")
        self.assertIsNone(result.answer)

    def test_read_omr_sheet_summary(self):
        calibration = self.create_calibration()
        image = self.create_white_image()
        template = self.template(calibration)

        self.fill_form(image, template["test_form_area"], 1)
        for column, digit_text in enumerate("2023123456"):
            self.fill_student_digit(image, template["student_id_area"], column, int(digit_text))
        self.fill_answer(image, template["1_50"], row=0, column=0)

        result = read_omr_sheet(image, calibration)

        self.assertEqual(result.test_form.form, "B")
        self.assertEqual(result.student_id.student_number, "2023123456")
        self.assertEqual(result.summary["read_answers_count"], 1)


if __name__ == "__main__":
    unittest.main()
