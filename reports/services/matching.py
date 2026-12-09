"""Deterministic, explainable lost-and-found matching engine."""

from __future__ import annotations

import logging
import re
from decimal import Decimal

from django.db import IntegrityError
from rapidfuzz import fuzz

from reports.models import FraudLevel, Match, Notification, Report
from reports.services.images import calculate_photo_similarity
from reports.services.notifications import create_notification

logger = logging.getLogger(__name__)

WEIGHTS = {
    "category": 20,
    "brand_model": 15,
    "color": 10,
    "description": 30,
    "location": 15,
    "distinctive_features": 10,
}

# Preserve negation words ("not", "without", "no"), numbers, and brand/model tokens.
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "in",
        "on",
        "at",
        "of",
        "to",
        "for",
        "and",
        "or",
        "with",
        "by",
        "from",
        "it",
        "its",
        "my",
        "this",
        "that",
        "near",
        "around",
        "i",
        "lost",
        "found",
    }
)

MULTI_WORD_ALIASES = (
    (re.compile(r"\bnotebook\s+computer\b"), "notebook"),
    (re.compile(r"\bcell\s+phone\b"), "phone"),
    (re.compile(r"\bshoulder\s+bag\b"), "handbag"),
    (re.compile(r"\bschool\s+bag\b"), "backpack"),
    (re.compile(r"\bfinger\s+ring\b"), "ring"),
    (re.compile(r"\bstudent\s+identification\b"), "student id"),
    (re.compile(r"\bdriving\s+license\b"), "driving licence"),
    (re.compile(r"\bdriver\s+license\b"), "driving licence"),
)

SINGLE_WORD_SYNONYMS = {
    "laptop": "notebook",
    "grey": "gray",
    "mobile": "phone",
    "smartphone": "phone",
    "purse": "wallet",
    "jewellery": "jewelry",
    "chain": "necklace",
    "glasses": "eyeglasses",
    "spectacles": "eyeglasses",
    "wristwatch": "watch",
    "trainers": "sneakers",
    "cs": "computer science",
    "dept": "department",
    "lib": "library",
}

PUNCTUATION_RE = re.compile(r"[^\w\s]")


def normalize_text(text: str, remove_stopwords: bool = True) -> str:
    """Normalize text while preserving numbers, brand/model tokens, and negations."""
    if not text:
        return ""

    cleaned = text.lower().strip()
    cleaned = PUNCTUATION_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    for pattern, replacement in MULTI_WORD_ALIASES:
        cleaned = pattern.sub(replacement, cleaned)

    tokens: list[str] = []
    for raw_token in cleaned.split():
        mapped = SINGLE_WORD_SYNONYMS.get(raw_token, raw_token)
        for sub_token in mapped.split():
            if remove_stopwords and sub_token in STOPWORDS:
                continue
            tokens.append(sub_token)

    return " ".join(tokens)


def determine_match_level(score: float) -> str | None:
    """Map numeric similarity score to STRONG, POSSIBLE, REVIEW, or None if below threshold."""
    if score >= 80.0:
        return Match.MatchLevel.STRONG
    if score >= 65.0:
        return Match.MatchLevel.POSSIBLE
    if score >= 55.0:
        return Match.MatchLevel.REVIEW
    return None


def _compute_category_compatibility(lost_report: Report, found_report: Report) -> float | None:
    """
    Verify category compatibility.
    - Predefined categories require exact primary category match (score 100.0).
    - OTHER reports require compatible custom_category (and subcategory when provided).
    """
    if lost_report.category != found_report.category:
        return None

    if lost_report.category != Report.Category.OTHER:
        return 100.0

    norm_lost_custom = normalize_text(lost_report.custom_category, remove_stopwords=True)
    norm_found_custom = normalize_text(found_report.custom_category, remove_stopwords=True)
    if not norm_lost_custom or not norm_found_custom:
        return None

    custom_sim = 0.5 * fuzz.token_set_ratio(norm_lost_custom, norm_found_custom) + 0.5 * fuzz.token_sort_ratio(
        norm_lost_custom, norm_found_custom
    )

    lost_combined = normalize_text(
        f"{lost_report.custom_category} {lost_report.item_subcategory}", remove_stopwords=True
    )
    found_combined = normalize_text(
        f"{found_report.custom_category} {found_report.item_subcategory}", remove_stopwords=True
    )
    combined_sim = 0.5 * fuzz.token_set_ratio(lost_combined, found_combined) + 0.5 * fuzz.token_sort_ratio(
        lost_combined, found_combined
    )

    if custom_sim < 60.0 and not (custom_sim >= 50.0 and combined_sim >= 65.0):
        return None

    return round(max(custom_sim, combined_sim), 2)


