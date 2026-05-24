from dataclasses import asdict, dataclass
import json
from pathlib import Path


CALIBRATION_FILE = Path("config/calibration.json")


@dataclass
class RegionCalibration:
    x: float
    y: float
    scale_x: float = 1.0
    scale_y: float = 1.0
    row_gap: float = 0.0
    option_gap: float = 0.0
    box_width: float = 18.0
    box_height: float = 18.0


@dataclass
class StudentIdCalibration(RegionCalibration):
    digits_count: int = 10
    values_per_digit: int = 10


@dataclass
class AnswerBlockCalibration(RegionCalibration):
    first_question: int = 1
    last_question: int = 50


@dataclass
class ThresholdCalibration:
    black_pixel_threshold: int = 120
    filled_ratio_threshold: float = 0.06
    ambiguous_delta: float = 0.025
    multiple_answer_ratio: float = 0.7


@dataclass
class Calibration:
    template_id: str
    template_name: str
    questions_count: int
    options_count: int
    forms: list
    student_id_area: StudentIdCalibration
    test_form_area: RegionCalibration
    answers_blocks: dict
    thresholds: ThresholdCalibration

    @classmethod
    def defaults(
        cls,
        template_id="ladhiqiya_200",
        template_name="نموذج جامعة اللاذقية - 200 سؤال",
        questions_count=200,
        options_count=5,
        student_id_digits_count=10,
        forms=None,
    ):
        if forms is None:
            forms = ["A", "B", "C", "D"]

        return cls(
            template_id=template_id,
            template_name=template_name,
            questions_count=questions_count,
            options_count=options_count,
            forms=forms,
            student_id_area=StudentIdCalibration(
                x=89,
                y=129,
                row_gap=28,
                option_gap=34,
                box_width=18,
                box_height=18,
                digits_count=student_id_digits_count,
                values_per_digit=10,
            ),
            test_form_area=RegionCalibration(
                x=799,
                y=134,
                row_gap=34,
                option_gap=0,
                box_width=18,
                box_height=18,
            ),
            answers_blocks=create_default_answer_blocks(questions_count, options_count),
            thresholds=ThresholdCalibration(),
        )

    @classmethod
    def load(cls, file_path=CALIBRATION_FILE):
        file_path = Path(file_path)

        if not file_path.exists():
            return cls.defaults()

        try:
            with file_path.open("r", encoding="utf-8") as file:
                saved_values = json.load(file)
        except (OSError, json.JSONDecodeError):
            return cls.defaults()

        if "student_id_area" not in saved_values:
            return cls.load_old_format(saved_values)

        return cls.from_dict(saved_values)

    @classmethod
    def load_old_format(cls, saved_values):
        calibration = cls.defaults()
        thresholds = calibration.thresholds

        for key in asdict(thresholds):
            if key in saved_values:
                setattr(thresholds, key, saved_values[key])

        return calibration

    @classmethod
    def from_dict(cls, values):
        defaults = cls.defaults(
            template_id=values.get("template_id", "ladhiqiya_200"),
            template_name=values.get("template_name", "نموذج جامعة اللاذقية - 200 سؤال"),
            questions_count=values.get("questions_count", 200),
            options_count=values.get("options_count", 5),
            student_id_digits_count=values.get("student_id_digits_count", 10),
            forms=values.get("forms", ["A", "B", "C", "D"]),
        )

        return cls(
            template_id=values.get("template_id", defaults.template_id),
            template_name=values.get("template_name", defaults.template_name),
            questions_count=values.get("questions_count", defaults.questions_count),
            options_count=values.get("options_count", defaults.options_count),
            forms=values.get("forms", defaults.forms),
            student_id_area=student_id_from_dict(
                values.get("student_id_area", {}),
                defaults.student_id_area,
                option_gap_key="digit_gap",
            ),
            test_form_area=region_from_dict(
                values.get("test_form_area", {}),
                defaults.test_form_area,
                row_gap_key="choice_gap",
            ),
            answers_blocks=answer_blocks_from_dict(
                values.get("answers_blocks", {}),
                defaults.answers_blocks,
            ),
            thresholds=thresholds_from_dict(
                values.get("thresholds", {}),
                defaults.thresholds,
            ),
        )

    def save(self, file_path=CALIBRATION_FILE):
        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)

        with file_path.open("w", encoding="utf-8") as file:
            json.dump(self.to_dict(), file, ensure_ascii=False, indent=2)

    def to_dict(self):
        return {
            "template_id": self.template_id,
            "template_name": self.template_name,
            "questions_count": self.questions_count,
            "options_count": self.options_count,
            "student_id_digits_count": self.student_id_area.digits_count,
            "forms": self.forms,
            "student_id_area": student_id_to_dict(self.student_id_area),
            "test_form_area": region_to_dict(self.test_form_area, row_gap_key="choice_gap"),
            "answers_blocks": {
                key: answer_block_to_dict(block)
                for key, block in self.answers_blocks.items()
            },
            "thresholds": asdict(self.thresholds),
        }

    def get_region(self, region_key):
        if region_key == "student_id_area":
            return self.student_id_area

        if region_key == "test_form_area":
            return self.test_form_area

        return self.answers_blocks[region_key]


