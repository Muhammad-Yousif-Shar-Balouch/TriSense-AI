"""SRS Table 3 role tools. Only authored text is passed to the provider."""

import json
import os
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape


@dataclass(frozen=True)
class Tool:
    role: str
    name: str
    input_label: str
    instruction: str
    source: str = "either"
    options: tuple = ()
    interactive: str = ""


TOOLS = {
    "study-assistant": Tool("Student", "AI Study Assistant", "Question or topic", "Explain the topic or answer the question with a worked example."),
    "study-notes": Tool("Student", "AI Study Notes", "Source text", "Make concise study notes with key ideas and definitions."),
    "student-quiz": Tool("Student", "Quiz Generator", "Topic", "Write a practice quiz.", options=(("count", "Number of questions", "number"),), interactive="quiz"),
    "flashcards": Tool("Student", "Flashcards", "Topic", "Create concise question-and-answer flashcards, one concept per card.", interactive="flashcards"),
    "lecture-notes": Tool("Teacher/Professor", "AI Lecture Notes Generator", "Topic", "Write structured lecture notes with learning objectives, explanations, and examples."),
    "teacher-quiz": Tool("Teacher/Professor", "AI Quiz and Test Generator", "Topic", "Write a quiz or test in the chosen format followed by a separate answer key.", options=(("count", "Number of questions", "number"), ("kind", "Question type", "text"))),
    "lesson-plan": Tool("Teacher/Professor", "Lesson Plan Generator", "Topic", "Plan a lesson with timed activities, learning objectives, and assessment.", "text", (("duration", "Duration in minutes", "number"), ("level", "Level", "text"))),
    "worksheet": Tool("Teacher/Professor", "Worksheet Generator", "Topic", "Create a practice worksheet with directions and progressively harder activities."),
    "question-bank": Tool("Teacher/Professor", "Question Bank Generator", "Topic", "Create a question bank categorized by subtopic and difficulty."),
    "email": Tool("Employee", "AI Email and Message Assistant", "Situation", "Draft an email or message in the chosen tone. Do not invent recipients or commitments.", "text", (("tone", "Tone", "text"),)),
    "document-summary": Tool("Employee", "Document Summarizer", "Document", "Summarize the document with its main points and any explicit decisions.", "file"),
    "daily-summary": Tool("Employee", "Daily Work Summary", "Notes from your day", "Summarize work completed, blockers, and next actions from the notes.", "text"),
    "meeting-agenda": Tool("Manager", "Meeting Agenda Generator", "Meeting purpose", "Create a timed meeting agenda aligned with the purpose and attendees.", "text", (("attendees", "Attendees", "text"), ("duration", "Duration in minutes", "number"))),
    "report": Tool("Manager", "AI Report Generator", "Notes or data", "Write a structured report with findings, supporting data and conclusions. Do not invent figures.", "text"),
    "report-summary": Tool("Manager", "AI Report Summarizer", "Report", "Summarize the report's main findings, figures and conclusions without inventing details.", "file"),
    "meeting-follow-up": Tool("Manager", "Meeting Summary and Follow-Up", "Meeting notes", "Summarize decisions and action items. Include owners and dates only when provided.", "text"),
}
MAX_FILE_BYTES = 50_000_000
MAX_TEXT = 40_000


class ProviderUnavailable(RuntimeError):
    pass


def document_text(name, source):
    from docx import Document
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    suffix = Path(name).suffix.lower()
    if suffix not in {".txt", ".pdf", ".docx", ".pptx"}:
        raise ValueError("Choose a PPTX, PDF, DOCX or TXT file.")
    contents = source.read(MAX_FILE_BYTES + 1)
    if len(contents) > MAX_FILE_BYTES:
        raise ValueError("Choose a file of 50 MB or less.")
    stream = BytesIO(contents)
    parts = []
    try:
        if suffix == ".txt":
            parts.append(contents.decode("utf-8-sig"))
        elif suffix == ".pdf":
            reader = PdfReader(stream)
            if reader.is_encrypted or len(reader.pages) > 300:
                raise ValueError("Choose an unencrypted PDF with at most 300 pages.")
            for page in reader.pages:
                parts.append(page.extract_text() or "")
                if sum(map(len, parts)) > MAX_TEXT:
                    break
        else:
            with zipfile.ZipFile(stream) as package:
                if len(package.infolist()) > 10_000 or sum(x.file_size for x in package.infolist()) > 150_000_000:
                    raise ValueError("The document expands beyond the supported package limit.")
                if suffix == ".pptx":
                    names = [name for name in package.namelist() if
                             name.startswith("ppt/slides/slide") and name.removesuffix(".xml")
                             .removeprefix("ppt/slides/slide").isdigit()]
                    for slide in sorted(names, key=lambda name: int(Path(name).stem[5:])):
                        root = ElementTree.fromstring(package.read(slide))
                        parts.extend(node.text or "" for node in root.iter(
                            "{http://schemas.openxmlformats.org/drawingml/2006/main}t"))
                        if sum(map(len, parts)) > MAX_TEXT:
                            break
                else:
                    document = Document(stream)
                    parts.extend(p.text for p in document.paragraphs)
                    for table in document.tables:
                        parts.extend(cell.text for row in table.rows for cell in row.cells)
    except (zipfile.BadZipFile, UnicodeError, ElementTree.ParseError, PdfReadError,
            KeyError, RuntimeError, NotImplementedError) as error:
        raise ValueError("The document is unreadable or damaged.") from error
    text = "\n".join(parts).strip()
    if not text:
        raise ValueError("No selectable text was found in the document.")
    return text