def _compute_description_score(lost_report: Report, found_report: Report) -> float:
    """Compute combined title+subcategory+description similarity with short-text penalty."""
    lost_base = normalize_text(
        f"{lost_report.title} {lost_report.description}".strip(),
        remove_stopwords=True,
    )
    found_base = normalize_text(
        f"{found_report.title} {found_report.description}".strip(),
        remove_stopwords=True,
    )

    norm_lost = normalize_text(
        f"{lost_report.title} {lost_report.item_subcategory} {lost_report.description}".strip(),
        remove_stopwords=True,
    )
    norm_found = normalize_text(
        f"{found_report.title} {found_report.item_subcategory} {found_report.description}".strip(),
        remove_stopwords=True,
    )

    if not norm_lost or not norm_found:
        return 0.0

    token_set = fuzz.token_set_ratio(norm_lost, norm_found)
    token_sort = fuzz.token_sort_ratio(norm_lost, norm_found)
    score = 0.5 * token_set + 0.5 * token_sort

    if len(lost_base.split()) < 4 or len(found_base.split()) < 4:
        score *= 0.8

    return round(score, 2)


def evaluate_report_pair(lost_report: Report, found_report: Report) -> dict | None:
    """Score a (LOST, FOUND) pair and return explainable match metrics or None if rejected."""
    if lost_report.report_type != Report.ReportType.LOST:
        return None
    if found_report.report_type != Report.ReportType.FOUND:
        return None
    if lost_report.reporter_id == found_report.reporter_id:
        return None
    if found_report.event_datetime < lost_report.event_datetime:
        return None

    category_score = _compute_category_compatibility(lost_report, found_report)
    if category_score is None:
        return None

    description_score = _compute_description_score(lost_report, found_report)
    if description_score < 40.0:
        return None

    attribute_scores: dict[str, float] = {}
    matching_reasons: list[str] = []

    # Category (mandatory, hard gate already passed).
    attribute_scores["category"] = category_score
    if lost_report.category == Report.Category.OTHER:
        matching_reasons.append("Both reports describe compatible custom item categories.")
    else:
        matching_reasons.append("Both reports describe the same item category.")

    weighted_sum = category_score * WEIGHTS["category"]
    available_weight = WEIGHTS["category"]
    compared_count = 1

    # Description (mandatory, includes title + subcategory + description).
    attribute_scores["description"] = round(description_score, 2)
    weighted_sum += description_score * WEIGHTS["description"]
    available_weight += WEIGHTS["description"]
    compared_count += 1
    if description_score >= 75.0:
        matching_reasons.append("The item types and descriptions contain highly similar terms.")
    elif description_score >= 55.0:
        matching_reasons.append("The descriptions share notable overlapping terms.")

    # Location (mandatory).
    norm_lost_loc = normalize_text(lost_report.location, remove_stopwords=True)
    norm_found_loc = normalize_text(found_report.location, remove_stopwords=True)
    if norm_lost_loc and norm_found_loc:
        location_score = round(float(fuzz.token_set_ratio(norm_lost_loc, norm_found_loc)), 2)
    else:
        location_score = 0.0
    attribute_scores["location"] = location_score
    weighted_sum += location_score * WEIGHTS["location"]
    available_weight += WEIGHTS["location"]
    compared_count += 1
    if location_score >= 70.0:
        matching_reasons.append("The reported locations are similar.")

    # Optional: Brand / manufacturer / issuer / model.
    norm_lost_brand = normalize_text(lost_report.brand_model, remove_stopwords=False)
    norm_found_brand = normalize_text(found_report.brand_model, remove_stopwords=False)
    if norm_lost_brand and norm_found_brand:
        brand_score = round(float(fuzz.ratio(norm_lost_brand, norm_found_brand)), 2)
        attribute_scores["brand_model"] = brand_score
        weighted_sum += brand_score * WEIGHTS["brand_model"]
        available_weight += WEIGHTS["brand_model"]
        compared_count += 1
        if brand_score >= 75.0:
            matching_reasons.append("Brand, manufacturer, or model details are highly similar.")

    # Optional: Color.
    norm_lost_color = normalize_text(lost_report.color, remove_stopwords=True)
    norm_found_color = normalize_text(found_report.color, remove_stopwords=True)
    if norm_lost_color and norm_found_color:
        color_score = round(float(fuzz.token_set_ratio(norm_lost_color, norm_found_color)), 2)
        attribute_scores["color"] = color_score
        weighted_sum += color_score * WEIGHTS["color"]
        available_weight += WEIGHTS["color"]
        compared_count += 1
        if color_score >= 80.0:
            matching_reasons.append("The reported colors match.")

    # Optional: Distinctive features (plus material when provided).
    lost_feat_raw = f"{lost_report.distinctive_features} {lost_report.material}".strip()
    found_feat_raw = f"{found_report.distinctive_features} {found_report.material}".strip()
    norm_lost_feat = normalize_text(lost_feat_raw, remove_stopwords=True)
    norm_found_feat = normalize_text(found_feat_raw, remove_stopwords=True)
    if norm_lost_feat and norm_found_feat:
        feat_score = round(float(fuzz.token_set_ratio(norm_lost_feat, norm_found_feat)), 2)
        attribute_scores["distinctive_features"] = feat_score
        weighted_sum += feat_score * WEIGHTS["distinctive_features"]
        available_weight += WEIGHTS["distinctive_features"]
        compared_count += 1
        if feat_score >= 70.0:
            matching_reasons.append("Distinctive physical features or materials are similar.")

    text_score = weighted_sum / available_weight if available_weight > 0 else 0.0

    # Optional photograph similarity.
    photo_score: float | None = None
    has_both_images = bool(
        (lost_report.image or lost_report.image_hash)
        and (found_report.image or found_report.image_hash)
    )
    if has_both_images:
        try:
            photo_score = calculate_photo_similarity(lost_report, found_report)
        except (OSError, ValueError) as exc:
            logger.warning(
                "Photo similarity skipped for pair (%s, %s): %s",
                lost_report.pk,
                found_report.pk,
                exc,
            )
            photo_score = None

    if photo_score is not None:
        attribute_scores["photo"] = photo_score
        final_score = max(text_score, 0.75 * text_score + 0.25 * photo_score)
        if photo_score >= 70.0:
            matching_reasons.append("The photographs contain similar visual patterns.")
        photo_note = "both reports included photographs."
    else:
        final_score = text_score
        photo_note = "text-only comparison."

    final_score = round(max(0.0, min(100.0, final_score)), 2)
    match_level = determine_match_level(final_score)
    if match_level is None:
        return None

    confidence_note = f"Compared {compared_count} of 6 textual attributes; {photo_note}"

    return {
        "lost_report": lost_report,
        "found_report": found_report,
        "score": Decimal(f"{final_score:.2f}"),
        "match_level": match_level,
        "attribute_scores": attribute_scores,
        "matching_reasons": matching_reasons,
        "confidence_note": confidence_note[:100],
    }


