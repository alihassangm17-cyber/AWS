# Architecture

Modular Django monolith. Project root = repository root (`manage.py`). The layout below is **canonical**; new work goes inside
existing modules. Changing it requires updating this document.

```
config/                settings (base/development/production), urls, wsgi, asgi
apps/
  accounts/            User (UUID pk, e-mail login), registration, login
  institutions/        Institution, InstitutionMembership (roles), MediaAsset (private images),
                       permissions.py (role -> capability matrix), middleware (active institution)
  academics/           EducationBoard > Curriculum > GradeLevel > CurriculumSubject > Chapter > Topic > LearningOutcome, Subject
                       (database-driven; managed in Django admin). seed commands live here.
  question_bank/       QuestionType, QuestionBank, Question, QuestionVersion, QuestionOption, QuestionPart, QuestionReview,
                       Passage, SourceDocument. richtext.py (sanitised structured text), validation.py (what is a complete question),
                       services.py (create/update/workflow/snapshot/duplicates), selectors.py, seeding.py, fixtures/demo_english.json
  imports/             QuestionImportBatch/Issue, xlsx_io.py, extractors.py (DOCX/PDF), ai.py (provider abstraction),
                       validators.py (row validation), services.py (ingest -> validate -> correct -> commit)
  blueprints/          PaperBlueprint, BlueprintSection, BlueprintRule, services.py (dict <-> model, validation)
  generator/           engine/ (pure Python, no Django): candidates, selection, solver (CP-SAT + local), validator, diagnostics
                       services.py (ORM <-> engine), views.py (7-step wizard)
  papers/              GeneratedPaper/Section/Question, PaperEditEvent. marking.py (ONLY place marks are added up),
                       validation.py (ONE validator for generated and edited papers), services.py (serialise/commit/undo/finalize/revision),
                       editor_services.py (PaperEditingService), views.py (HTMX editor)
  branding/            InstitutionBranding, PaperDesignProfile, design.py (schema + normalisation), Paper Design Studio views
  exports/             PaperExport, rendering.py (HTML context; used by preview AND pdf), pdf_service.py, services.py
  audit/               AuditEvent
templates/  static/  media/ (private; never served directly)  tests/
```

## Key design decisions

* **One paper representation.** `papers.services.serialize()` produces a plain document (sections -> questions with an independent
  snapshot). The generator writes it, the editor mutates it, validation and PDF rendering read it.
* **One marks calculation** (`papers/marking.py`) and **one validator** (`papers/validation.py`), which reuses
  `question_bank.validation.content_problems` and `generator.engine.selection.evaluate_distribution`. The generator verifies its own
  output with `engine.validator` and refuses to build an invalid paper.
* **Immutable history.** Questions are versioned (`QuestionVersion`); papers copy the version into `GeneratedPaperQuestion.snapshot`,
  so later bank edits never alter a paper. Finalisation freezes content, design and institution identity and stores a SHA-256.
  Editing a finalised paper creates a new draft revision (same `lineage`, `revision_number + 1`).
* **Undo/redo / revision history.** Every edit goes through `services.commit`, which stores the full document after the action in
  `PaperEditEvent` (seq 0 = initial) and moves `history_pointer`. A new edit discards the redo branch.
* **Section counts follow the teacher.** Add/remove/move updates the section's displayed count. Whether a section is optional comes from
  the blueprint. The hard requirement that survives manual edits is *attemptable marks == required total* (plus hard chapter/difficulty
  rules); the teacher can deliberately adopt the paper as the new blueprint ("Update blueprint to match this paper").
* **Optional sections.** Displayed marks = all questions; attemptable marks = the `attempt_count` lowest-marked questions (uniform marks recommended; a warning is raised otherwise).
* **Generator model.** Candidate = published/approved, institution-visible question whose type is allowed in the section and whose marks equal
  the section's marks-per-question. Hard constraints: exact counts per section, no question twice, one question per passage, no two questions with identical text,
  hard chapter/difficulty bands. Soft: chapter/difficulty deviation, reuse penalty, seeded noise for variety. Same seed = same paper.
* **Security.** Every institution-owned query is scoped by `request.institution`; private files are served only through authorised views;
  question HTML is parsed into a whitelisted JSON document and escaped on output; uploads are validated by content; CSS strings in print templates are escaped.

## Data model (summary)

| Area | Models |
|---|---|
| Identity | User, Institution, InstitutionMembership(role), MediaAsset |
| Academic | EducationBoard, Curriculum, GradeLevel, Subject, CurriculumSubject, Chapter, Topic, LearningOutcome |
| Bank | QuestionType, QuestionBank(institution null = platform shared), Question, QuestionVersion, QuestionOption, QuestionPart, QuestionReview, Passage, SourceDocument |
| Import | QuestionImportBatch, QuestionImportIssue |
| Blueprint | PaperBlueprint, BlueprintSection, BlueprintRule |
| Paper | GeneratedPaper, GeneratedPaperSection, GeneratedPaperQuestion, PaperEditEvent |
| Design / export / audit | InstitutionBranding, PaperDesignProfile, PaperExport, AuditEvent |

UUID primary keys, `Decimal` marks, `JSONField` for rich text/snapshots (JSONB on PostgreSQL), unique constraints and check constraints
(positive marks, attempt <= displayed), indexes on institution/status/chapter lookups.

## Roles

Owner, Administrator, Teacher, Reviewer (+ platform admin flag). See `apps/institutions/permissions.py` for the capability matrix.

## Documented deviations from the original brief

| Brief | Implemented | Why |
|---|---|---|
| Tailwind CSS | Hand-written CSS design system (`static/css/app.css`) | No npm access while building; avoids a build step. Tailwind can be added later without touching templates' structure. |
| Tiptap | `static/js/richeditor.js` (contenteditable toolbar) emitting HTML that the server converts to Tiptap/ProseMirror-style JSON with a strict whitelist | Tiptap bundle not available offline. The stored format is Tiptap-compatible JSON, so Tiptap can replace the widget later. |
| OR-Tools CP-SAT | CP-SAT model implemented in `solver.py` and used automatically when `ortools` is installed; a deterministic local-search solver is the fallback | `ortools` could not be installed in the build sandbox. **The CP-SAT branch has not been executed**; the local solver is what the tests exercise. |
| Playwright | Used when installed; otherwise a Chromium/`chrome-headless-shell` binary is driven directly (`CHROMIUM_PATH`) | Only the Chromium path was executed and tested. |
| OpenPyXL / python-docx / PyMuPDF | Used when installed (openpyxl); built-in zip/XML readers handle XLSX and DOCX; PDF needs PyMuPDF | PDF extraction is tested with a mocked PyMuPDF only. |
| PostgreSQL | Target database (default `DATABASE_URL`); production settings refuse anything else | PostgreSQL was not available in the build sandbox, so the suite ran on SQLite. Migrations use no PostgreSQL-only features but have not been run on PostgreSQL. |
