# Trackify — Intelligent Lost & Found Matching, Fraud Detection & Item Recovery Platform

Trackify is a modular-monolith Django web application and REST API built for university campuses and large events to match lost-item and found-item reports, screen suspicious reporting patterns, and guide human-verified physical item recovery.

---

## 1. Project Overview

When a student loses an item and another student finds it, their written descriptions often differ slightly in wording, phrasing, or detail. Trackify bridges this gap by automatically comparing opposite-type reports using deterministic, explainable similarity scoring, ranking potential matches, alerting the lost-item owner, and enforcing a structured verification and mutual-consent handover workflow.

**Core principle:** Trackify recommends potential matches and explains why they matched, but it **never** automatically declares ownership. Human verification is mandatory at every critical step.

---

## 2. Problem Being Solved

Manual lost-and-found logs are slow, fragmented, and error-prone:
- Lost and found descriptions rarely use identical wording (`"grey smartphone in CS dept lib"` vs `"gray mobile phone in Computer Science Department Library"`).
- Publicly exposing finder/owner contact details or item secrets invites false claims and spam.
- Without structured handover tracking, disputes arise over whether an item was claimed, approved, or physically returned.

---

## 3. Core Features

- **Role-agnostic reporting:** Authenticated users can submit `LOST` and `FOUND` item reports with optional photographs (validated, EXIF-transposed, and EXIF-stripped via Pillow).
- **Private verification question:** `FOUND` reports require a verification question created by the finder (never an expected answer stored on the report).
- **Deterministic explainable matching:** Multi-attribute weighted scoring (`RapidFuzz`) with synonym/campus-alias normalization, optional 64-bit dHash + RGB histogram image similarity, attribute breakdowns, and human-readable reasons.
- **Rule-based heuristic fraud detection:** Screens both report submissions and verification claims (`LOW`, `MEDIUM`, `HIGH`), isolating `HIGH`-risk reports/claims for staff review in Django Admin.
- **Human-verified recovery workflow:**
  `LOST REPORT -> FOUND REPORT -> AUTOMATIC MATCHING -> RANKED RECOMMENDATION -> OWNER NOTIFICATION -> OWNER VERIFICATION -> FINDER APPROVAL -> MUTUAL CONTACT CONSENT -> PHYSICAL HANDOVER -> OWNER RECEIPT CONFIRMATION -> RECOVERY COMPLETED`
- **Database-backed in-app notifications:** Idempotent notification records with unread badge counts and read/mark-all-read endpoints.
- **Dual interface:** Server-rendered Bootstrap 5 web UI (Session Auth + CSRF) and full REST API (DRF Token Auth + OpenAPI/Swagger via `drf-spectacular`), both powered by the same service layer.

---

## 4. Technology Stack

- **Language:** Python 3.14
- **Backend:** Django 6.1
- **REST API:** Django REST Framework, `django-filter`, `drf-spectacular`
- **Database:** SQLite (`USE_TZ = True`)
- **Similarity Matching:** RapidFuzz
- **Image Processing:** Pillow (64-bit dHash + 24-bin RGB histogram)
- **Configuration:** `django-environ`
- **Frontend:** Django Templates, HTML, CSS, Bootstrap 5
- **Testing & Linting:** `pytest`, `pytest-django`, `ruff`

---

## 5. Architecture Overview

Trackify uses a single Django app (`reports`) organized as a modular monolith with strict separation of concerns:

```text
reports/
├── models.py          # Persisted entities (Report, Match, Notification) & invariants
├── forms.py           # Web input validation
├── serializers.py     # Role-aware API serialization & input validation
├── permissions.py     # Object-level access control
├── views.py           # Session-authenticated web UI views
├── api_views.py       # Token/Session-authenticated REST API views
├── admin.py           # Staff review actions for flagged reports & claims
└── services/
    ├── images.py          # Pillow validation, EXIF stripping, dHash, RGB histogram
    ├── fraud.py           # Heuristic report & claim fraud rules
    ├── matching.py        # Text normalization, weighted scoring, ranking
    ├── notifications.py   # Idempotent in-app notifications
    └── workflow.py        # Transactional recovery state machine & submission pipeline
```

