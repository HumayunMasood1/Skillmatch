from django import forms
from django.utils.text import slugify
from .models import EducationLevel, EmploymentType, JobVacancy, Skill, VacancySkill


class VacancyForm(forms.ModelForm):
    required_skills_csv = forms.CharField(
        required=False,
        label='Required Skills (comma-separated)',
        help_text='At least one required skill is mandatory before publishing.',
    )
    preferred_skills_csv = forms.CharField(
        required=False,
        label='Preferred Skills (comma-separated)',
    )

    class Meta:
        model = JobVacancy
        fields = [
            'title',
            'department',
            'location',
            'employment_type',
            'min_experience_years',
            'required_education_level',
            'required_education_field',
            'description',
        ]
        widgets = {
            'description': forms.Textarea(attrs={'rows': 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['required_skills_csv'].initial = ', '.join(
                self.instance.required_skills_list
            )
            self.fields['preferred_skills_csv'].initial = ', '.join(
                self.instance.preferred_skills_list
            )

    def save_skills(self, vacancy: JobVacancy):
        req_names = [
            Skill.normalize_name(s)
            for s in (self.cleaned_data.get('required_skills_csv') or '').split(',')
            if s.strip()
        ]
        pref_names = [
            Skill.normalize_name(s)
            for s in (self.cleaned_data.get('preferred_skills_csv') or '').split(',')
            if s.strip()
        ]
        # Required takes precedence over preferred if duplicated
        req_lower = {n.lower() for n in req_names}
        pref_names = [n for n in pref_names if n.lower() not in req_lower]

        vacancy.vacancy_skills.all().delete()
        for name in req_names:
            skill, _ = Skill.objects.get_or_create(
                slug=slugify(name) or 'skill',
                defaults={'name': name},
            )
            VacancySkill.objects.create(vacancy=vacancy, skill=skill, is_required=True)

        for name in pref_names:
            skill, _ = Skill.objects.get_or_create(
                slug=slugify(name) or 'skill',
                defaults={'name': name},
            )
            VacancySkill.objects.create(vacancy=vacancy, skill=skill, is_required=False)
