"""PDF generation helpers for standardized SOAP exports."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any


EMPTY_SECTION_TEXT = "No findings recorded for this section."


class ClinicalPDF:  # pragma: no cover
    """Small wrapper around fpdf to attach footer metadata."""

    def __init__(self, *, doctor_name: str, generated_at: str) -> None:
        from fpdf import FPDF

        class _ClinicalDocument(FPDF):
            footer_doctor_name = doctor_name
            footer_generated_at = generated_at

            def footer(self) -> None:  # type: ignore[override]
                self.set_y(-14)
                self.set_draw_color(210, 218, 224)
                self.set_line_width(0.3)
                self.line(12, self.get_y(), 198, self.get_y())
                self.ln(2)
                self.set_font("Lora", "I", 8)
                self.set_text_color(100, 116, 139)
                footer = (
                    "This document was electronically generated and signed by "
                    f"{self.footer_doctor_name} via ClinicalScribe AI on {self.footer_generated_at}."
                )
                self.multi_cell(0, 4, footer, align="C")

        self.document = _ClinicalDocument()


class PDFService:
    """Render branded longitudinal EHR and visit SOAP PDFs."""

    NAVY_RGB = (47, 65, 86)
    TEAL_RGB = (86, 124, 128)
    LIGHT_TEAL_RGB = (240, 249, 250)
    LIGHT_GRAY_RGB = (245, 247, 250)
    SLATE_800_RGB = (30, 41, 59)
    SLATE_500_RGB = (100, 116, 139)
    BORDER_RGB = (215, 223, 229)
    PLAYFAIR_REGULAR_PATH = Path("venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/DejaVuSerif.ttf")
    PLAYFAIR_BOLD_PATH = Path("venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/DejaVuSerif-Bold.ttf")
    LORA_REGULAR_PATH = Path("venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/DejaVuSerif.ttf")
    LORA_ITALIC_PATH = Path("venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/DejaVuSerif-Italic.ttf")

    def render_visit_soap_pdf(self, patient: dict[str, Any], visit: dict[str, Any]) -> bytes:
        """Build a printable SOAP-note PDF from visit and patient metadata."""

        doctor_name = visit.get("doctor_name") or "Unknown Doctor"
        pdf = ClinicalPDF(
            doctor_name=doctor_name,
            generated_at=self._format_datetime(datetime.utcnow()),
        ).document
        pdf.set_auto_page_break(auto=True, margin=20)
        self._register_fonts(pdf)
        self._add_document_page(
            pdf,
            patient=patient,
            right_primary=f"Visit ID: {self._short_visit_id(visit.get('id'))}",
            right_secondary=f"Date of Service: {self._format_date(visit.get('created_at'))}",
        )
        self._render_soap_layout(
            pdf,
            soap_json=visit.get("soap_json") or {},
            billing_codes=visit.get("billing_codes") or [],
            include_section_intro=False,
        )
        return bytes(pdf.output(dest="S"))

    def render_patient_summary_pdf(
        self,
        *,
        patient: dict[str, Any],
        visits: list[dict[str, Any]],
        doctor_profile: dict[str, Any] | None = None,
    ) -> bytes:
        """Build a longitudinal EHR PDF using standardized SOAP subsections."""

        doctor_name = (doctor_profile or {}).get("name") or "Unknown Doctor"
        latest_service_date = self._format_date((visits[0] or {}).get("created_at")) if visits else self._format_date(date.today())
        pdf = ClinicalPDF(
            doctor_name=doctor_name,
            generated_at=self._format_datetime(datetime.utcnow()),
        ).document
        pdf.set_auto_page_break(auto=True, margin=20)
        self._register_fonts(pdf)
        self._add_document_page(
            pdf,
            patient=patient,
            right_primary="Record: Longitudinal EHR",
            right_secondary=f"Date of Service: {latest_service_date}",
        )

        self._draw_section_header(pdf, "Clinical Profile")
        self._draw_labeled_block(pdf, "Allergies", self._join_values(patient.get("allergies")))
        self._draw_labeled_block(pdf, "Past Medical History", self._display_text(patient.get("history")))
        self._draw_labeled_block(pdf, "Immunizations", self._join_values(patient.get("immunizations")))

        medications = self._normalize_medications(
            (visits[0].get("soap_json") or {}).get("active_medications") if visits else []
        )
        self._draw_section_header(pdf, "Active Medications")
        self._draw_medications_table(pdf, medications)

        self._draw_section_header(pdf, "Recent Encounters")
        if not visits:
            self._draw_body_box(pdf, EMPTY_SECTION_TEXT)
        else:
            for index, visit in enumerate(visits[:5], start=1):
                self._ensure_space(pdf, 30)
                self._draw_visit_summary_header(pdf, visit=visit, ordinal=index)
                self._render_soap_layout(
                    pdf,
                    soap_json=visit.get("soap_json") or {},
                    billing_codes=visit.get("billing_codes") or [],
                    include_section_intro=True,
                )

        return bytes(pdf.output(dest="S"))

    def _register_fonts(self, pdf: Any) -> None:
        if self.PLAYFAIR_REGULAR_PATH.exists():
            pdf.add_font("PlayfairDisplay", "", str(self.PLAYFAIR_REGULAR_PATH))
        if self.PLAYFAIR_BOLD_PATH.exists():
            pdf.add_font("PlayfairDisplay", "B", str(self.PLAYFAIR_BOLD_PATH))
        if self.LORA_REGULAR_PATH.exists():
            pdf.add_font("Lora", "", str(self.LORA_REGULAR_PATH))
        if self.LORA_ITALIC_PATH.exists():
            pdf.add_font("Lora", "I", str(self.LORA_ITALIC_PATH))

    def _add_document_page(
        self,
        pdf: Any,
        *,
        patient: dict[str, Any],
        right_primary: str,
        right_secondary: str,
    ) -> None:
        pdf._clinical_patient = patient
        pdf._clinical_right_primary = right_primary
        pdf._clinical_right_secondary = right_secondary
        pdf.add_page()
        self._draw_header(pdf, right_primary=right_primary, right_secondary=right_secondary)
        self._draw_patient_summary_bar(pdf, patient)

    def _draw_header(self, pdf: Any, *, right_primary: str, right_secondary: str) -> None:
        pdf.set_xy(12, 12)
        pdf.set_font("PlayfairDisplay", "B", 16)
        pdf.set_text_color(*self.NAVY_RGB)
        pdf.cell(0, 7, "ClinicalScribe", new_x="LMARGIN", new_y="NEXT")

        pdf.set_xy(130, 12)
        pdf.set_font("Lora", "I", 8)
        pdf.set_text_color(*self.SLATE_500_RGB)
        pdf.multi_cell(pdf.w - 142, 4.2, f"{right_primary}\n{right_secondary}", align="R")

        pdf.set_draw_color(*self.NAVY_RGB)
        pdf.set_line_width(0.5)
        pdf.line(12, 28, 198, 28)
        pdf.set_y(34)

    def _draw_patient_summary_bar(self, pdf: Any, patient: dict[str, Any]) -> None:
        summary = " | ".join(
            [
                patient.get("name") or "Patient",
                self._patient_age_gender(patient),
                patient.get("blood_type") or "--",
                f"DOB: {self._format_date(patient.get('date_of_birth'))}",
            ]
        )
        top = pdf.get_y()
        pdf.set_fill_color(*self.LIGHT_GRAY_RGB)
        pdf.set_draw_color(*self.BORDER_RGB)
        self._draw_panel(pdf, 12, top, 186, 12, style="FD")
        pdf.set_xy(16, top + 3)
        pdf.set_font("Lora", "", 10)
        pdf.set_text_color(*self.SLATE_800_RGB)
        pdf.cell(0, 5, summary, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(6)

    def _draw_section_header(self, pdf: Any, title: str) -> None:
        self._ensure_space(pdf, 16)
        pdf.set_font("PlayfairDisplay", "B", 14)
        pdf.set_text_color(*self.NAVY_RGB)
        pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

    def _draw_subheader(self, pdf: Any, text: str) -> None:
        pdf.set_font("Lora", "I", 8)
        pdf.set_text_color(*self.SLATE_500_RGB)
        pdf.cell(0, 5, text, new_x="LMARGIN", new_y="NEXT")

    def _draw_labeled_block(self, pdf: Any, label: str, value: str) -> None:
        self._draw_subheader(pdf, label)
        self._draw_body_box(pdf, value)

    def _draw_body_box(self, pdf: Any, text: str, *, line_height: float = 5.2) -> None:
        text = text or EMPTY_SECTION_TEXT
        required_height = self._estimate_multicell_height(pdf, text, line_height=line_height) + 4
        self._ensure_space(pdf, required_height)
        pdf.set_font("Lora", "", 10)
        pdf.set_text_color(*self.SLATE_800_RGB)
        pdf.multi_cell(182, line_height, text, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    def _draw_visit_summary_header(self, pdf: Any, *, visit: dict[str, Any], ordinal: int) -> None:
        self._draw_subheader(
            pdf,
            f"Encounter {ordinal} | Visit ID: {self._short_visit_id(visit.get('id'))} | Date of Service: {self._format_date(visit.get('created_at'))}",
        )

    def _render_soap_layout(
        self,
        pdf: Any,
        *,
        soap_json: dict[str, Any],
        billing_codes: list[dict[str, Any]],
        include_section_intro: bool,
    ) -> None:
        subjective = self._display_text(soap_json.get("subjective"))
        objective = self._display_text(soap_json.get("objective"))
        assessment = self._display_text(soap_json.get("assessment"))
        vitals = self._parse_vitals(soap_json.get("vitals_string"))
        icd10_codes = soap_json.get("icd10_codes") or []

        if include_section_intro:
            self._draw_section_header(pdf, "Standardized SOAP Summary")

        self._draw_section_header(pdf, "S | Subjective")
        self._draw_subheader(pdf, "History of Present Illness (HPI)")
        self._draw_body_box(pdf, subjective)

        self._draw_section_header(pdf, "O | Objective")
        self._draw_vitals_box(pdf, vitals=vitals)
        self._draw_body_box(pdf, objective)

        self._draw_section_header(pdf, "A | Assessment")
        self._draw_assessment_block(pdf, assessment=assessment, icd10_codes=icd10_codes, billing_codes=billing_codes)

        plan_items = self._build_plan_items(soap_json)
        self._ensure_space(pdf, self._estimate_plan_height(pdf, plan_items) + 18)
        self._draw_section_header(pdf, "P | Plan")
        self._draw_plan_block(pdf, plan_items)

    def _draw_vitals_box(self, pdf: Any, *, vitals: dict[str, str]) -> None:
        top = pdf.get_y()
        height = 24
        self._ensure_space(pdf, height + 4)
        pdf.set_fill_color(*self.LIGHT_TEAL_RGB)
        pdf.set_draw_color(*self.BORDER_RGB)
        self._draw_panel(pdf, 12, top, 186, height, style="FD")
        labels = [
            ("Temp", vitals.get("temperature")),
            ("BP", vitals.get("blood_pressure")),
            ("HR", vitals.get("heart_rate")),
            ("SpO2", vitals.get("spo2")),
        ]
        for index, (label, value) in enumerate(labels):
            x = 16 + (index * 46)
            pdf.set_xy(x, top + 4)
            pdf.set_font("Lora", "I", 8)
            pdf.set_text_color(*self.SLATE_500_RGB)
            pdf.cell(0, 4, label)
            pdf.set_xy(x, top + 11)
            pdf.set_font("Lora", "", 10)
            pdf.set_text_color(*self.SLATE_800_RGB)
            pdf.cell(38, 5, value or "--")
        pdf.set_y(top + height + 4)

    def _draw_assessment_block(
        self,
        pdf: Any,
        *,
        assessment: str,
        icd10_codes: list[dict[str, Any]],
        billing_codes: list[dict[str, Any]],
    ) -> None:
        diagnoses = self._normalize_diagnoses(assessment, icd10_codes, billing_codes)
        if not diagnoses:
            self._draw_body_box(pdf, EMPTY_SECTION_TEXT, line_height=6)
            return

        self._ensure_space(pdf, self._estimate_assessment_height(pdf, diagnoses))
        for index, diagnosis in enumerate(diagnoses):
            label = "Primary Diagnosis" if index == 0 else "Secondary Diagnosis"
            self._draw_subheader(pdf, label)
            text = diagnosis["description"]
            if diagnosis.get("code"):
                text = f"{text} (ICD-10: {diagnosis['code']})"
            pdf.set_font("Lora", "", 10)
            pdf.set_text_color(*self.SLATE_800_RGB)
            pdf.multi_cell(182, 6, text, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        pdf.ln(2)

    def _draw_plan_block(self, pdf: Any, plan_items: list[tuple[str, str]]) -> None:
        for index, (label, content) in enumerate(plan_items, start=1):
            self._draw_subheader(pdf, f"{index}. {label}")
            pdf.set_font("Lora", "", 10)
            pdf.set_text_color(*self.SLATE_800_RGB)
            pdf.multi_cell(182, 6, content, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
        pdf.ln(2)

    def _draw_panel(self, pdf: Any, x: float, y: float, w: float, h: float, *, style: str) -> None:
        pdf.rect(x, y, w, h, style=style)

    def _draw_medications_table(self, pdf: Any, medications: list[dict[str, str]]) -> None:
        headers = ["Medication", "Dosage", "Start Date"]
        widths = [88, 54, 44]
        self._ensure_space(pdf, max(18, 10 + (len(medications) or 1) * 8))
        pdf.set_fill_color(*self.LIGHT_TEAL_RGB)
        pdf.set_draw_color(*self.BORDER_RGB)
        pdf.set_text_color(*self.NAVY_RGB)
        pdf.set_font("Lora", "I", 8)
        for header, width in zip(headers, widths):
            pdf.cell(width, 8, header, border=1, fill=True)
        pdf.ln()

        pdf.set_font("Lora", "", 10)
        pdf.set_text_color(*self.SLATE_800_RGB)
        if not medications:
            pdf.cell(sum(widths), 8, EMPTY_SECTION_TEXT, border=1)
            pdf.ln(10)
            return

        for medication in medications:
            pdf.cell(widths[0], 8, medication["name"], border=1)
            pdf.cell(widths[1], 8, medication["dosage"], border=1)
            pdf.cell(widths[2], 8, medication["start_date"], border=1)
            pdf.ln()
        pdf.ln(6)

    def _ensure_space(self, pdf: Any, required_height: float) -> None:
        if pdf.get_y() + required_height <= pdf.page_break_trigger:
            return
        patient = getattr(pdf, "_clinical_patient", None)
        right_primary = getattr(pdf, "_clinical_right_primary", None)
        right_secondary = getattr(pdf, "_clinical_right_secondary", None)
        if patient is not None and right_primary and right_secondary:
            self._add_document_page(
                pdf,
                patient=patient,
                right_primary=right_primary,
                right_secondary=right_secondary,
            )
            return
        pdf.add_page()

    def _estimate_multicell_height(self, pdf: Any, text: str, *, line_height: float) -> float:
        pdf.set_font("Lora", "", 10)
        split_lines = pdf.multi_cell(182, line_height, text, split_only=True)
        return max(line_height * max(len(split_lines), 1), line_height)

    def _estimate_assessment_height(self, pdf: Any, diagnoses: list[dict[str, str]]) -> float:
        height = 0.0
        for diagnosis in diagnoses:
            text = diagnosis["description"]
            if diagnosis.get("code"):
                text = f"{text} (ICD-10: {diagnosis['code']})"
            height += 6 + self._estimate_multicell_height(pdf, text, line_height=6) + 2
        return height + 4

    def _estimate_plan_height(self, pdf: Any, plan_items: list[tuple[str, str]]) -> float:
        height = 0.0
        for _, content in plan_items:
            height += 5 + self._estimate_multicell_height(pdf, content, line_height=6) + 2
        return height

    def _normalize_diagnoses(
        self,
        assessment: str,
        icd10_codes: list[dict[str, Any]],
        billing_codes: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        diagnoses: list[dict[str, str]] = []
        if isinstance(icd10_codes, list) and icd10_codes:
            for entry in icd10_codes:
                if not isinstance(entry, dict):
                    continue
                description = str(entry.get("description") or "").strip()
                code = str(entry.get("code") or "").strip()
                if description:
                    diagnoses.append({"description": description, "code": code})
            return diagnoses

        if assessment and assessment != EMPTY_SECTION_TEXT:
            lines = [line.strip(" -") for line in assessment.splitlines() if line.strip()]
            if not lines:
                lines = [assessment]
            for index, line in enumerate(lines):
                code = ""
                if index < len(billing_codes):
                    code = str((billing_codes[index] or {}).get("code") or "").strip()
                diagnoses.append({"description": line, "code": code})
        return diagnoses

    def _build_plan_items(self, soap_json: dict[str, Any]) -> list[tuple[str, str]]:
        plan_text = self._display_text(soap_json.get("plan"))
        lines = [line.strip(" -") for line in str(plan_text).splitlines() if line.strip()]
        patient_instructions: list[str] = []
        follow_up: list[str] = []
        prescriptions: list[str] = []

        for line in lines:
            lower_line = line.lower()
            if "follow" in lower_line or "review" in lower_line or "return" in lower_line:
                follow_up.append(line)
            elif "rx" in lower_line or "prescrib" in lower_line or "medication" in lower_line:
                prescriptions.append(line)
            else:
                patient_instructions.append(line)

        medications = self._normalize_medications(soap_json.get("active_medications") or [])
        if medications and not prescriptions:
            prescriptions = [f"{med['name']} - {med['dosage']}" for med in medications]

        return [
            ("Patient Instructions", self._list_to_text(patient_instructions) or EMPTY_SECTION_TEXT),
            ("Follow-up", self._list_to_text(follow_up) or EMPTY_SECTION_TEXT),
            ("Prescriptions", self._list_to_text(prescriptions) or EMPTY_SECTION_TEXT),
        ]

    def _parse_vitals(self, vitals_string: Any) -> dict[str, str]:
        import re

        text = str(vitals_string or "")
        temp_match = re.search(r"(?:temp|temperature)[:\s]*(\d+(?:\.\d+)?)", text, re.I)
        bp_match = re.search(r"(?:bp|blood pressure)[:\s]*(\d+/\d+)", text, re.I)
        hr_match = re.search(r"(?:hr|heart rate)[:\s]*(\d+)", text, re.I)
        spo2_match = re.search(r"(?:spo2|oxygen saturation|o2)[:\s]*(\d+%?)", text, re.I)
        return {
            "temperature": temp_match.group(1) if temp_match else "",
            "blood_pressure": bp_match.group(1) if bp_match else "",
            "heart_rate": f"{hr_match.group(1)} bpm" if hr_match else "",
            "spo2": spo2_match.group(1) if spo2_match else "",
        }

    def _patient_age_gender(self, patient: dict[str, Any]) -> str:
        age = str(patient.get("age") or "--")
        gender = str(patient.get("gender") or "").strip()
        return f"{age} {gender[:1].upper()}".strip()

    def _short_visit_id(self, raw_value: Any) -> str:
        text = str(raw_value or "").strip()
        return text[:8] if text else "--"

    def _join_values(self, raw_value: Any) -> str:
        if isinstance(raw_value, list):
            cleaned = [str(item).strip() for item in raw_value if str(item).strip()]
            return ", ".join(cleaned) if cleaned else EMPTY_SECTION_TEXT
        if isinstance(raw_value, str):
            return raw_value.strip() or EMPTY_SECTION_TEXT
        return EMPTY_SECTION_TEXT

    def _display_text(self, raw_value: Any) -> str:
        text = str(raw_value).strip() if raw_value is not None else ""
        return text or EMPTY_SECTION_TEXT

    def _list_to_text(self, items: list[str]) -> str:
        return "\n".join(items)

    def _format_date(self, raw_value: Any) -> str:
        if not raw_value:
            return "--"
        if isinstance(raw_value, datetime):
            return raw_value.strftime("%Y-%m-%d")
        if isinstance(raw_value, date):
            return raw_value.isoformat()
        text = str(raw_value)
        return text.split("T", 1)[0]

    def _format_datetime(self, raw_value: datetime) -> str:
        return raw_value.strftime("%Y-%m-%d %H:%M UTC")

    def _normalize_medications(self, medications: Any) -> list[dict[str, str]]:
        if not isinstance(medications, list):
            return []

        normalized: list[dict[str, str]] = []
        for item in medications:
            text = str(item).strip()
            if not text:
                continue
            name = text.split(" - ", 1)[0].split(",", 1)[0].strip()
            normalized.append(
                {
                    "name": name or text,
                    "dosage": text if text != name else "--",
                    "start_date": "--",
                }
            )
        return normalized
