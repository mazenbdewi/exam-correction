from dataclasses import dataclass

from omr.calibration import Calibration, RegionCalibration


@dataclass
class BubbleGrid:
    region_key: str
    center_x: float
    center_y: float
    rows: int
    columns: int
    row_gap: float
    option_gap: float
    box_width: float
    box_height: float
    first_question: int = 1

    def bounds(self):
        left = self.center_x - self.box_width / 2
        top = self.center_y - self.box_height / 2
        right = self.center_x + (self.columns - 1) * self.option_gap + self.box_width / 2
        bottom = self.center_y + (self.rows - 1) * self.row_gap + self.box_height / 2

        return left, top, right, bottom


class FixedOmrTemplate:
    """قالب ثابت مؤقتا لغرض المعايرة البصرية فقط."""

    def __init__(self):
        self.reference_width = 1000
        self.reference_height = 1400

    def get_scaled_template(self, image_width, image_height, calibration=None):
        if calibration is None:
            calibration = Calibration.defaults()

        template = {
            "student_id_area": self.scale_region(
                "student_id_area",
                calibration.student_id_area,
                image_width,
                image_height,
                rows=calibration.student_id_area.values_per_digit,
                columns=calibration.student_id_area.digits_count,
            ),
            "test_form_area": self.scale_region(
                "test_form_area",
                calibration.test_form_area,
                image_width,
                image_height,
                rows=len(calibration.forms),
                columns=1,
            ),
        }

        for region_key in calibration.answers_blocks:
            template[region_key] = self.scale_answer_block(region_key, calibration, image_width, image_height)

        return template

    def scale_answer_block(self, region_key, calibration, image_width, image_height):
        block = calibration.answers_blocks[region_key]

        return self.scale_region(
            region_key,
            block,
            image_width,
            image_height,
            rows=block.last_question - block.first_question + 1,
            columns=calibration.options_count,
            first_question=block.first_question,
        )

    def scale_region(
        self,
        region_key,
        region: RegionCalibration,
        image_width,
        image_height,
        rows,
        columns,
        first_question=1,
    ):
        scale_x = image_width / self.reference_width
        scale_y = image_height / self.reference_height

        return BubbleGrid(
            region_key=region_key,
            center_x=region.x * scale_x,
            center_y=region.y * scale_y,
            rows=rows,
            columns=columns,
            row_gap=region.row_gap * scale_y * region.scale_y,
            option_gap=region.option_gap * scale_x * region.scale_x,
            box_width=max(4, region.box_width * scale_x * region.scale_x),
            box_height=max(4, region.box_height * scale_y * region.scale_y),
            first_question=first_question,
        )

    def image_to_reference_x(self, image_x, image_width):
        return image_x / image_width * self.reference_width

    def image_to_reference_y(self, image_y, image_height):
        return image_y / image_height * self.reference_height
