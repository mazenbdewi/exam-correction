from dataclasses import asdict, dataclass
import json
from pathlib import Path

import cv2
import numpy as np

from omr.calibration import Calibration
from omr.template import BubbleGrid, FixedOmrTemplate


ANSWER_OPTIONS = ["A", "B", "C", "D", "E"]


@dataclass
class ChoiceRead:
    label: str
    row: int
    column: int
    ratio: float
    selected: bool


@dataclass
class TestFormReadResult:
    status: str
    form: str | None
    message: str
    confidence: float
    choices: list


@dataclass
class StudentDigitReadResult:
    column: int
    digit: str | None
    status: str
    confidence: float
    choices: list


@dataclass
class StudentIdReadResult:
    success: bool
    status: str
    student_number: str | None
    message: str
    confidence: float
    digits: list
    digit_results: list


@dataclass
class AnswerReadResult:
    question_number: int
    answer: str | None
    status: str
    confidence: float
    choices: list


@dataclass
class OmrReadResult:
    test_form: TestFormReadResult
    student_id: StudentIdReadResult
    answers: list
    summary: dict


def generate_annotated_image(
    image_path,
    output_path,
    calibration=None,
    selected_region_key="1_50",
    visibility=None,
    reading_result=None,
):
    """يرسم مربعات القراءة المتوقعة ويحفظ صورة معلّمة جديدة."""

    image_path = Path(image_path)
    calibration = calibration or Calibration.defaults()

    image = read_image(image_path)

    if image is None:
        raise ValueError("تعذر قراءة الصورة المختارة")

    return generate_annotated_image_from_array(
        image,
        output_path,
        calibration,
        selected_region_key,
        visibility,
        reading_result,
    )


def generate_annotated_image_from_array(
    image,
    output_path,
    calibration=None,
    selected_region_key="1_50",
    visibility=None,
    reading_result=None,
):
    """يرسم المربعات على صورة محملة مسبقا، وهذا أسرع للمعاينة الحية."""

    output_path = Path(output_path)
    calibration = calibration or Calibration.defaults()
    visibility = visibility or default_visibility()

    image_height, image_width = image.shape[:2]
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)

    annotated_image = image.copy()

    if reading_result is not None:
        draw_reading_annotation(annotated_image, template, reading_result, selected_region_key, visibility)
    else:
        draw_template_annotation(annotated_image, template, selected_region_key, visibility)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_image(output_path, annotated_image)

    return output_path


def draw_template_annotation(image, template, selected_region_key, visibility):
    for region_key, grid in template.items():
        if not should_draw_region(region_key, selected_region_key, visibility):
            continue

        is_selected = region_key == selected_region_key
        color = region_color(region_key, is_selected)
        thickness = 3 if is_selected else 1

        draw_grid(image, grid, color, thickness)

        if is_selected:
            draw_region_bounds(image, grid)


def draw_reading_annotation(image, template, reading_result, selected_region_key, visibility):
    draw_template_annotation(image, template, selected_region_key, visibility)

    draw_test_form_reading(image, template["test_form_area"], reading_result.test_form)
    draw_student_id_reading(image, template["student_id_area"], reading_result.student_id)

    answer_by_question = {
        answer.question_number: answer
        for answer in reading_result.answers
    }

    for region_key in answer_region_keys_from_template(template):
        grid = template[region_key]

        for row in range(grid.rows):
            question_number = grid.first_question + row
            answer_result = answer_by_question.get(question_number)

            if answer_result is None:
                continue

            draw_answer_reading(image, grid, row, answer_result)


def draw_test_form_reading(image, grid, result):
    for choice in result.choices:
        color = choice_color(result.status, choice.selected)
        center_x = grid.center_x
        center_y = grid.center_y + choice.row * grid.row_gap
        draw_bubble_box(image, center_x, center_y, grid.box_width, grid.box_height, color, 3)


