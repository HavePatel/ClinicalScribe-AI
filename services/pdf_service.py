"""PDF generation helpers for standardized SOAP exports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


class PDFService:
    """Render a lightweight hospital-style SOAP PDF without external binaries."""

    def render_visit_soap_pdf(self, patient: dict[str, Any], visit: dict[str, Any]) -> bytes:
        """Build a printable SOAP-note PDF from visit and patient metadata."""

        from fpdf import FPDF

        soap_json = visit.get("soap_json") or {}
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 10, "ClinicalScribe SOAP Note", new_x="LMARGIN", new_y="NEXT")

        pdf.set_font("Helvetica", size=11)
        pdf.cell(0, 8, f"Patient: {patient.get('name') or 'Unknown'}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(
            0,
            8,
            f"DOB: {self._format_date(patient.get('date_of_birth'))}",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.cell(
            0,
            8,
            f"Visit Date: {self._format_date(visit.get('created_at'))}",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.ln(2)

        for heading, key in (
            ("Subjective", "subjective"),
            ("Objective", "objective"),
            ("Assessment", "assessment"),
            ("Plan", "plan"),
        ):
            self._write_section(pdf, heading, soap_json.get(key))

        self._write_section(pdf, "Latest Vitals", soap_json.get("vitals_string"))
        medications = soap_json.get("active_medications") or []
        self._write_section(pdf, "Active Medications", ", ".join(medications) if medications else "")

        pdf.ln(8)
        pdf.set_font("Helvetica", "I", 10)
        doctor_name = visit.get("doctor_name") or "Unknown Doctor"
        pdf.multi_cell(0, 6, f"{doctor_name}\nDigitally signed via ClinicalScribe AI")

        return bytes(pdf.output(dest="S"))

    def _write_section(self, pdf: FPDF, heading: str, body: Any) -> None:
        """Write one labeled SOAP section into the PDF."""

        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, heading, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=11)
        pdf.multi_cell(0, 6, str(body).strip() if body else "Not documented")
        pdf.ln(1)

    def _format_date(self, raw_value: Any) -> str:
        """Format string, date, or datetime values into a readable date label."""

        if not raw_value:
            return "Unknown"
        if isinstance(raw_value, datetime):
            return raw_value.strftime("%Y-%m-%d")
        if isinstance(raw_value, date):
            return raw_value.isoformat()
        text = str(raw_value)
        return text.split("T", 1)[0]
