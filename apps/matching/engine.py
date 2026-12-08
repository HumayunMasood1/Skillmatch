"""Weighted, bias-excluding Candidate Matching Engine for SkillMatch.

Base weights:
- Required skills: 50%
- Relevant experience: 25%
- Education: 15%
- Preferred skills: 10%

Explicitly excludes name, age, gender, photograph, and address from scoring.
"""
from dataclasses import asdict, dataclass, field
from typing import Iterable, Optional


BASE_WEIGHTS = {
    'required_skills': 0.50,
    'experience': 0.25,
    'education': 0.15,
    'preferred_skills': 0.10,
}

EDUCATION_LABELS = {
    0: 'Not Required',
    1: 'High School / Diploma',
    2: 'Associate Degree',
    3: "Bachelor's Degree",
    4: "Master's Degree",
    5: 'Doctorate / PhD',
}


@dataclass
class MatchResult:
    overall_score: float
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    matched_preferred_skills: list[str] = field(default_factory=list)
    missing_preferred_skills: list[str] = field(default_factory=list)
    experience_comparison: dict = field(default_factory=dict)
    education_match: dict = field(default_factory=dict)
    weights_used: dict = field(default_factory=dict)
    criterion_scores: dict = field(default_factory=dict)
    needs_manual_review: bool = False
    manual_review_flags: list[str] = field(default_factory=list)
    explanation: str = ''
    disclaimer: str = (
        'Compatibility scores reflect structured criteria alignment only and are not '
        'hiring probabilities. Human review is required for all recruitment decisions.'
    )

    def to_dict(self) -> dict:
        return asdict(self)


def _normalize_skill_set(skills: Iterable[str]) -> dict[str, str]:
    """Maps lowercase normalized skill name -> original display label."""
    mapping = {}
    for s in skills or []:
        clean = ' '.join(str(s).strip().split())
        if clean:
            mapping[clean.lower()] = clean
    return mapping