def draw_student_id_reading(image, grid, result):
    for digit_result in result.digit_results:
        for choice in digit_result.choices:
            color = choice_color(digit_result.status, choice.selected)
            center_x = grid.center_x + choice.column * grid.option_gap
            center_y = grid.center_y + choice.row * grid.row_gap
            draw_bubble_box(image, center_x, center_y, grid.box_width, grid.box_height, color, 2)


def draw_answer_reading(image, grid, row, result):
    for choice in result.choices:
        color = choice_color(result.status, choice.selected)
        center_x = grid.center_x + choice.column * grid.option_gap
        center_y = grid.center_y + row * grid.row_gap
        draw_bubble_box(image, center_x, center_y, grid.box_width, grid.box_height, color, 2)


def choice_color(status, selected):
    if status == "valid" and selected:
        return (0, 170, 0)

    if status == "multiple_answers" and selected:
        return (0, 0, 255)

    if status == "unclear":
        return (0, 165, 255)

    if status == "empty":
        return (150, 150, 150)

    return (180, 180, 180)


def read_omr_sheet(image, calibration=None):
    calibration = calibration or Calibration.defaults()
    image_height, image_width = image.shape[:2]
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)

    test_form = read_test_form_from_template(image, template["test_form_area"], calibration)
    student_id = read_student_number_from_template(image, template["student_id_area"], calibration)
    answers = read_answers_from_template(image, template, calibration)
    summary = build_summary(answers)

    return OmrReadResult(
        test_form=test_form,
        student_id=student_id,
        answers=answers,
        summary=summary,
    )


def read_test_form(image, calibration=None):
    calibration = calibration or Calibration.defaults()
    image_height, image_width = image.shape[:2]
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)
    return read_test_form_from_template(image, template["test_form_area"], calibration)


def read_test_form_from_template(image, grid, calibration):
    choices = []

    for row, option in enumerate(calibration.forms):
        center_x = grid.center_x
        center_y = grid.center_y + row * grid.row_gap
        ratio = calculate_black_ratio(
            image,
            center_x,
            center_y,
            grid.box_width,
            grid.box_height,
            calibration.thresholds.black_pixel_threshold,
        )
        choices.append(ChoiceRead(option, row, 0, ratio, False))

    status, form, confidence = evaluate_choices(choices, calibration)

    if status == "valid":
        message = "نموذج الاختبار المقروء"
    elif status == "multiple_answers":
        message = "يوجد أكثر من اختيار في نموذج الاختبار"
    else:
        message = "نموذج الاختبار غير واضح"

    return TestFormReadResult(
        status=status,
        form=form,
        message=message,
        confidence=confidence,
        choices=choices,
    )


def read_student_number(image, calibration=None):
    """يقرأ رقم الطالب فقط من منطقة رقم الطالب."""

    calibration = calibration or Calibration.defaults()
    image_height, image_width = image.shape[:2]
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)
    return read_student_number_from_template(image, template["student_id_area"], calibration)


def read_student_number_from_template(image, grid, calibration):
    digit_results = []
    digits = []

    for column in range(grid.columns):
        choices = []

        for row in range(grid.rows):
            center_x = grid.center_x + column * grid.option_gap
            center_y = grid.center_y + row * grid.row_gap
            ratio = calculate_black_ratio(
                image,
                center_x,
                center_y,
                grid.box_width,
                grid.box_height,
                calibration.thresholds.black_pixel_threshold,
            )
            choices.append(ChoiceRead(str(row), row, column, ratio, False))

        status, digit, confidence = evaluate_choices(choices, calibration)

        digit_results.append(
            StudentDigitReadResult(
                column=column + 1,
                digit=digit,
                status=status,
                confidence=confidence,
                choices=choices,
            )
        )

        if status == "multiple_answers":
            return StudentIdReadResult(
                success=False,
                status="multiple_answers",
                student_number=None,
                message="يوجد أكثر من اختيار في إحدى خانات رقم الطالب",
                confidence=average_confidence(digit_results),
                digits=digits,
                digit_results=digit_results,
            )

        if status == "empty":
            return StudentIdReadResult(
                success=False,
                status="empty",
                student_number=None,
                message="رقم الطالب ناقص",
                confidence=average_confidence(digit_results),
                digits=digits,
                digit_results=digit_results,
            )

        if status == "unclear":
            return StudentIdReadResult(
                success=False,
                status="unclear",
                student_number=None,
                message="رقم الطالب غير واضح",
                confidence=average_confidence(digit_results),
                digits=digits,
                digit_results=digit_results,
            )

        digits.append(digit)

    expected_digits_count = calibration.student_id_area.digits_count

    if len(digits) != expected_digits_count:
        return StudentIdReadResult(
            success=False,
            status="unclear",
            student_number=None,
            message="رقم الطالب غير واضح",
            confidence=average_confidence(digit_results),
            digits=digits,
            digit_results=digit_results,
        )

    return StudentIdReadResult(
        success=True,
        status="valid",
        student_number="".join(digits),
        message="رقم الطالب المقروء",
        confidence=average_confidence(digit_results),
        digits=digits,
        digit_results=digit_results,
    )


