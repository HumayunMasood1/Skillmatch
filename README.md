# SkillMatch — Intelligent Recruitment Management Platform

Multi-tenant Applicant Tracking System (ATS) built with **Python 3.14.5 + Django**, **MySQL 8.4**, **Django Templates + Tailwind CSS v4 + Alpine.js**, **PyMuPDF**, **Celery + Redis**, and **Docker Compose**.

---

## Architecture Highlights

- **Multi-Tenant Isolation**: Company workspaces (`Company`, `Membership`) isolate vacancies, `TalentPoolEntry` records, internal HR notes, `UploadBatch` logs, and `AuditLog` entries.
- **Weighted Bias-Excluding Matching Engine (`apps/matching/engine.py`)**:
  - Required Skills: `50%` | Experience: `25%` | Education: `15%` | Preferred Skills: `10%`
  - Proportional weight redistribution when criteria are not applicable to a vacancy.
  - Missing candidate data scores `0` and flags `needs_manual_review`.
  - Excludes name, age, gender, photograph, and address from scoring.
- **PyMuPDF Resume Parsing (`apps/resumes/parser.py`)**: Extracts email, phone, name, education, experience, skills, and projects; handles corrupt, empty, password-protected, and scanned PDFs without inventing data.
- **Bulk PDF Processing (`apps/resumes/tasks.py`)**: Enforces 50 files/batch, 5 MB/file, 100 MB/batch, recruiter attestation, SHA-256 deduplication, and independent Celery + Redis processing per file.
- **Privacy & Retention**: Candidate consent, data deletion requests, PII-minimized audit logs, and 12-month inactive record anonymization (`purge_inactive_records`).

---

## Windows 10 & Windows 11 Setup (Docker Desktop + PowerShell — Recommended)

Ensure **Docker Desktop** (with WSL 2 backend, Windows 10 version 2004 / build 19041+ or Windows 11) and **Git** are running.

```powershell
# 1. Extract the downloaded ZIP (if downloaded from the portal) and enter the folder
Expand-Archive -Path "$HOME\Downloads\skillmatch-django.zip" -DestinationPath "$HOME\skillmatch-repo"
cd "$HOME\skillmatch-repo\skillmatch"

# 2. Copy environment configuration
Copy-Item .env.example .env

# 3. Build and start MySQL 8.4, Redis, Django Web, Celery Worker, and Celery Beat
docker compose up --build
```

Open **http://localhost:8000** in your browser.

### Demo Accounts (automatically seeded by `seed_demo`)
- **HR Admin (Northstar Labs):** `hr.admin@northstar.demo` / `SkillMatch2026!`
- **Recruiter (Northstar Labs):** `recruiter@northstar.demo` / `SkillMatch2026!`
- **HR Admin (Meridian Cloud — isolated tenant):** `hr.admin@meridian.demo` / `SkillMatch2026!`
- **Candidate:** `candidate@skillmatch.demo` / `SkillMatch2026!`

---

## Local Windows 10 / 11 Python 3.14 Setup (with Dockerized MySQL + Redis)

```powershell
# 1. Start only MySQL 8.4 and Redis in Docker
docker compose up -d db redis

# 2. Allow local PowerShell venv activation if restricted on Windows 10
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned

# 3. Create and activate Python 3.14 virtual environment
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1

# 4. Install Python dependencies
pip install -r requirements.txt

# 5. Copy environment variables
Copy-Item .env.example .env

# 6. Apply migrations & seed demo data
python manage.py migrate
python manage.py seed_demo

# 7. Start Django development server (Terminal 1)
python manage.py runserver

# 8. Start Celery Worker (Terminal 2, Windows requires --pool=solo)
celery -A config worker --pool=solo -l info
```

---

## Running Tests

```powershell
# Run full Django test suite (in Docker or local venv)
docker compose exec web python manage.py test

# Or locally using SQLite for fast offline test execution:
$env:DB_ENGINE="sqlite"
python manage.py test
```
