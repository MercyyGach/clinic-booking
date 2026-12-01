"""
Staff-initiated patient registration (a doctor, receptionist, or admin
registering a walk-in directly). Same pattern as StaffCreationForm: the
account gets an unusable password and the patient sets their own via
the emailed link - nobody on staff ever knows or sets it.
"""
from django import forms

from apps.accounts.models import User


class StaffPatientCreationForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    phone_number = forms.CharField(max_length=20, required=False)
    date_of_birth = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean_username(self):
        value = self.cleaned_data["username"]
        if User.objects.filter(username=value).exists():
            raise forms.ValidationError("That username is already taken.")
        return value