def read_answers(image, calibration=None):
    calibration = calibration or Calibration.defaults()
    image_height, image_width = image.shape[:2]
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)
    return read_answers_from_template(image, template, calibration)


def read_answers_from_template(image, template, calibration):
    answers = []

    answer_options = ANSWER_OPTIONS[:calibration.options_count]

    for region_key in answer_region_keys_from_template(template):
        grid = template[region_key]

        for row in range(grid.rows):
            choices = []
            question_number = grid.first_question + row

            for column, option in enumerate(answer_options):
                center_x = grid.center_x + column * grid.option_gap
                center_y = grid.center_y + row * grid.row_gap
                ratio = calculate_black_ratio(
                    image,
                    center_x,
                    center_y,
                    grid.box_width,
                    grid.box_height,
                    calibration.thresholds.black_pixel_threshold,
                )
                choices.append(ChoiceRead(option, row, column, ratio, False))

            status, answer, confidence = evaluate_choices(choices, calibration)
            answers.append(
                AnswerReadResult(
                    question_number=question_number,
                    answer=answer,
                    status=status,
                    confidence=confidence,
                    choices=choices,
                )
            )

    return answers


def evaluate_choices(choices, calibration):
    thresholds = calibration.thresholds

    if not choices:
        return "empty", None, 0

    sorted_choices = sorted(choices, key=lambda choice: choice.ratio, reverse=True)
    best_choice = sorted_choices[0]
    second_ratio = sorted_choices[1].ratio if len(sorted_choices) > 1 else 0
    selected_choices = [
        choice
        for choice in choices
        if choice.ratio >= thresholds.filled_ratio_threshold
    ]

    for choice in choices:
        choice.selected = choice in selected_choices

    if len(selected_choices) > 1:
        return "multiple_answers", None, round(best_choice.ratio, 4)

    if len(selected_choices) == 1:
        selected = selected_choices[0]
        selected.selected = True

        if selected.ratio - second_ratio < thresholds.ambiguous_delta:
            return "unclear", None, round(selected.ratio, 4)

        if second_ratio > 0 and second_ratio / selected.ratio >= thresholds.multiple_answer_ratio:
            return "multiple_answers", None, round(selected.ratio, 4)

        return "valid", selected.label, round(selected.ratio, 4)

    if best_choice.ratio >= thresholds.filled_ratio_threshold - thresholds.ambiguous_delta:
        best_choice.selected = True
        return "unclear", None, round(best_choice.ratio, 4)

    return "empty", None, round(best_choice.ratio, 4)


def build_summary(answers):
    valid_count = count_answers_by_status(answers, "valid")
    empty_count = count_answers_by_status(answers, "empty")
    unclear_count = count_answers_by_status(answers, "unclear")
    multiple_count = count_answers_by_status(answers, "multiple_answers")

    return {
        "read_answers_count": valid_count,
        "empty_answers_count": empty_count,
        "unclear_answers_count": unclear_count,
        "multiple_answers_count": multiple_count,
        "overall_confidence": overall_confidence(answers),
    }


