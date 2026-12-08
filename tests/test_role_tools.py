import os
import unittest
from collections import Counter
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from docx import Document
from pypdf import PdfReader

from modules import role_tools


class RoleToolTests(unittest.TestCase):
    def test_exported_files_preserve_multiline_unicode_result(self):
        title = "Fixture résumé"
        result = "Café & <notes>\n\nPrice 20 € — ready ✓\n"
        txt, _ = role_tools.export_result(title, result, "txt")
        self.assertEqual(txt.read().decode("utf-8"), f"{title}\n\n{role_tools.NOTICE}\n\n{result}")

        docx, _ = role_tools.export_result(title, result, "docx")
        paragraphs = Document(docx).paragraphs
        self.assertEqual(paragraphs[0].style.name, "Heading 1")
        self.assertEqual([p.text for p in paragraphs], [title, role_tools.NOTICE, result])

        pdf, _ = role_tools.export_result(title, result, "pdf")
        extracted = "\n".join(page.extract_text() for page in PdfReader(pdf).pages)
        self.assertEqual(extracted.splitlines(),
                         [title, role_tools.NOTICE, "Café & <notes>", "Price 20 € — ready ✓"])

    def test_all_table_three_tools_are_present(self):
        self.assertEqual(len({tool.name for tool in role_tools.TOOLS.values()}), 16)
        self.assertEqual(Counter(tool.role for tool in role_tools.TOOLS.values()),
                         {"Student": 4, "Teacher/Professor": 5, "Employee": 3, "Manager": 4})

    def test_tool_inputs_and_document_extraction(self):
        agenda = role_tools.TOOLS["meeting-agenda"]
        with self.assertRaisesRegex(ValueError, "Duration"):
            role_tools.build_prompt(agenda, {"content": "Planning", "attendees": "Team",
                                            "duration": "0"}, None)
        prompt = role_tools.build_prompt(agenda, {"content": "Planning", "attendees": "Team",
                                                 "duration": "20"}, None)
        self.assertIn("Attendees: Team", prompt)
        self.assertIn("Duration in minutes: 20", prompt)
        self.assertEqual(role_tools.document_text("notes.txt", BytesIO(b"Fixture text")), "Fixture text")
        for extension in ("pdf", "docx"):
            stream, _ = role_tools.export_result("Fixture", "Extractable source", extension)
            self.assertIn("Extractable source", role_tools.document_text(f"test.{extension}", stream))
        root = Path(__file__).resolve().parents[1]
        with (root / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            self.assertIn("TriSense AI", role_tools.document_text("defense.pptx", file))
        broken = BytesIO(b"not a document")
        with self.assertRaises(ValueError):
            role_tools.document_text("broken.docx", broken)

    def test_missing_configuration_and_invalid_provider_result_fail_visibly(self):
        spec = role_tools.TOOLS["flashcards"]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "TRISENSE_GEMINI_MODEL": ""}):
            with self.assertRaisesRegex(role_tools.ProviderUnavailable, "not configured"):
                role_tools.generate("source", spec)
        with (patch.dict(os.environ, {"GEMINI_API_KEY": "test-only", "TRISENSE_GEMINI_MODEL": "fixture"}),
              patch("google.genai.Client") as client):
            provider = client.return_value.__enter__.return_value
            provider.models.generate_content.return_value.text = '{"invalid": true}'
            with self.assertRaisesRegex(role_tools.ProviderUnavailable, "invalid question list"):
                role_tools.generate("source", spec)
            provider.models.generate_content.return_value.text = '[{"question":"Q?","answer":"A"}]'
            self.assertEqual(role_tools.generate("source", spec), [{"question": "Q?", "answer": "A"}])