Both `views.py` and `api_views.py` call the exact same functions in `reports/services/workflow.py`, guaranteeing identical business rules across web and API.

---

## 6. Database Design

Uses Django's built-in `django.contrib.auth.models.User` and three application models with `BigAutoField` primary keys:

1. **`Report`**: Stores `LOST`/`FOUND` item details, `event_datetime` (timezone-aware), optional `image`, `image_hash` (16-char hex), `image_hist` (24 normalized floats), `verification_question` (required for `FOUND`, blank for `LOST`), `status` (`OPEN`, `CLAIM_PENDING`, `RESOLVED`), and report fraud metadata (`fraud_score`, `fraud_level`, `fraud_reasons`, `fraud_reviewed`).
2. **`Match`**: Links one `LOST` and one `FOUND` report from different users (unique constraint on `(lost_report, found_report)`), stores similarity `score` (0–100), `match_level` (`STRONG`, `POSSIBLE`, `REVIEW`), `attribute_scores`, `matching_reasons`, `confidence_note`, workflow `status`, `claim_answer`, claim fraud fields, independent `owner_contact_consent` / `finder_contact_consent` flags & private contact notes, and handover/receipt timestamps.
3. **`Notification`**: Stores in-app notifications tied to `(recipient, match, notification_type)` with a uniqueness constraint to guarantee idempotency.

---

## 7. Matching Algorithm and Weights

### Candidate Eligibility Gates
A `(LOST, FOUND)` pair is evaluated only if:
- Opposite report types (`LOST` vs `FOUND`) and different reporters
- Both reports have `status == OPEN`
- Exact same `category`
- `found_report.event_datetime >= lost_report.event_datetime`
- Neither report has uncleared `HIGH` fraud
- Pair does not already have a `Match` record
- Combined title+description similarity (`description_score`) is at least `40`

### Attribute Weights (Total = 100)

| Attribute | Weight | Method |
|---|---:|---|
| Category | 20 | Hard gate (`100` when equal) |
| Description (title + description) | 30 | `0.5 * token_set_ratio + 0.5 * token_sort_ratio` (`* 0.8` if `< 4` tokens) |
| Location | 15 | `fuzz.token_set_ratio` |
| Brand & Model *(optional)* | 15 | `fuzz.ratio` |
| Color *(optional)* | 10 | `fuzz.token_set_ratio` |
| Distinctive Features *(optional)* | 10 | `fuzz.token_set_ratio` |

Missing optional attributes are excluded from both numerator and denominator (`text_score = sum(score * weight) / sum(available_weights)`).

### Optional Photo Contribution & Thresholds
If both reports include photographs and pass the description gate:
```text
photo_score = 100 * (0.60 * dhash_similarity + 0.40 * histogram_similarity)
final_score = max(text_score, 0.75 * text_score + 0.25 * photo_score)
```
- **80–100:** `STRONG`
- **65–79.99:** `POSSIBLE`
- **55–64.99:** `REVIEW`
- **Below 55:** No `Match` created

Top 10 ranked suggestions are saved per new report, and `MATCH_FOUND` notifications are created for the `LOST` owner.

---

## 8. Fraud-Detection Explanation

Rule-based heuristic scoring capped at 100 (`0–29 LOW`, `30–59 MEDIUM`, `60+ HIGH`):

### Report Fraud Rules
- **Cross-user photo reuse (+50):** Same report type (`LOST` vs `LOST` or `FOUND` vs `FOUND`) with dHash Hamming distance `<= 4`.
- **Self photo reuse (+40):** Same image appears in 2+ earlier reports by the same user.
- **Contact bait (+25):** Public description contains URLs, phone-like patterns, WhatsApp, or Telegram references.
- **Submission burst (+30):** 5+ reports submitted within the past hour.
- **Near-duplicate own description (+20):** RapidFuzz similarity `>= 95%` against user's earlier report.
- **Very new account (+10):** Account younger than 10 minutes.

