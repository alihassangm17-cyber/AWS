"""Optional AI-assisted extraction behind a provider interface.

The application works without any key. AI output is only ever a DRAFT proposal: rows are tagged
provenance AI_DRAFT, answers that cannot be found in the source are removed, and a human must
approve and publish through the normal review workflow."""
import json
import re
import urllib.request

from django.conf import settings

from .extractors import Unsupported

PROMPT = (
    "You extract examination questions from teaching material into JSON. Return ONLY a JSON array. Each item has keys: "
    "question_content, question_type (one of mcq, true_false, short, long, comprehension, grammar, fill_blank, vocabulary, "
    "synonym_antonym, sentence_correction, sentence_transformation, parts_of_speech, tenses, active_passive, direct_indirect, "
    "translation, essay, paragraph, letter, application, summary), option_a..option_d, correct_option (a-d), answer, "
    "solution, difficulty (EASY|MEDIUM|HARD), marks, suggested_chapter, suggested_topic. RULES: copy question text faithfully; "
    "set answer/correct_option/solution to null unless the source text itself states it; never invent answers.")


class AIProvider:
    name = "none"

    def extract(self, text: str) -> list:
        raise NotImplementedError


class OpenAICompatibleProvider(AIProvider):
    name = "openai_compatible"

    def __init__(self, base_url, api_key, model):
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model

    def extract(self, text):
        body = json.dumps({"model": self.model, "temperature": 0,
                           "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": text[:60000]}]}).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"})
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 (operator-configured endpoint)
            payload = json.loads(resp.read())
        content = payload["choices"][0]["message"]["content"]
        m = re.search(r"\[.*\]", content, re.S)
        return json.loads(m.group(0)) if m else []


def get_provider():
    if settings.AI_PROVIDER == "openai_compatible" and settings.AI_API_KEY and settings.AI_MODEL:
        return OpenAICompatibleProvider(settings.AI_BASE_URL, settings.AI_API_KEY, settings.AI_MODEL)
    return None


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(s or "").lower())).strip()


def verify_against_source(rows, source_text):
    """Strip any answer the AI produced that the source does not actually contain."""
    src = _norm(source_text)
    for r in rows:
        r["_ai"] = True
        warnings = []
        co = (r.get("correct_option") or "").strip().lower()
        if co:
            if not re.search(rf"(ans(wer)?|key|correct)\W{{0,4}}\(?{re.escape(co)}\)?\b", source_text, re.I):
                r["correct_option"] = ""
                warnings.append("AI proposed a correct option that the source does not state; cleared.")
        for f in ("answer", "solution"):
            v = r.get(f)
            if v and _norm(v) not in src:
                r[f] = ""
                warnings.append(f"AI proposed a {f} that does not appear in the source; cleared.")
        if warnings:
            r["_ai_warnings"] = warnings
    return rows


def ai_extract(text, provider=None):
    provider = provider or get_provider()
    if provider is None:
        raise Unsupported("AI assistance is not configured on this server (set AI_PROVIDER, AI_API_KEY and AI_MODEL).")
    try:
        items = provider.extract(text)
    except Exception as exc:
        raise Unsupported(f"The AI provider request failed: {exc}")
    rows = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not str(it.get("question_content", "")).strip():
            continue
        row = {k: ("" if v is None else str(v)) for k, v in it.items() if isinstance(v, (str, int, float)) or v is None}
        if row.get("suggested_chapter") and not row.get("chapter"):
            row["chapter"] = row["suggested_chapter"]
            row["_suggested_chapter"] = True
        if row.get("suggested_topic") and not row.get("topic"):
            row["topic"] = row["suggested_topic"]
        rows.append(row)
    return verify_against_source(rows, text)