def region_from_dict(values, default_region, row_gap_key="row_gap", option_gap_key="option_gap"):
    return RegionCalibration(
        x=values.get("x", default_region.x),
        y=values.get("y", default_region.y),
        scale_x=values.get("scale_x", default_region.scale_x),
        scale_y=values.get("scale_y", default_region.scale_y),
        row_gap=values.get(row_gap_key, values.get("row_gap", default_region.row_gap)),
        option_gap=values.get(option_gap_key, values.get("option_gap", default_region.option_gap)),
        box_width=values.get("box_width", default_region.box_width),
        box_height=values.get("box_height", default_region.box_height),
    )


def student_id_from_dict(values, default_region, option_gap_key="digit_gap"):
    region = region_from_dict(values, default_region, option_gap_key=option_gap_key)

    return StudentIdCalibration(
        x=region.x,
        y=region.y,
        scale_x=region.scale_x,
        scale_y=region.scale_y,
        row_gap=region.row_gap,
        option_gap=region.option_gap,
        box_width=region.box_width,
        box_height=region.box_height,
        digits_count=values.get("digits_count", default_region.digits_count),
        values_per_digit=values.get("values_per_digit", default_region.values_per_digit),
    )


def answer_block_from_dict(values, default_block):
    region = region_from_dict(values, default_block)

    return AnswerBlockCalibration(
        first_question=values.get("first_question", default_block.first_question),
        last_question=values.get("last_question", default_block.last_question),
        x=region.x,
        y=region.y,
        scale_x=region.scale_x,
        scale_y=region.scale_y,
        row_gap=region.row_gap,
        option_gap=region.option_gap,
        box_width=region.box_width,
        box_height=region.box_height,
    )


def answer_blocks_from_dict(values, default_blocks):
    if not values:
        values = {}

    answer_blocks = {}

    for key, block_values in values.items():
        default_block = default_blocks.get(
            key,
            AnswerBlockCalibration(
                first_question=block_values.get("first_question", 1),
                last_question=block_values.get("last_question", 50),
                x=block_values.get("x", 79),
                y=block_values.get("y", 439),
                row_gap=block_values.get("row_gap", 18),
                option_gap=block_values.get("option_gap", 25),
                box_width=block_values.get("box_width", 18),
                box_height=block_values.get("box_height", 18),
            ),
        )
        answer_blocks[key] = answer_block_from_dict(block_values, default_block)

    for key, default_block in default_blocks.items():
        if key not in answer_blocks:
            answer_blocks[key] = answer_block_from_dict({}, default_block)

    return answer_blocks


def thresholds_from_dict(values, default_thresholds):
    thresholds = ThresholdCalibration()

    for key in asdict(default_thresholds):
        setattr(thresholds, key, values.get(key, getattr(default_thresholds, key)))

    return thresholds


def region_to_dict(region, row_gap_key="row_gap", option_gap_key="option_gap"):
    return {
        "x": region.x,
        "y": region.y,
        "scale_x": region.scale_x,
        "scale_y": region.scale_y,
        row_gap_key: region.row_gap,
        option_gap_key: region.option_gap,
        "box_width": region.box_width,
        "box_height": region.box_height,
    }


def student_id_to_dict(region):
    values = region_to_dict(region, option_gap_key="digit_gap")
    values["digits_count"] = region.digits_count
    values["values_per_digit"] = region.values_per_digit
    return values


def answer_block_to_dict(block):
    values = region_to_dict(block)
    values["first_question"] = block.first_question
    values["last_question"] = block.last_question
    return values


def calibrate_student_id_from_points(region, first_point, last_point):
    first_x, first_y = first_point
    last_x, last_y = last_point

    digit_gaps_count = max(1, region.digits_count - 1)
    value_gaps_count = max(1, region.values_per_digit - 1)

    region.x = first_x
    region.y = first_y
    region.option_gap = (last_x - first_x) / digit_gaps_count
    region.row_gap = (last_y - first_y) / value_gaps_count


def create_default_answer_blocks(questions_count, options_count):
    blocks = {}
    block_size = 50
    x_positions = [79, 314, 549, 784]

    current_question = 1
    block_index = 0

    while current_question <= questions_count:
        last_question = min(current_question + block_size - 1, questions_count)
        key = f"{current_question}_{last_question}"
        x = x_positions[block_index % len(x_positions)]

        blocks[key] = AnswerBlockCalibration(
            first_question=current_question,
            last_question=last_question,
            x=x,
            y=439,
            row_gap=18,
            option_gap=25,
            box_width=18,
            box_height=18,
        )

        current_question = last_question + 1
        block_index += 1

    return blocks