`HIGH`-risk reports are saved but excluded from matching until staff clears them via the Django Admin action (`Clear selected high-risk reports and retry matching`).

### Claim Fraud Rules
- **3–4 claims in 24h (+25)** or **5+ claims in 24h (+40)**
- **2+ finder-rejected claims (+25)**
- **Answer shorter than 3 characters (+30)**
- **Account under 10 minutes old (+15)**

`MEDIUM` claims proceed with a warning to the finder; `HIGH` claims are blocked and saved for staff clearance in Django Admin.

---

## 9. Verification and Recovery Workflow

1. **Suggestion (`SUGGESTED`):** Visible only to the `LOST` owner (never exposed to the `FOUND` finder yet).
2. **Owner Claim (`CLAIM_REQUESTED`):** `LOST` owner submits an answer to the finder's verification question; both reports enter `CLAIM_PENDING`.
3. **Finder Decision (`APPROVED` or `REJECTED_BY_FINDER`):** Finder inspects the answer and accepts or rejects. Rejection restores both reports to `OPEN`.
4. **Mutual Contact Consent (`CONTACT_SHARED`):** Both participants independently consent and optionally attach a private contact note. Registered emails and notes remain hidden until **both** flags are `True`.
5. **Physical Handover (`HANDOVER_PENDING`):** Finder marks the item as handed over.
6. **Receipt Confirmation (`COMPLETED`):** Owner confirms physical receipt. Both reports become `RESOLVED` and any other `SUGGESTED` matches on either report are `CANCELLED`.
7. **Cancellation (`CANCELLED`):** Allowed by either participant in `CLAIM_REQUESTED`, `APPROVED`, or `CONTACT_SHARED` (blocked once `HANDOVER_PENDING`).

---

## 10. Installation Instructions

```bash
# From the parent workspace containing env/ and trackify/
cd trackify
..\env\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 11. Environment Configuration

Copy `.env.example` to `.env` and set a strong `SECRET_KEY`:

```env
DEBUG=True
SECRET_KEY=your-secure-random-secret-key
ALLOWED_HOSTS=localhost,127.0.0.1
DATABASE_URL=sqlite:///db.sqlite3
TIME_ZONE=UTC
```

---

## 12. Migration Commands

```bash
..\env\Scripts\python.exe manage.py makemigrations
..\env\Scripts\python.exe manage.py migrate
```

---

## 13. Server Startup

```bash
..\env\Scripts\python.exe manage.py runserver
```

Web routes:
- `/` — Landing page
- `/register/`, `/login/`, `/logout/` — Session auth
- `/dashboard/` — Live DB statistics & recent activity
- `/reports/new/`, `/reports/mine/` — Report submission & management
- `/matches/`, `/matches/<id>/` — Match review & recovery workflow
- `/notifications/` — In-app notifications
- `/admin/` — Staff fraud review & administration
- `/api/docs/`, `/api/redoc/`, `/api/schema/` — Interactive API docs

---

## 14. Demo Account Generation

```bash
..\env\Scripts\python.exe manage.py seed_demo
```

This creates `demo_owner` and `demo_finder` with newly generated random passwords printed to the terminal, and runs 5 realistic scenarios (strong smartphone photo match, weaker text-only match, category mismatch, time mismatch, and copied-photo fraud trigger) through the real fraud and matching services.

---

## 15. API Endpoint Documentation

Base prefix: `/api/` (Token auth header: `Authorization: Token <your-token>`).

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/auth/register/` | Register user (unique email) and return DRF token |
| POST | `/api/auth/login/` | Authenticate and return DRF token |
| POST | `/api/auth/logout/` | Revoke current DRF token |
| GET, POST | `/api/reports/` | List own reports / submit report & run matching |
| GET | `/api/reports/mine/` | List own reports newest first |
| GET | `/api/reports/{id}/` | Retrieve private report (reporter or staff only) |
| GET | `/api/matches/` | List authorized matches (finders never see `SUGGESTED`) |
| GET | `/api/matches/{id}/` | Role-tailored match detail |
| POST | `/api/matches/{id}/claim/` | Owner submits verification answer |
| POST | `/api/matches/{id}/decline/` | Owner declines suggestion |
| POST | `/api/matches/{id}/respond/` | Finder accepts or rejects claim |
| POST | `/api/matches/{id}/contact-consent/` | Submit contact sharing consent & optional note |
| GET | `/api/matches/{id}/contacts/` | Retrieve shared emails/notes after mutual consent |
| POST | `/api/matches/{id}/handover/mark/` | Finder marks physical handover |
| POST | `/api/matches/{id}/handover/confirm/` | Owner confirms receipt (`COMPLETED` / `RESOLVED`) |
| POST | `/api/matches/{id}/cancel/` | Cancel active claim before `HANDOVER_PENDING` |
| GET | `/api/notifications/` | List current user's notifications |
| POST | `/api/notifications/{id}/read/` | Mark notification read |
| POST | `/api/notifications/read-all/` | Mark all notifications read |

