
# SkillMatch — Intelligent Recruitment Management Platform

A skills-first, multi-tenant Applicant Tracking System (ATS) built with Django, MySQL, Tailwind CSS, Alpine.js, PyMuPDF, Celery, Redis, and Docker Compose.

SkillMatch helps recruitment teams discover relevant candidates through transparent skill-based matching, resume analysis, candidate evaluation, and structured hiring workflows.

## Architecture Highlights

- **Multi-Tenant Isolation:** Company workspaces isolate vacancies, candidate records, talent pools, internal HR notes, upload batches, and audit logs.
- **Transparent Matching Engine:** Weighted candidate matching based on:
  - Required Skills: 50%
  - Experience: 25%
  - Education: 15%
  - Preferred Skills: 10%
- **Bias-Excluding Matching:** Name, age, gender, photograph, and address are excluded from matching scores.
- **Resume Parsing:** PyMuPDF extracts available information from PDF resumes, including contact details, education, experience, skills, and projects.
- **Bulk Resume Processing:** Celery and Redis handle independent resume-processing tasks with file validation and duplicate detection.
- **Privacy and Retention:** Candidate consent, data deletion requests, audit logging, and inactive-record anonymization.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Django |
| Database | MySQL 8.4 |
| Frontend | Django Templates, Tailwind CSS, Alpine.js |
| Resume Processing | PyMuPDF |
| Background Tasks | Celery |
| Message Broker | Redis |
| Containerization | Docker Compose |

## Windows 10 / 11 Setup (Recommended)

### Prerequisites

- Docker Desktop with WSL 2 backend
- Git
- A modern web browser

### Installation

1. Clone the repository:

```powershell
git clone https://github.com/HumayunMasood1/Skillmatch.git
cd Skillmatch
```

2. Create your environment file:

```powershell
Copy-Item .env.example .env
```

3. Build and start the application:

```powershell
docker compose up --build
```

4. Open the application:

http://localhost:8000

## Demo Accounts

The following demo accounts are seeded by the `seed_demo` management command:

| Role | Email |
|---|---|
| HR Admin (Northstar Labs) | hr.admin@northstar.demo |
| Recruiter (Northstar Labs) | recruiter@northstar.demo |
| HR Admin (Meridian Cloud) | hr.admin@meridian.demo |
| Candidate | candidate@skillmatch.demo |

Demo password: `SkillMatch2026!`

## Running Tests

Run the Django test suite inside Docker:

```powershell
docker compose exec web python manage.py test
```

For local SQLite-based testing, if supported by the project configuration:

```powershell
$env:DB_ENGINE="sqlite"
python manage.py test
```

## Project Structure

```text
Skillmatch/
├── apps/
│   ├── accounts/
│   ├── applications/
│   ├── audit/
│   ├── candidates/
│   ├── companies/
│   ├── core/
│   ├── matching/
│   ├── resumes/
│   └── vacancies/
├── config/
├── static/
│   ├── css/
│   └── js/
├── templates/
├── tests/
├── Dockerfile
├── docker-compose.yml
├── manage.py
└── requirements.txt
```

## Project Status

SkillMatch is under active development. The current implementation includes recruiter and candidate workspaces, job management, resume processing, candidate matching, and structured application workflows.

Future development includes enhanced AI-powered resume understanding, semantic skill matching, candidate evaluation, and skill-gap recommendations.
