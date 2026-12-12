# Project requirements: Institution Test Generator V1 (English)

Source: the master development prompt. This file records scope and the status of each requirement as built.
"Tested" means covered by an automated test that was executed.

## Scope
Multi-institution examination-paper platform for Pakistani academies/schools. **V1 enables English only**; the academic model is
database-driven so other subjects are added in the admin site without code changes. No student management, results or analytics.

## Status

| # | Requirement | Status |
|---|---|---|
| 5 | Auth, 5 roles, institution isolation | Built, tested (`test_security`) |
| 6 | Database-driven academic hierarchy, English enabled only | Built (admin-managed), tested via seeding/imports |
| 7 | Question bank: ownership, statuses, versions, 21 types, passages, sub-questions, rich text | Built, tested |
| 8 | Bulk import XLSX/CSV/ZIP/DOCX/text-PDF, preview, mapping, validation, duplicates, correction, drafts only; AI behind provider interface | Built, tested (PDF with mocked PyMuPDF; AI with a fake provider; no live AI call made) |
| 9 | Wizard (7 steps), blueprints, constraint generator, diagnostics, seeds, validation report | Built, tested (local solver); CP-SAT path written but not executed |
| 10 | Paper editor: edit/remove/add/replace/duplicate/reorder (drag-drop)/marks/undo/redo/autosave/history/finalize/revision | Built, tested server-side; drag-and-drop and HTMX interactions not browser-tested |
| 11 | Paper Design Studio, 3 templates, header/footer/watermark/logo, live preview using the PDF templates | Built, tested server-side; visual check by screenshot only |
| 12-14 | Marks display, subquestions, 4 PDFs, rubrics | Built, tested (real PDFs rendered and text-checked) |
| 17 | Data model, UUIDs, Decimal marks, JSON snapshots, constraints | Built; migrations generated and applied on SQLite |
| 19 | Security controls | Built; see `ARCHITECTURE.md`; no external security review |
| 20 | Automated tests | 118 tests in `tests/` (all passing on SQLite in the build sandbox) |
| 21 | Demo dataset + seed command | `seed_demo` (clearly labelled DEMO CONTENT, fake board) |

## Known limitations / not verified
* Not run on PostgreSQL; CP-SAT, Playwright, openpyxl, python-docx and PyMuPDF code paths were not executed against the real libraries.
* Marks per section question are uniform (`marks_per_question`); bank questions are matched to a section by exact marks.
* A passage may be used by at most one question per paper.
* No OCR for scanned PDFs (reported as unsupported). No AI marking of student answers.
* "Acceptable answer variations" are written in the answer/explanation fields; there is no separate field.
* Browser behaviour of the rich editor (execCommand based) and drag-and-drop has not been exercised in a real browser.
* The running page header and page numbers use CSS page-margin boxes: they appear in the PDF, not in the in-browser preview.
