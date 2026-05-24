from pathlib import Path
import unittest

import cv2
import numpy as np

from omr.calibration import Calibration, calibrate_student_id_from_points
from omr.processor import generate_annotated_image_from_array, read_image, read_student_number
from omr.template import FixedOmrTemplate


class StudentIdTests(unittest.TestCase):
    def create_white_image(self):
        return np.full((1400, 1000, 3), 255, dtype=np.uint8)

    def fill_student_id_digit(self, image, grid, column, digit):
        center_x = grid.center_x + column * grid.option_gap
        center_y = grid.center_y + digit * grid.row_gap
        half_width = grid.box_width / 2
        half_height = grid.box_height / 2

        top_left = (
            int(round(center_x - half_width)),
            int(round(center_y - half_height)),
        )
        bottom_right = (
            int(round(center_x + half_width)),
            int(round(center_y + half_height)),
        )

        cv2.rectangle(image, top_left, bottom_right, (0, 0, 0), -1)

    def student_id_grid(self, calibration):
        template = FixedOmrTemplate().get_scaled_template(1000, 1400, calibration)
        return template["student_id_area"]

    def test_student_id_area_has_10_columns(self):
        calibration = Calibration.defaults()
        grid = self.student_id_grid(calibration)

        self.assertEqual(grid.columns, 10)
        self.assertEqual(grid.rows, 10)

    def test_annotated_image_draws_last_student_id_column(self):
        calibration = Calibration.defaults()
        image = self.create_white_image()
        output_path = Path("/tmp/student_id_10_columns.png")

        generate_annotated_image_from_array(
            image,
            output_path,
            calibration,
            selected_region_key="student_id_area",
            visibility={
                "show_student_id": True,
                "show_test_form": False,
                "show_answers": False,
                "show_all": False,
            },
        )

        annotated = read_image(output_path)
        grid = self.student_id_grid(calibration)
        last_column_x = int(round(grid.center_x + 9 * grid.option_gap))
        first_row_y = int(round(grid.center_y))

        crop = annotated[first_row_y - 12:first_row_y + 12, last_column_x - 12:last_column_x + 12]
        red_pixels = np.count_nonzero(
            (crop[:, :, 2] > 180) & (crop[:, :, 1] < 80) & (crop[:, :, 0] < 80)
        )

        self.assertGreater(red_pixels, 0)

    def test_reading_returns_exactly_10_digits(self):
        calibration = Calibration.defaults()
        image = self.create_white_image()
        grid = self.student_id_grid(calibration)
        expected_number = "2023123456"

        for column, digit_text in enumerate(expected_number):
            self.fill_student_id_digit(image, grid, column, int(digit_text))

        result = read_student_number(image, calibration)

        self.assertTrue(result.success)
        self.assertEqual(result.student_number, expected_number)
        self.assertEqual(len(result.student_number), 10)
        self.assertEqual(result.message, "رقم الطالب المقروء")

    def test_incomplete_student_id_is_unclear(self):
        calibration = Calibration.defaults()
        image = self.create_white_image()
        grid = self.student_id_grid(calibration)

        for column, digit_text in enumerate("2023123456"):
            if column == 4:
                continue

            self.fill_student_id_digit(image, grid, column, int(digit_text))

        result = read_student_number(image, calibration)

        self.assertFalse(result.success)
        self.assertIsNone(result.student_number)
        self.assertEqual(result.message, "رقم الطالب ناقص")

    def test_multiple_digits_in_one_column_are_unclear(self):
        calibration = Calibration.defaults()
        image = self.create_white_image()
        grid = self.student_id_grid(calibration)

        for column, digit_text in enumerate("2023123456"):
            self.fill_student_id_digit(image, grid, column, int(digit_text))

        self.fill_student_id_digit(image, grid, 3, 7)

        result = read_student_number(image, calibration)

        self.assertFalse(result.success)
        self.assertIsNone(result.student_number)
        self.assertEqual(result.message, "يوجد أكثر من اختيار في إحدى خانات رقم الطالب")

    def test_click_calibration_uses_9_gaps_for_10_columns(self):
        calibration = Calibration.defaults()
        region = calibration.student_id_area

        calibrate_student_id_from_points(region, (100, 200), (370, 470))

        self.assertEqual(region.digits_count, 10)
        self.assertEqual(region.values_per_digit, 10)
        self.assertEqual(region.option_gap, 30)
        self.assertEqual(region.row_gap, 30)


if __name__ == "__main__":
    unittest.main()