def generate_matches_for_report(report: Report) -> list[Match]:
    """Generate and persist up to 10 ranked Match suggestions for an eligible OPEN report."""
    if report.status != Report.Status.OPEN:
        return []
    if report.fraud_level == FraudLevel.HIGH and not report.fraud_reviewed:
        return []

    is_lost = report.report_type == Report.ReportType.LOST
    opposite_type = Report.ReportType.FOUND if is_lost else Report.ReportType.LOST

    candidates = (
        Report.objects.filter(
            report_type=opposite_type,
            status=Report.Status.OPEN,
            category=report.category,
        )
        .exclude(reporter=report.reporter)
        .exclude(fraud_level=FraudLevel.HIGH, fraud_reviewed=False)
        .select_related("reporter")
    )

    if is_lost:
        candidates = candidates.filter(event_datetime__gte=report.event_datetime)
        existing_partner_ids = set(
            Match.objects.filter(lost_report=report).values_list("found_report_id", flat=True)
        )
    else:
        candidates = candidates.filter(event_datetime__lte=report.event_datetime)
        existing_partner_ids = set(
            Match.objects.filter(found_report=report).values_list("lost_report_id", flat=True)
        )

    evaluated: list[dict] = []
    for candidate in candidates:
        if candidate.pk in existing_partner_ids:
            continue
        lost_r = report if is_lost else candidate
        found_r = candidate if is_lost else report
        result = evaluate_report_pair(lost_r, found_r)
        if result is not None:
            result["tie_breaker"] = candidate.created_at
            evaluated.append(result)

    evaluated.sort(key=lambda item: (-item["score"], item["tie_breaker"]))
    top_candidates = evaluated[:10]

    created_matches: list[Match] = []
    for item in top_candidates:
        try:
            match, created = Match.objects.get_or_create(
                lost_report=item["lost_report"],
                found_report=item["found_report"],
                defaults={
                    "score": item["score"],
                    "match_level": item["match_level"],
                    "attribute_scores": item["attribute_scores"],
                    "matching_reasons": item["matching_reasons"],
                    "confidence_note": item["confidence_note"],
                    "status": Match.Status.SUGGESTED,
                },
            )
        except IntegrityError:
            continue

        if created:
            created_matches.append(match)
            create_notification(
                recipient=match.lost_report.reporter,
                match=match,
                notification_type=Notification.NotificationType.MATCH_FOUND,
                title=f"Potential match found ({match.score}%)",
                message=(
                    f"A found report '{match.found_report.title}' matched your lost report "
                    f"'{match.lost_report.title}' with a {match.match_level} score of {match.score}%."
                ),
            )

    return created_matches
