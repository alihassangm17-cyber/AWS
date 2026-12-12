import csv
import hashlib
import io
import posixpath
import zipfile

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.audit.services import record
from apps.institutions.models import AssetKind
from apps.institutions.services import sniff_image
from apps.question_bank import richtext
from apps.question_bank.models import Passage, Provenance, Question, SourceDocument
from apps.question_bank.services import create_question, private_bank

from . import ai, extractors, validators, xlsx_io
from .models import BatchStatus, QuestionImportBatch, QuestionImportIssue

SPREADSHEET = (".xlsx", ".csv")
MAX_ROWS = 5000


def template_rows():
    example = ["ENG9-001", "Class 9", "English", "1", "Grammar", "mcq", "Choose the correct form: She ___ to school every day.",
               "EASY", "1", "", "'Goes' agrees with the singular subject 'She'.", "EN", "Demo content (replace)", "ORIGINAL",
               "go", "goes", "going", "gone", "b"]
    return [validators.REQUIRED_HEADERS, example]


def template_xlsx():
    return xlsx_io.write_xlsx(template_rows())


def template_csv():
    buf = io.StringIO()
    csv.writer(buf).writerows(template_rows())
    return buf.getvalue().encode("utf-8-sig")


def _rows_from_table(table):
    if not table:
        raise ValidationError("The file is empty.")
    headers = [str(h).strip() for h in table[0]]
    if not any(headers):
        raise ValidationError("The first row must contain column headers.")
    rows = []
    for i, r in enumerate(table[1:], 2):
        if not any(str(c).strip() for c in r):
            continue
        row = {h: (str(r[j]).strip() if j < len(r) else "") for j, h in enumerate(headers) if h}
        row["_row_number"] = i
        rows.append(row)
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"Too many rows (limit {MAX_ROWS}). Split the file.")
    return [h for h in headers if h], rows


