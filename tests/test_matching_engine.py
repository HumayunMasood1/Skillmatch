import unittest
from apps.matching.engine import calculate_match


class MatchingEngineTests(unittest.TestCase):
    def test_perfect_match_scores_100(self):
        result = calculate_match(
            required_skills=['Python', 'Django', 'MySQL'],
            preferred_skills=['Redis', 'Docker'],
            min_experience_years=3,
            required_education_level=3,
            candidate_skills=['Python', 'Django', 'MySQL', 'Redis', 'Docker'],
            candidate_years_experience=4.0,
            candidate_education_level=3,
        )
        self.assertEqual(result.overall_score, 100.0)
        self.assertEqual(result.missing_skills, [])
        self.assertEqual(result.education_match['score'], 100.0)
        self.assertFalse(result.needs_manual_review)

    def test_proportional_weight_redistribution(self):
        # Only required skills (0.50) and experience (0.25) applicable => total 0.75
        # Effective weights: required_skills = 0.6667, experience = 0.3333
        result = calculate_match(
            required_skills=['Python', 'Django'],
            preferred_skills=[],
            min_experience_years=4,
            required_education_level=0,
            candidate_skills=['Python', 'Django'],
            candidate_years_experience=2.0,
            candidate_education_level=None,
        )
        # req=100 * 0.6667 + exp=50 * 0.3333 = 66.67 + 16.665 = 83.34
        self.assertAlmostEqual(result.weights_used['required_skills'], 0.6667, places=3)
        self.assertAlmostEqual(result.weights_used['experience'], 0.3333, places=3)
        self.assertEqual(result.weights_used['education'], 0.0)
        self.assertEqual(result.weights_used['preferred_skills'], 0.0)
        self.assertAlmostEqual(result.overall_score, 83.34, places=1)
        self.assertFalse(result.needs_manual_review)

    def test_missing_candidate_info_scores_zero_and_flags_manual_review(self):
        result = calculate_match(
            required_skills=['Python', 'MySQL'],
            preferred_skills=[],
            min_experience_years=3,
            required_education_level=3,
            candidate_skills=['Python'],
            candidate_years_experience=None,
            candidate_education_level=None,
        )
        self.assertEqual(result.criterion_scores['experience'], 0.0)
        self.assertEqual(result.criterion_scores['education'], 0.0)
        self.assertTrue(result.needs_manual_review)
        self.assertIn('missing_candidate_experience', result.manual_review_flags)
        self.assertIn('missing_candidate_education', result.manual_review_flags)

    def test_education_scoring_tiers(self):
        full = calculate_match(
            required_skills=['Python'], preferred_skills=[],
            min_experience_years=0, required_education_level=3,
            candidate_skills=['Python'], candidate_years_experience=None,
            candidate_education_level=4,
        )
        partial = calculate_match(
            required_skills=['Python'], preferred_skills=[],
            min_experience_years=0, required_education_level=3,
            candidate_skills=['Python'], candidate_years_experience=None,
            candidate_education_level=2,
        )
        none_match = calculate_match(
            required_skills=['Python'], preferred_skills=[],
            min_experience_years=0, required_education_level=3,
            candidate_skills=['Python'], candidate_years_experience=None,
            candidate_education_level=1,
        )
        self.assertEqual(full.education_match['score'], 100.0)
        self.assertEqual(partial.education_match['score'], 50.0)
        self.assertEqual(none_match.education_match['score'], 0.0)

    def test_demographic_fields_excluded_from_signature(self):
        import inspect
        params = set(inspect.signature(calculate_match).parameters.keys())
        for forbidden in ('name', 'full_name', 'age', 'gender', 'photograph', 'photo', 'address'):
            self.assertNotIn(forbidden, params)


if __name__ == '__main__':
    unittest.main()
