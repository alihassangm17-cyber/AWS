"""Row-level validation for staged import rows (pure of file formats)."""
import re
from decimal import Decimal, InvalidOperation

from apps.academics.models import Chapter, Topic
from apps.academics.services import enabled_offerings
from apps.question_bank import richtext
from apps.question_bank.models import Difficulty, Language, QuestionType, RightsStatus
from apps.question_bank.services import find_duplicates, payload_problems, search_text_for

OPTION_FIELDS = [f"option_{c}" for c in "abcdef"]
PART_FIELDS = [f"part{i}_{k}" for i in range(1, 6) for k in ("text", "marks", "answer")]
CANONICAL = ["question_code", "class", "subject", "chapter", "topic", "question_type", "question_content", "difficulty", "marks",
             "answer", "solution", "language", "source", "rights_status", *OPTION_FIELDS, "correct_option", "image",
             "passage_title", "passage_text", *PART_FIELDS]
REQUIRED_HEADERS = ["question_code", "class", "subject", "chapter", "topic", "question_type", "question_content", "difficulty",
                    "marks", "answer", "solution", "language", "source", "rights_status", *OPTION_FIELDS[:4], "correct_option"]

ALIASES = {
    "question code": "question_code", "code": "question_code", "q code": "question_code", "qcode": "question_code", "id": "question_code",
    "class": "class", "grade": "class", "subject": "subject", "chapter": "chapter", "unit": "chapter", "topic": "topic",
    "question type": "question_type", "type": "question_type", "qtype": "question_type",
    "question": "question_content", "question content": "question_content", "question text": "question_content", "text": "question_content",
    "difficulty": "difficulty", "level": "difficulty", "marks": "marks", "mark": "marks", "answer": "answer", "solution": "solution",
    "explanation": "solution", "language": "language", "source": "source", "rights status": "rights_status", "rights": "rights_status",
    "correct option": "correct_option", "correct": "correct_option", "correct answer": "correct_option", "image": "image",
    "passage title": "passage_title", "passage": "passage_text", "passage text": "passage_text",
    **{f"option {c}": f"option_{c}" for c in "abcdef"}, **{f"option_{c}": f"option_{c}" for c in "abcdef"},
    **{f"part {i} {k}": f"part{i}_{k}" for i in range(1, 6) for k in ("text", "marks", "answer")},
    **{f"part{i}_{k}": f"part{i}_{k}" for i in range(1, 6) for k in ("text", "marks", "answer")},
}


def norm_header(h):
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", str(h or "").strip().lower()))


def auto_map(headers):
    mapping = {}
    for h in headers:
        canon = ALIASES.get(norm_header(h))
        if canon and canon not in mapping:
            mapping[canon] = h
    return mapping


def get(row, mapping, canon):
    key = mapping.get(canon)
    return str(row.get(key, "")).strip() if key is not None else ""


def _num(text):
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else None