def _read_csv(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValidationError("Could not decode the CSV file (use UTF-8).")
    return list(csv.reader(io.StringIO(text)))


def _store_zip_media(institution, user, z, names):
    from apps.institutions.services import store_image_asset
    from django.core.files.uploadedfile import SimpleUploadedFile

    media = {}
    for n in names:
        data = z.read(n)
        if not sniff_image(data):
            continue
        f = SimpleUploadedFile(posixpath.basename(n), data)
        media[posixpath.basename(n)] = str(store_image_asset(institution=institution, uploaded_file=f, kind=AssetKind.QUESTION_IMAGE, user=user).pk)
    return media


@transaction.atomic
def ingest_upload(*, institution, user, uploaded_file, defaults, use_ai=False):
    """Step 1-2: store provenance record, read the file, stage rows. Never creates questions."""
    name = uploaded_file.name
    ext = posixpath.splitext(name.lower())[1]
    if ext not in (".xlsx", ".csv", ".docx", ".pdf", ".zip", ".txt"):
        raise ValidationError("Unsupported file type. Upload .xlsx, .csv, .docx, .pdf (text-based) or a .zip package.")
    from django.conf import settings
    if uploaded_file.size > settings.MAX_IMPORT_UPLOAD_BYTES:
        raise ValidationError("File is too large.")
    data = uploaded_file.read()
    src = SourceDocument.objects.create(
        institution=institution, title=name[:250], kind=SourceDocument.Kind.UPLOAD, original_filename=name[:255],
        file_sha256=hashlib.sha256(data).hexdigest(), rights_status=defaults.get("rights_status") or "UNKNOWN", created_by=user)
    batch = QuestionImportBatch(institution=institution, source=src, filename=name[:255], file_kind=ext.lstrip("."),
                                defaults=defaults, created_by=user)
    try:
        kind = ext
        media = {}
        if ext == ".zip":
            try:
                z = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                raise ValidationError("Not a valid ZIP file.")
            if sum(i.file_size for i in z.infolist()) > 300 * 1024 * 1024 or len(z.infolist()) > 2000:
                raise ValidationError("ZIP package is too large.")
            names = [n for n in z.namelist() if not n.endswith("/") and ".." not in n and not n.startswith("/")]
            sheets = [n for n in names if n.lower().endswith(SPREADSHEET)]
            if len(sheets) != 1:
                raise ValidationError("The ZIP must contain exactly one spreadsheet (.xlsx or .csv) plus its images.")
            media = _store_zip_media(institution, user, z, names)
            data, kind = z.read(sheets[0]), posixpath.splitext(sheets[0].lower())[1]
        if kind in SPREADSHEET:
            table = xlsx_io.read_xlsx(data) if kind == ".xlsx" else _read_csv(data)
            headers, rows = _rows_from_table(table)
            batch.mapping = validators.auto_map(headers)
        else:
            if kind == ".docx":
                lines = extractors.docx_lines(data)
            elif kind == ".pdf":
                lines = extractors.pdf_lines(data)
            else:
                lines = [l.strip() for l in data.decode("utf-8", "replace").splitlines()]
            if use_ai:
                rows = ai.ai_extract("\n".join(l for l in lines if not l.startswith("\x0c")))
                batch.defaults = dict(defaults, ai=True)
            else:
                rows = extractors.segment_questions(lines)
            if not rows:
                raise extractors.Unsupported("No questions could be recognised. Check numbering (1. / Q1.) or use the spreadsheet template.")
            for i, r in enumerate(rows, 1):
                r["_row_number"] = i
            headers = sorted({k for r in rows for k in r if not k.startswith("_") and k in validators.CANONICAL})
            batch.mapping = {h: h for h in headers}
        batch.headers, batch.rows, batch.media_map = headers, rows, media
        batch.status = BatchStatus.UPLOADED
    except extractors.Unsupported as exc:
        batch.status, batch.message = BatchStatus.UNSUPPORTED, str(exc)
    except ValidationError as exc:
        batch.status, batch.message = BatchStatus.FAILED, " ".join(exc.messages)
    except (ValueError, KeyError) as exc:
        batch.status, batch.message = BatchStatus.FAILED, str(exc)
    batch.save()
    record(user, "import.uploaded", batch, institution=institution, status=batch.status)
    return batch


def set_mapping(batch, mapping):
    valid = {c: h for c, h in mapping.items() if c in validators.CANONICAL and h in batch.headers}
    batch.mapping = valid
    batch.status = BatchStatus.UPLOADED
    batch.save(update_fields=["mapping", "status"])


@transaction.atomic
def validate_batch(batch):
    """Steps 5-8: resolve academic references, detect missing fields and duplicates."""
    if batch.status in (BatchStatus.UNSUPPORTED, BatchStatus.FAILED, BatchStatus.IMPORTED):
        raise ValidationError("This batch cannot be validated.")
    batch.issues.all().delete()
    seen, codes, issues = {}, set(), []
    for row in batch.rows:
        res, errs, warns = validators.resolve_row(institution=batch.institution, row=row, mapping=batch.mapping, defaults=batch.defaults,
                                                  media_map=batch.media_map, seen_text=seen, batch_codes=codes)
        for w in row.get("_ai_warnings", []):
            warns.append(("answer", w))
        if row.get("_ai") or batch.defaults.get("ai"):
            warns.append(("provenance", "AI-assisted draft: a human must verify every field before publication."))
        row["_v"] = {"status": "error" if errs else ("warning" if warns else "ok"), "dup": bool(res.get("duplicate"))}
        row.setdefault("_include", not errs and not res.get("duplicate"))
        if errs:
            row["_include"] = False
        n = row["_row_number"]
        issues += [QuestionImportIssue(batch=batch, row_number=n, level="ERROR", field=f, message=m) for f, m in errs]
        issues += [QuestionImportIssue(batch=batch, row_number=n, level="WARNING", field=f, message=m) for f, m in warns]
    QuestionImportIssue.objects.bulk_create(issues)
    batch.status = BatchStatus.VALIDATED
    batch.save()
    return batch


def correct_row(batch, row_number, values, include=None):
    """Step 9: apply teacher corrections to a staged row; caller re-validates."""
    for row in batch.rows:
        if row["_row_number"] == row_number:
            for canon, v in values.items():
                if canon not in validators.CANONICAL:
                    continue
                key = batch.mapping.get(canon)
                if key is None:
                    key = canon
                    batch.mapping[canon] = canon
                    if canon not in batch.headers:
                        batch.headers.append(canon)
                row[key] = str(v).strip()
            if include is not None:
                row["_include"] = include
            row.pop("_include", None) if include is None else None
            batch.save()
            return
    raise ValidationError("Row not found.")


def set_inclusion(batch, included_rows):
    inc = set(included_rows)
    for row in batch.rows:
        row["_include"] = row["_row_number"] in inc and row.get("_v", {}).get("status") != "error"
    batch.save(update_fields=["rows"])


def commit_batch(batch, user):
    """Step 10: create DRAFT questions from included, error-free rows. Nothing is ever published here."""
    if batch.status != BatchStatus.VALIDATED:
        raise ValidationError("Validate the batch before importing.")
    inst = batch.institution
    bank = private_bank(inst)
    created, failed = 0, []
    seen, codes = {}, set()
    for row in batch.rows:
        if not row.get("_include") or row.get("_v", {}).get("status") == "error":
            continue
        res, errs, _ = validators.resolve_row(institution=inst, row=row, mapping=batch.mapping, defaults=batch.defaults,
                                              media_map=batch.media_map, seen_text=seen, batch_codes=codes)
        if errs:
            failed.append((row["_row_number"], errs[0][1]))
            continue
        passage = None
        if res["passage_text"]:
            doc = richtext.from_plain(res["passage_text"])
            title = (res["passage_title"] or res["passage_text"][:40])[:200]
            passage = next((p for p in Passage.objects.filter(bank=bank, title=title) if p.content == doc), None) or Passage.objects.create(
                bank=bank, title=title, content=doc, curriculum_subject=res["curriculum_subject"], chapter=res["chapter"], created_by=user)
        ai_row = bool(row.get("_ai") or batch.defaults.get("ai"))
        prov = Provenance.AI_DRAFT if ai_row else (Provenance.EXTRACTED if batch.file_kind in ("docx", "pdf", "txt") else
                                                   batch.defaults.get("provenance") or Provenance.INSTITUTION_UPLOADED)
        try:
            with transaction.atomic():
                create_question(user=user, institution=inst, qtype=res["qtype"], payload=res["payload"], chapter=res["chapter"],
                                topic=res["topic"], difficulty=res["difficulty"], language=res["language"], provenance=prov,
                                rights_status=res["rights_status"], source=batch.source,
                                source_note=res["source"] or (f"page {row['_page']}" if row.get("_page") else ""),
                                passage=passage, code=res["code"], bank=bank)
            created += 1
        except ValidationError as exc:
            failed.append((row["_row_number"], " ".join(exc.messages)))
    batch.imported_count = created
    batch.status = BatchStatus.IMPORTED
    batch.message = f"{created} question(s) imported as drafts." + (f" {len(failed)} row(s) failed." if failed else "")
    batch.save()
    for n, msg in failed:
        QuestionImportIssue.objects.create(batch=batch, row_number=n, level="ERROR", message=msg[:300])
    record(user, "import.committed", batch, institution=inst, created=created, failed=len(failed))
    return created, failed
