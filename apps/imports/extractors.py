"""Text extraction from DOCX / text PDFs and heuristic question segmentation.
Output rows use the same canonical fields as the spreadsheet importer and are ALWAYS drafts."""
import io
import re
import zipfile
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Unsupported(Exception):
    """Raised for inputs we refuse to guess at (e.g. scanned PDFs)."""


def docx_lines(data: bytes):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        if "word/document.xml" not in z.namelist():
            raise Unsupported("This is not a valid Word (.docx) document.")
        if z.getinfo("word/document.xml").file_size > 50 * 1024 * 1024:
            raise Unsupported("Document is too large.")
        root = ET.fromstring(z.read("word/document.xml"))
    except zipfile.BadZipFile:
        raise Unsupported("This is not a valid Word (.docx) document.")
    lines = []
    for p in root.iter(W + "p"):
        text = "".join((t.text or "") if t.tag == W + "t" else ("\t" if t.tag == W + "tab" else ("\n" if t.tag == W + "br" else ""))
                       for t in p.iter())
        for ln in text.split("\n"):
            lines.append(ln.strip())
    return lines


def pdf_lines(data: bytes):
    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise Unsupported("PDF extraction requires PyMuPDF, which is not installed on this server.")
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise Unsupported("This file could not be read as a PDF.")
    lines, chars = [], 0
    for pno, page in enumerate(doc, 1):
        text = page.get_text("text") or ""
        chars += len(text.strip())
        lines.append(f"\x0cPAGE {pno}")
        lines.extend(l.strip() for l in text.splitlines())
    if doc.page_count == 0 or chars / max(doc.page_count, 1) < 40:
        raise Unsupported("This PDF has little or no selectable text. It looks scanned and needs OCR, which is not supported. "
                          "Nothing was imported.")
    return lines


_Q = re.compile(r"^\s*(?:Q(?:uestion)?\.?\s*)?(\d{1,3})\s*[\.\):]\s*(.+)$", re.I)
_OPT = re.compile(r"^\s*\(?([A-Fa-f])[\.\)]\s*(.+)$")
_OPT_INLINE = re.compile(r"\(([A-Fa-f])\)\s*([^()]+?)(?=\s*\([A-Fa-f]\)|$)")
_ANS = re.compile(r"^\s*(?:ans(?:wer)?|key|correct)\s*[:\-]?\s*\(?([A-Fa-f])\)?\b\s*(.*)$", re.I)
_ANS_TEXT = re.compile(r"^\s*(?:ans(?:wer)?|solution)\s*[:\-]\s*(.+)$", re.I)
_PASSAGE = re.compile(r"^\s*(passage|read the (?:following )?(?:passage|text)|comprehension)\b", re.I)
_SECTION = re.compile(r"^\s*(?:section|part)\s+[A-Z0-9]+\b", re.I)


def segment_questions(lines):
    """Heuristic segmentation. Returns rows (dicts with canonical field names + _page)."""
    rows, cur, page = [], None, None
    passage, passage_title, in_passage = [], "", False
    passage_active = ""

    def flush():
        nonlocal cur
        if cur:
            cur["question_content"] = "\n".join(cur.pop("_text")).strip()
            if any(cur.get(f"option_{c}") for c in "ab"):
                cur["question_type"] = cur.get("question_type") or "mcq"
            rows.append(cur)
        cur = None

    for raw in lines:
        if raw.startswith("\x0cPAGE"):
            page = int(raw.split()[-1])
            continue
        line = raw.strip()
        if not line:
            continue
        if _SECTION.match(line) and len(line) < 80:
            flush()
            in_passage = False
            continue
        if _PASSAGE.match(line) and len(line) < 120:
            flush()
            in_passage, passage, passage_title = True, [], line
            passage_active = ""
            continue
        m = _Q.match(line)
        if m:
            if in_passage:
                passage_active = "\n".join(passage)
                in_passage = False
            flush()
            cur = {"_text": [m.group(2)], "_page": page, "source": f"page {page}" if page else "", "passage_text": passage_active,
                   "passage_title": passage_title if passage_active else ""}
            continue
        if in_passage:
            passage.append(line)
            continue
        if cur is None:
            continue
        inline = _OPT_INLINE.findall(line)
        if len(inline) >= 2:
            for letter, text in inline:
                cur[f"option_{letter.lower()}"] = text.strip()
            continue
        ma = _ANS.match(line)
        if ma and (ma.group(1).lower() in "abcdef"):
            cur["correct_option"] = ma.group(1).lower()
            if ma.group(2).strip():
                cur["solution"] = ma.group(2).strip()
            continue
        mt = _ANS_TEXT.match(line)
        if mt:
            cur["answer"] = mt.group(1).strip()
            continue
        mo = _OPT.match(line)
        if mo and (cur.get("option_a") or mo.group(1).lower() == "a"):
            cur[f"option_{mo.group(1).lower()}"] = mo.group(2).strip()
            continue
        cur["_text"].append(line)
    flush()
    return rows