---

## 16. Authentication & cURL Examples

### Register & Obtain Token
```bash
curl -X POST http://127.0.0.1:8000/api/auth/register/ \
  -H "Content-Type: application/json" \
  -d '{"username":"ali","email":"ali@university.edu","password":"StrongPassword!2026"}'
```

### Submit a LOST Report
```bash
curl -X POST http://127.0.0.1:8000/api/reports/ \
  -H "Authorization: Token <ALI_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{
    "report_type": "LOST",
    "title": "Black Samsung Galaxy S23",
    "description": "Lost black Samsung smartphone with blue sticker in university library.",
    "category": "ELECTRONICS",
    "brand_model": "Samsung Galaxy S23",
    "color": "Black",
    "distinctive_features": "Small blue sticker on back",
    "location": "University Library",
    "event_datetime": "2026-12-08T10:00:00Z"
  }'
```

### Claim a Match
```bash
curl -X POST http://127.0.0.1:8000/api/matches/1/claim/ \
  -H "Authorization: Token <ALI_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"answer": "A small blue circular sticker is on the back case."}'
```

### Respond to Claim (Finder)
```bash
curl -X POST http://127.0.0.1:8000/api/matches/1/respond/ \
  -H "Authorization: Token <SARA_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"decision": "accept"}'
```

### Provide Contact Consent & Retrieve Contacts
```bash
curl -X POST http://127.0.0.1:8000/api/matches/1/contact-consent/ \
  -H "Authorization: Token <ALI_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"consent": true, "contact_note": "Meet at Main Library desk at 3 PM"}'

curl -X GET http://127.0.0.1:8000/api/matches/1/contacts/ \
  -H "Authorization: Token <ALI_TOKEN>"
```

### Mark Handover & Confirm Receipt
```bash
curl -X POST http://127.0.0.1:8000/api/matches/1/handover/mark/ \
  -H "Authorization: Token <SARA_TOKEN>"

curl -X POST http://127.0.0.1:8000/api/matches/1/handover/confirm/ \
  -H "Authorization: Token <ALI_TOKEN>"
```

---

## 17. Testing Instructions

```bash
..\env\Scripts\pytest.exe -v
..\env\Scripts\ruff.exe check .
```

---

## 18. Known Limitations

- **SQLite concurrency:** Suitable for a controlled hackathon prototype; SQLite does not provide row-level locking via `select_for_update()`.
- **Image similarity scope:** 64-bit dHash and 24-bin RGB histograms are lightweight, deterministic visual heuristics (not semantic object recognition) and work best on similar or near-identical photos.
- **In-app notifications only:** Notifications persist in SQLite and update on page load/API polling rather than over WebSockets or external email/SMS gateways.
- **Heuristic fraud rules:** Fraud scores indicate risk signals for staff triage, not proof of malicious intent.