def count_answers_by_status(answers, status):
    return sum(1 for answer in answers if answer.status == status)


def overall_confidence(answers):
    if not answers:
        return 0

    return round(sum(answer.confidence for answer in answers) / len(answers), 4)


def average_confidence(results):
    if not results:
        return 0

    return round(sum(result.confidence for result in results) / len(results), 4)


def save_reading_debug_json(reading_result, output_path="storage/debug/last_reading.json"):
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(reading_result_to_dict(reading_result), file, ensure_ascii=False, indent=2)


def reading_result_to_dict(reading_result):
    return asdict(reading_result)


def default_visibility():
    return {
        "show_student_id": True,
        "show_test_form": True,
        "show_answers": True,
        "show_all": True,
    }


def should_draw_region(region_key, selected_region_key, visibility):
    if region_key == selected_region_key:
        return True

    if not visibility.get("show_all", True):
        return False

    if region_key == "student_id_area":
        return visibility.get("show_student_id", True)

    if region_key == "test_form_area":
        return visibility.get("show_test_form", True)

    return visibility.get("show_answers", True)


def answer_region_keys_from_template(template):
    return [
        region_key
        for region_key in template
        if region_key not in ["student_id_area", "test_form_area"]
    ]


def region_color(region_key, is_selected):
    if is_selected:
        return (0, 0, 255)

    if region_key == "student_id_area":
        return (210, 160, 80)

    if region_key == "test_form_area":
        return (80, 190, 230)

    return (120, 210, 120)


def draw_grid(image, grid: BubbleGrid, color, thickness):
    """يرسم كل مربعات القراءة داخل شبكة واحدة."""

    for row in range(grid.rows):
        center_y = grid.center_y + row * grid.row_gap

        for column in range(grid.columns):
            center_x = grid.center_x + column * grid.option_gap
            draw_bubble_box(image, center_x, center_y, grid.box_width, grid.box_height, color, thickness)


def draw_bubble_box(image, center_x, center_y, box_width, box_height, color, thickness):
    half_width = box_width / 2
    half_height = box_height / 2

    top_left = (int(round(center_x - half_width)), int(round(center_y - half_height)))
    bottom_right = (int(round(center_x + half_width)), int(round(center_y + half_height)))

    cv2.rectangle(image, top_left, bottom_right, color, thickness)


def draw_region_bounds(image, grid):
    left, top, right, bottom = grid.bounds()
    cv2.rectangle(
        image,
        (int(round(left)), int(round(top))),
        (int(round(right)), int(round(bottom))),
        (0, 0, 255),
        2,
    )


def get_region_bounds(image_width, image_height, calibration, region_key):
    template = FixedOmrTemplate().get_scaled_template(image_width, image_height, calibration)
    return template[region_key].bounds()


def calculate_black_ratio(image, center_x, center_y, box_width, box_height, black_pixel_threshold):
    half_width = box_width / 2
    half_height = box_height / 2

    left = max(0, int(round(center_x - half_width)))
    top = max(0, int(round(center_y - half_height)))
    right = min(image.shape[1], int(round(center_x + half_width)))
    bottom = min(image.shape[0], int(round(center_y + half_height)))

    if right <= left or bottom <= top:
        return 0

    crop = image[top:bottom, left:right]

    if len(crop.shape) == 3:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    else:
        gray = crop

    black_pixels = gray < black_pixel_threshold
    return float(np.count_nonzero(black_pixels)) / float(gray.size)


def read_image(image_path):
    # هذه الطريقة تساعد OpenCV على قراءة المسارات العربية على ويندوز.
    image_bytes = np.fromfile(str(image_path), dtype=np.uint8)
    return cv2.imdecode(image_bytes, cv2.IMREAD_COLOR)


def write_image(image_path, image):
    # هذه الطريقة تساعد OpenCV على حفظ الملفات في مسارات عربية على ويندوز.
    success, encoded_image = cv2.imencode(".png", image)

    if not success:
        raise ValueError("تعذر حفظ الصورة المعلّمة")

    encoded_image.tofile(str(image_path))
