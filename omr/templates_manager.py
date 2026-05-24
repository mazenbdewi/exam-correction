from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re

from omr.calibration import Calibration


TEMPLATES_DIR = Path("config/templates")
INDEX_FILE = TEMPLATES_DIR / "index.json"


@dataclass
class TemplateIndexEntry:
    template_id: str
    template_name: str
    file_name: str
    questions_count: int
    options_count: int
    student_id_digits_count: int
    is_default: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_dict(cls, values):
        return cls(
            template_id=values["template_id"],
            template_name=values["template_name"],
            file_name=values["file_name"],
            questions_count=values["questions_count"],
            options_count=values["options_count"],
            student_id_digits_count=values["student_id_digits_count"],
            is_default=values.get("is_default", False),
            created_at=values.get("created_at", now_text()),
            updated_at=values.get("updated_at", now_text()),
        )

    def to_dict(self):
        return {
            "template_id": self.template_id,
            "template_name": self.template_name,
            "file_name": self.file_name,
            "questions_count": self.questions_count,
            "options_count": self.options_count,
            "student_id_digits_count": self.student_id_digits_count,
            "is_default": self.is_default,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class TemplatesManager:
    def __init__(self, templates_dir=TEMPLATES_DIR):
        self.templates_dir = Path(templates_dir)
        self.index_file = self.templates_dir / "index.json"
        self.ensure_storage()

    def ensure_storage(self):
        self.templates_dir.mkdir(parents=True, exist_ok=True)

        if not self.index_file.exists():
            self.create_initial_template()
            return

        if not self.list_templates():
            self.create_initial_template()

    def create_initial_template(self):
        calibration_file = Path("config/calibration.json")

        if calibration_file.exists():
            calibration = Calibration.load(calibration_file)
        else:
            calibration = Calibration.defaults()

        calibration.template_id = "ladhiqiya_200"
        calibration.template_name = "نموذج جامعة اللاذقية - 200 سؤال"

        created_at = now_text()
        file_name = "ladhiqiya_200.json"
        self.save_template_file(calibration, file_name, created_at, created_at)

        entry = TemplateIndexEntry(
            template_id=calibration.template_id,
            template_name=calibration.template_name,
            file_name=file_name,
            questions_count=calibration.questions_count,
            options_count=calibration.options_count,
            student_id_digits_count=calibration.student_id_area.digits_count,
            is_default=True,
            created_at=created_at,
            updated_at=created_at,
        )
        self.save_index([entry])

    def list_templates(self):
        if not self.index_file.exists():
            return []

        try:
            with self.index_file.open("r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError):
            return []

        return [
            TemplateIndexEntry.from_dict(item)
            for item in data.get("templates", [])
        ]

    def save_index(self, entries):
        self.templates_dir.mkdir(parents=True, exist_ok=True)

        with self.index_file.open("w", encoding="utf-8") as file:
            json.dump(
                {"templates": [entry.to_dict() for entry in entries]},
                file,
                ensure_ascii=False,
                indent=2,
            )

    def get_default_entry(self):
        entries = self.list_templates()

        for entry in entries:
            if entry.is_default:
                return entry

        return entries[0] if entries else None

    def load_default_template(self):
        entry = self.get_default_entry()

        if entry is None:
            self.create_initial_template()
            entry = self.get_default_entry()

        return self.load_template(entry.template_id)

    def load_template(self, template_id):
        entry = self.find_entry(template_id)

        if entry is None:
            raise ValueError("يرجى اختيار نموذج معايرة أولًا")

        file_path = self.templates_dir / entry.file_name
        return Calibration.load(file_path)

    def save_template(self, calibration):
        entries = self.list_templates()
        entry = self.find_entry(calibration.template_id)

        if entry is None:
            return self.create_template_from_calibration(calibration, is_default=not entries)

        entry.template_name = calibration.template_name
        entry.questions_count = calibration.questions_count
        entry.options_count = calibration.options_count
        entry.student_id_digits_count = calibration.student_id_area.digits_count
        entry.updated_at = now_text()

        self.save_template_file(calibration, entry.file_name, entry.created_at, entry.updated_at)
        self.replace_entry(entry)
        return entry

    def create_template(self, template_name, questions_count=200, options_count=5, student_id_digits_count=10, forms=None):
        template_id = self.unique_template_id(template_name)
        calibration = Calibration.defaults(
            template_id=template_id,
            template_name=template_name,
            questions_count=questions_count,
            options_count=options_count,
            student_id_digits_count=student_id_digits_count,
            forms=forms or ["A", "B", "C", "D"],
        )

        return self.create_template_from_calibration(calibration)

    def create_template_from_calibration(self, calibration, is_default=False):
        entries = self.list_templates()
        created_at = now_text()
        file_name = f"{calibration.template_id}.json"

        entry = TemplateIndexEntry(
            template_id=calibration.template_id,
            template_name=calibration.template_name,
            file_name=file_name,
            questions_count=calibration.questions_count,
            options_count=calibration.options_count,
            student_id_digits_count=calibration.student_id_area.digits_count,
            is_default=is_default or not entries,
            created_at=created_at,
            updated_at=created_at,
        )

        if entry.is_default:
            for item in entries:
                item.is_default = False

        self.save_template_file(calibration, file_name, created_at, created_at)
        entries.append(entry)
        self.save_index(entries)
        return entry

    def duplicate_template(self, template_id, new_template_name=None):
        calibration = self.load_template(template_id)
        source_entry = self.find_entry(template_id)
        new_name = new_template_name or f"{source_entry.template_name} - نسخة"

        calibration.template_id = self.unique_template_id(new_name)
        calibration.template_name = new_name

        return self.create_template_from_calibration(calibration)

    def delete_template(self, template_id):
        entries = self.list_templates()

        if len(entries) <= 1:
            raise ValueError("لا يمكن حذف آخر نموذج معايرة")

        entry = self.find_entry(template_id)

        if entry is None:
            raise ValueError("يرجى اختيار نموذج معايرة أولًا")

        entries = [item for item in entries if item.template_id != template_id]
        file_path = self.templates_dir / entry.file_name

        if file_path.exists():
            file_path.unlink()

        if entry.is_default and entries:
            entries[0].is_default = True

        self.save_index(entries)

    def set_default_template(self, template_id):
        entries = self.list_templates()
        found = False

        for entry in entries:
            entry.is_default = entry.template_id == template_id
            found = found or entry.is_default

        if not found:
            raise ValueError("يرجى اختيار نموذج معايرة أولًا")

        self.save_index(entries)

    def save_as(self, calibration, new_template_name):
        copied_calibration = Calibration.from_dict(calibration.to_dict())
        copied_calibration.template_id = self.unique_template_id(new_template_name)
        copied_calibration.template_name = new_template_name
        return self.create_template_from_calibration(copied_calibration)

    def find_entry(self, template_id):
        for entry in self.list_templates():
            if entry.template_id == template_id:
                return entry

        return None

    def replace_entry(self, updated_entry):
        entries = self.list_templates()

        for index, entry in enumerate(entries):
            if entry.template_id == updated_entry.template_id:
                entries[index] = updated_entry
                break

        self.save_index(entries)

    def save_template_file(self, calibration, file_name, created_at, updated_at):
        values = calibration.to_dict()
        values["created_at"] = created_at
        values["updated_at"] = updated_at

        with (self.templates_dir / file_name).open("w", encoding="utf-8") as file:
            json.dump(values, file, ensure_ascii=False, indent=2)

    def unique_template_id(self, template_name):
        base_id = slugify(template_name)
        existing_ids = {entry.template_id for entry in self.list_templates()}

        if base_id not in existing_ids:
            return base_id

        counter = 2
        while f"{base_id}_{counter}" in existing_ids:
            counter += 1

        return f"{base_id}_{counter}"


def slugify(text):
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()

    if slug:
        return slug

    return f"template_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def now_text():
    return datetime.now().isoformat(timespec="seconds")