def build_prompt(tool, form, upload, library_file=None):
    content = form.get("content", "").strip()
    if upload and upload.filename or library_file:
        if tool.source == "text" or content or (upload and upload.filename and library_file):
            raise ValueError("Supply exactly one source allowed for this tool.")
        if library_file:
            name, path = library_file
            with path.open("rb") as stream:
                content = document_text(name, stream)
        else:
            content = document_text(upload.filename, upload.stream)
    elif tool.source == "file":
        raise ValueError("Choose a document for this tool.")
    if not content or len(content) > MAX_TEXT:
        raise ValueError(f"Supply between 1 and {MAX_TEXT:,} characters of source text.")
    options = []
    for key, label, widget in tool.options:
        value = form.get(key, "").strip()
        if widget == "number":
            limit = 50 if key == "count" else 480
            if not value.isascii() or not value.isdecimal() or len(value) > 3 or not 1 <= int(value) <= limit:
                raise ValueError(f"{label} must be between 1 and {limit}.")
        elif not 1 <= len(value) <= 200:
            raise ValueError(f"Enter {label.lower()} using 1 to 200 characters.")
        options.append(f"{label}: {value}")
    instruction = tool.instruction
    if tool.interactive:
        instruction += ' Return only a JSON array of objects with string keys "question" and "answer".'
    return "\n".join([instruction, *options, "Source text:", content])


def generate(prompt, tool):
    import httpx
    from google import genai
    from google.genai import errors, types

    key = os.environ.get("GEMINI_API_KEY")
    model = os.environ.get("TRISENSE_GEMINI_MODEL")
    if not key or not model:
        raise ProviderUnavailable("Gemini is not configured. The deployer must set the key and model.")
    try:
        with genai.Client(api_key=key, http_options=types.HttpOptions(timeout=30_000)) as client:
            response = client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(
                    max_output_tokens=4096,
                    response_mime_type="application/json" if tool.interactive else "text/plain",
                ),
            )
    except errors.APIError as error:
        if error.code == 429:
            raise ProviderUnavailable("Gemini usage limit reached. Try again later.") from error
        raise ProviderUnavailable("Gemini could not generate a result. Check the deployment and retry.") from error
    except (httpx.HTTPError, OSError, ValueError) as error:
        raise ProviderUnavailable("Gemini is unavailable. Check the connection and retry.") from error
    text = "".join(character for character in (response.text or "") if character.isprintable() or character in "\t\r\n").strip()
    if not text or len(text) > MAX_TEXT:
        raise ProviderUnavailable("Gemini did not return a usable result.")
    if tool.interactive:
        try:
            items = json.loads(text)
            if not isinstance(items, list) or not 1 <= len(items) <= 50 or any(
                    not isinstance(item, dict) or not all(isinstance(item.get(key), str)
                    and item[key].strip() for key in ("question", "answer")) for item in items):
                raise ValueError("Invalid question list.")
            return items
        except ValueError as error:
            raise ProviderUnavailable("Gemini returned an invalid question list. Generate again.") from error
    return text


NOTICE = "AI-generated content may contain errors. Please review it before use."


def plain_result(result):
    if isinstance(result, list):
        return "\n\n".join(f"Question: {row['question']}\nAnswer: {row['answer']}" for row in result)
    return result


def export_result(name, result, extension):
    text = plain_result(result)
    if extension == "txt":
        return BytesIO(f"{name}\n\n{NOTICE}\n\n{text}".encode("utf-8")), "text/plain; charset=utf-8"
    output = BytesIO()
    if extension == "docx":
        from docx import Document

        document = Document()
        document.add_heading(name, 1)
        document.add_paragraph(NOTICE)
        document.add_paragraph(text)
        document.save(output)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif extension == "pdf":
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        font = "TriSenseExport"
        if font not in pdfmetrics.getRegisteredFontNames():
            windows_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "seguisym.ttf"
            pdfmetrics.registerFont(TTFont(font, str(windows_font) if windows_font.is_file() else "Vera.ttf"))
        style = ParagraphStyle("ExportBody", fontName=font)
        story = []
        for paragraph in (name, NOTICE, *text.splitlines()):
            story.extend([Paragraph(escape(paragraph), style), Spacer(1, 8)])
        SimpleDocTemplate(output).build(story)
        media = "application/pdf"
    else:
        raise ValueError("Unsupported export format.")
    output.seek(0)
    return output, media