def resolve_row(*, institution, row, mapping, defaults, media_map, seen_text, batch_codes):
    """Return (resolved, errors, warnings). `resolved` is what commit() needs."""
    errors, warnings = [], []
    g = lambda c: get(row, mapping, c)  # noqa: E731
    res = {}

    # ---- academic references
    offerings = enabled_offerings()
    default_cs = defaults.get("curriculum_subject")
    if default_cs:
        base = offerings.filter(pk=default_cs).first()
        if base:
            offerings = offerings.filter(grade__curriculum=base.grade.curriculum)
    cls, subj = g("class"), g("subject")
    off = None
    if default_cs and not cls and not subj:
        off = offerings.filter(pk=default_cs).first()
    else:
        qs = offerings
        if subj:
            qs = qs.filter(subject__name__iexact=subj) | qs.filter(subject__code__iexact=subj)
        elif default_cs:
            b = enabled_offerings().filter(pk=default_cs).first()
            qs = qs.filter(subject=b.subject) if b else qs
        if cls:
            n = _num(cls)
            qs = [o for o in qs if o.grade.name.lower() == cls.lower() or (n is not None and o.grade.level == n)]
        else:
            qs = list(qs)
        qs = list(qs)
        if len(qs) == 1:
            off = qs[0]
        elif len(qs) > 1:
            errors.append(("class", f"Class '{cls}' / subject '{subj}' matches more than one curriculum; choose a default class and subject for the batch."))
        else:
            errors.append(("class", f"Unknown class/subject '{cls}' / '{subj}' (only enabled subjects are importable; V1 is English)."))
    chapter = topic = None
    if off:
        res["curriculum_subject"] = off
        ch = g("chapter")
        if not ch:
            errors.append(("chapter", "Chapter is missing."))
        else:
            chapters = Chapter.objects.filter(curriculum_subject=off)
            n = _num(ch)
            chapter = next((c for c in chapters if c.title.lower() == ch.lower()), None) or (
                next((c for c in chapters if n is not None and c.number == n), None))
            if not chapter:
                errors.append(("chapter", f"Chapter '{ch}' does not exist for {off.grade.name} {off.subject.name}."))
        tp = g("topic")
        if tp and chapter:
            topic = Topic.objects.filter(chapter=chapter, name__iexact=tp).first()
            if not topic:
                errors.append(("topic", f"Topic '{tp}' does not exist in chapter {chapter.number}."))
    res["chapter"], res["topic"] = chapter, topic

    # ---- type
    qt_raw = g("question_type")
    qtype = None
    if qt_raw:
        qtype = QuestionType.objects.filter(is_active=True, code__iexact=qt_raw.replace(" ", "_")).first() or \
            QuestionType.objects.filter(is_active=True, name__iexact=qt_raw).first()
        if not qtype:
            errors.append(("question_type", f"Unknown question type '{qt_raw}'."))
    else:
        errors.append(("question_type", "Question type is missing."))
    res["qtype"] = qtype

    # ---- scalar fields
    diff = g("difficulty").upper()
    if not diff:
        warnings.append(("difficulty", "Difficulty missing; defaulting to Medium."))
        diff = "MEDIUM"
    elif diff not in Difficulty.values:
        errors.append(("difficulty", f"Difficulty must be Easy, Medium or Hard (got '{g('difficulty')}')."))
    res["difficulty"] = diff
    lang = g("language").upper()
    lang = {"ENGLISH": "EN", "URDU": "UR", "": "EN"}.get(lang, lang)
    if lang not in Language.values:
        errors.append(("language", f"Unsupported language '{g('language')}'."))
    res["language"] = lang
    rights = g("rights_status").upper().replace(" ", "_")
    if not rights:
        rights = defaults.get("rights_status") or "UNKNOWN"
        if rights == "UNKNOWN":
            warnings.append(("rights_status", "Rights status is unknown; confirm reuse permission before publishing."))
    elif rights not in RightsStatus.values:
        errors.append(("rights_status", f"Invalid rights status '{g('rights_status')}'."))
    res["rights_status"] = rights
    res["source"], res["code"] = g("source"), g("question_code")
    if res["code"]:
        if res["code"] in batch_codes:
            errors.append(("question_code", f"Question code {res['code']} is repeated in this file."))
        batch_codes.add(res["code"])

    # ---- content
    content_text = g("question_content")
    if not content_text:
        errors.append(("question_content", "Question content is missing."))
    content = richtext.from_plain(content_text)
    img = g("image")
    if img:
        aid = media_map.get(img.split("/")[-1])
        if aid:
            content["content"].append({"type": "paragraph", "content": [{"type": "image", "attrs": {"asset_id": aid, "alt": ""}}]})
        else:
            errors.append(("image", f"Image '{img}' was not found in the uploaded ZIP package."))
    payload = {"content": content, "answer": None, "explanation": None, "options": [], "parts": [], "rubric": []}
    if g("solution"):
        payload["explanation"] = richtext.from_plain(g("solution"))
    ans = g("answer")
    if qtype:
        # marks
        m_raw = g("marks")
        try:
            marks = Decimal(m_raw) if m_raw else None
        except InvalidOperation:
            marks = None
            errors.append(("marks", f"Marks '{m_raw}' is not a number."))
        parts = []
        for i in range(1, 6):
            t = g(f"part{i}_text")
            if t:
                try:
                    pm = Decimal(g(f"part{i}_marks"))
                except InvalidOperation:
                    pm = Decimal(0)
                    errors.append((f"part{i}_marks", f"Sub-question {i} needs numeric marks."))
                pa = g(f"part{i}_answer")
                parts.append({"label": chr(96 + i), "content": richtext.from_plain(t), "marks": pm,
                              "answer": richtext.from_plain(pa) if pa else None})
        if parts and not qtype.allows_parts:
            errors.append(("part1_text", f"{qtype.name} does not allow sub-questions."))
        if parts:
            psum = sum((p["marks"] for p in parts), Decimal(0))
            if marks is None:
                marks = psum
            elif marks != psum:
                errors.append(("marks", f"Sub-question marks ({psum}) do not equal question marks ({marks})."))
        if marks is None:
            marks = qtype.default_marks
            warnings.append(("marks", f"Marks missing; using the type default ({qtype.default_marks.normalize()})."))
        elif marks <= 0:
            errors.append(("marks", "Marks must be greater than zero."))
        payload["marks"], payload["parts"] = marks, parts
        if qtype.uses_options:
            letters = [c for c in "abcdef" if g(f"option_{c}")]
            if qtype.code == "true_false" and not letters:
                letters = ["a", "b"]
                row_opts = {"a": "True", "b": "False"}
            else:
                row_opts = {c: g(f"option_{c}") for c in letters}
            correct = g("correct_option").lower().strip("() .")
            if not correct and ans:
                correct = ans.lower().strip("() .")
                if qtype.code == "true_false":
                    correct = {"true": "a", "false": "b", "t": "a", "f": "b"}.get(correct, correct)
            if not correct:
                errors.append(("correct_option", "Correct option is missing; an answer will not be guessed."))
            elif correct not in letters:
                errors.append(("correct_option", f"Correct option '{correct}' is not one of the provided options."))
            payload["options"] = [{"content": richtext.from_plain(row_opts[c]), "is_correct": c == correct} for c in letters]
        else:
            if ans:
                payload["answer"] = richtext.from_plain(ans)
        if not errors:
            for msg in payload_problems(qtype, payload):
                errors.append(("question_content", msg))
        res["payload"] = payload
        # ---- duplicates
        st = search_text_for(content, payload["options"])
        res["search_text"] = st
        if st:
            if st in seen_text:
                warnings.append(("question_content", f"Duplicate of row {seen_text[st]} in this file."))
                res["duplicate"] = True
            else:
                seen_text[st] = row.get("_row_number")
                if off:
                    dups = find_duplicates(institution, off, qtype, st)
                    if dups:
                        warnings.append(("question_content", "Likely duplicate of existing question " + ", ".join(d.code for d in dups) + "."))
                        res["duplicate"] = True
    res["passage_text"], res["passage_title"] = g("passage_text"), g("passage_title")
    return res, errors, warnings