def calculate_match(
    *,
    required_skills: Iterable[str],
    preferred_skills: Iterable[str],
    min_experience_years: Optional[float],
    required_education_level: Optional[int],
    candidate_skills: Iterable[str],
    candidate_years_experience: Optional[float],
    candidate_education_level: Optional[int],
    candidate_has_review_flags: bool = False,
) -> MatchResult:
    """Compute transparent weighted compatibility score without demographic attributes."""
    req_map = _normalize_skill_set(required_skills)
    pref_map = _normalize_skill_set(preferred_skills)
    cand_map = _normalize_skill_set(candidate_skills)

    applicable = {
        'required_skills': len(req_map) > 0,
        'experience': min_experience_years is not None and float(min_experience_years) > 0,
        'education': required_education_level is not None and int(required_education_level) > 0,
        'preferred_skills': len(pref_map) > 0,
    }

    total_applicable_weight = sum(
        BASE_WEIGHTS[k] for k, is_app in applicable.items() if is_app
    )

    if total_applicable_weight <= 0:
        weights_used = {k: 0.0 for k in BASE_WEIGHTS}
    else:
        weights_used = {
            k: round((BASE_WEIGHTS[k] / total_applicable_weight), 4) if applicable[k] else 0.0
            for k in BASE_WEIGHTS
        }

    review_flags: list[str] = []
    if candidate_has_review_flags:
        review_flags.append('profile_flagged_for_manual_review')

    # 1. Required Skills
    matched_req: list[str] = []
    missing_req: list[str] = []
    if applicable['required_skills']:
        for key, label in req_map.items():
            if key in cand_map:
                matched_req.append(label)
            else:
                missing_req.append(label)
        if not cand_map:
            req_score = 0.0
            review_flags.append('missing_candidate_skills')
        else:
            req_score = round((len(matched_req) / len(req_map)) * 100.0, 2)
    else:
        req_score = 0.0

    # 2. Preferred Skills
    matched_pref: list[str] = []
    missing_pref: list[str] = []
    if applicable['preferred_skills']:
        for key, label in pref_map.items():
            if key in cand_map:
                matched_pref.append(label)
            else:
                missing_pref.append(label)
        pref_score = round((len(matched_pref) / len(pref_map)) * 100.0, 2) if cand_map else 0.0
    else:
        pref_score = 0.0

    # 3. Relevant Experience
    if applicable['experience']:
        req_years = float(min_experience_years or 0)
        if candidate_years_experience is None:
            exp_score = 0.0
            review_flags.append('missing_candidate_experience')
            exp_status = 'Missing — flagged for manual review'
        else:
            cand_years = max(0.0, float(candidate_years_experience))
            if cand_years >= req_years:
                exp_score = 100.0
                exp_status = f'Meets or exceeds requirement ({cand_years:.1f} vs {req_years:.1f} yrs)'
            else:
                exp_score = round((cand_years / req_years) * 100.0, 2)
                exp_status = f'Below target ({cand_years:.1f} vs {req_years:.1f} yrs)'
        experience_comparison = {
            'applicable': True,
            'required_years': req_years,
            'candidate_years': float(candidate_years_experience) if candidate_years_experience is not None else None,
            'score': exp_score,
            'status': exp_status,
        }
    else:
        exp_score = 0.0
        experience_comparison = {
            'applicable': False,
            'required_years': 0,
            'candidate_years': float(candidate_years_experience) if candidate_years_experience is not None else None,
            'score': None,
            'status': 'Not required for this vacancy (weight redistributed)',
        }

    # 4. Education (100 = Full match, 50 = Partial match, 0 = No match)
    if applicable['education']:
        req_edu = int(required_education_level or 0)
        if candidate_education_level is None:
            edu_score = 0.0
            review_flags.append('missing_candidate_education')
            edu_status = 'Missing — flagged for manual review'
        else:
            cand_edu = int(candidate_education_level)
            if cand_edu >= req_edu:
                edu_score = 100.0
                edu_status = 'Full match'
            elif cand_edu == req_edu - 1 and cand_edu >= 1:
                edu_score = 50.0
                edu_status = 'Partial match (one academic tier below target)'
            else:
                edu_score = 0.0
                edu_status = 'No match'
        education_match = {
            'applicable': True,
            'required_level': req_edu,
            'required_label': EDUCATION_LABELS.get(req_edu, 'Unknown'),
            'candidate_level': int(candidate_education_level) if candidate_education_level is not None else None,
            'candidate_label': EDUCATION_LABELS.get(int(candidate_education_level), 'Not provided')
            if candidate_education_level is not None else 'Not provided',
            'score': edu_score,
            'status': edu_status,
        }
    else:
        edu_score = 0.0
        education_match = {
            'applicable': False,
            'required_level': 0,
            'required_label': 'Not Required',
            'candidate_level': int(candidate_education_level) if candidate_education_level is not None else None,
            'candidate_label': EDUCATION_LABELS.get(int(candidate_education_level), 'Not provided')
            if candidate_education_level is not None else 'Not provided',
            'score': None,
            'status': 'Not required for this vacancy (weight redistributed)',
        }

    criterion_scores = {
        'required_skills': req_score if applicable['required_skills'] else None,
        'experience': exp_score if applicable['experience'] else None,
        'education': edu_score if applicable['education'] else None,
        'preferred_skills': pref_score if applicable['preferred_skills'] else None,
    }

    overall = (
        (req_score * weights_used['required_skills'])
        + (exp_score * weights_used['experience'])
        + (edu_score * weights_used['education'])
        + (pref_score * weights_used['preferred_skills'])
    )
    overall_score = round(min(100.0, max(0.0, overall)), 2)

    parts = []
    if applicable['required_skills']:
        parts.append(
            f'Matched {len(matched_req)}/{len(req_map)} required skills ({req_score:.0f}%)'
        )
    if applicable['experience']:
        parts.append(f'experience score {exp_score:.0f}%')
    if applicable['education']:
        parts.append(f'education {education_match["status"].lower()} ({edu_score:.0f}%)')
    if applicable['preferred_skills']:
        parts.append(f'preferred skills {len(matched_pref)}/{len(pref_map)} ({pref_score:.0f}%)')

    redistributed = [k.replace('_', ' ') for k, app in applicable.items() if not app]
    if redistributed:
        parts.append(
            f'non-applicable criteria ({", ".join(redistributed)}) redistributed proportionally'
        )
    if review_flags:
        parts.append('flagged for human manual review due to incomplete data')

    explanation = '; '.join(parts).capitalize() + '.' if parts else 'No scoring criteria configured.'

    return MatchResult(
        overall_score=overall_score,
        matched_skills=sorted(matched_req),
        missing_skills=sorted(missing_req),
        matched_preferred_skills=sorted(matched_pref),
        missing_preferred_skills=sorted(missing_pref),
        experience_comparison=experience_comparison,
        education_match=education_match,
        weights_used=weights_used,
        criterion_scores=criterion_scores,
        needs_manual_review=bool(review_flags),
        manual_review_flags=review_flags,
        explanation=explanation,
    )
