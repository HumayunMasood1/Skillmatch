from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from apps.accounts.models import User, UserRole
from apps.companies.models import Company


class EmailLoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))

    def clean(self):
        cleaned = super().clean()
        email = (cleaned.get('email') or '').strip().lower()
        password = cleaned.get('password')
        if email and password:
            user = authenticate(email=email, password=password)
            if user is None:
                raise forms.ValidationError('Invalid email address or password.')
            if not user.is_active:
                raise forms.ValidationError('This account is inactive.')
            cleaned['user'] = user
        return cleaned


class RecruiterRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=160)
    email = forms.EmailField(max_length=255)
    company_name = forms.CharField(max_length=180)
    industry = forms.CharField(max_length=120, required=False)
    password = forms.CharField(
        widget=forms.PasswordInput,
        help_text='At least 8 characters, not entirely numeric, and not a common password.',
    )
    confirm_password = forms.CharField(widget=forms.PasswordInput)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email

    def clean_company_name(self):
        name = Company.normalize_name(self.cleaned_data.get('company_name', ''))
        if not name:
            raise forms.ValidationError('Company name cannot be empty or whitespace only.')
        if len(name) > 180:
            raise forms.ValidationError('Company name must be 180 characters or fewer.')
        if Company.objects.filter(name__iexact=name).exists():
            raise forms.ValidationError('A company workspace with this name already exists.')
        return name

    def clean(self):
        cleaned = super().clean()
        pw = cleaned.get('password')
        pw2 = cleaned.get('confirm_password')
        if pw and pw2 and pw != pw2:
            self.add_error('confirm_password', 'Passwords do not match.')
        if pw:
            try:
                validate_password(pw)
            except forms.ValidationError as exc:
                self.add_error('password', exc)
        return cleaned


class CandidateRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=160)
    email = forms.EmailField(max_length=255)
    password = forms.CharField(
        widget=forms.PasswordInput,
        help_text='At least 8 characters, not entirely numeric, and not a common password.',
    )
    confirm_password = forms.CharField(widget=forms.PasswordInput)
    consent_given = forms.BooleanField(
        required=True,
        label='I consent to SkillMatch storing my profile and resume for recruitment matching.',
    )

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email

    def clean(self):
        cleaned = super().clean()
        pw = cleaned.get('password')
        pw2 = cleaned.get('confirm_password')
        if pw and pw2 and pw != pw2:
            self.add_error('confirm_password', 'Passwords do not match.')
        if pw:
            try:
                validate_password(pw)
            except forms.ValidationError as exc:
                self.add_error('password', exc)
        return cleaned
