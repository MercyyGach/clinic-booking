from rest_framework import serializers

from .models import Department, Doctor, Specialty


class SpecialtySerializer(serializers.ModelSerializer):
    class Meta:
        model = Specialty
        fields = ["id", "name"]


class DoctorListSerializer(serializers.ModelSerializer):
    """
    Patient-facing doctor listing for the booking flow. Deliberately
    thin - name, department, specialties. Never includes schedule
    internals, leave records, or anything beyond what a patient needs to
    pick a doctor; the slots endpoint (apps.appointments) is what
    actually reveals availability, one doctor/date at a time.
    """
    name = serializers.SerializerMethodField()
    department = serializers.CharField(source="department.name")
    specialties = SpecialtySerializer(many=True)

    class Meta:
        model = Doctor
        fields = ["id", "name", "department", "specialties"]

    def get_name(self, obj):
        return obj.user.get_full_name() or obj.user.username


class DoctorApplicationSerializer(serializers.ModelSerializer):
    """
    Superadmin-facing - deliberately the OPPOSITE of DoctorListSerializer's
    minimalism. A superadmin reviewing an application needs the actual
    professional details (registration number, qualifications, years of
    experience) to make a real decision, plus contact info to verify them
    independently if needed.
    """
    name = serializers.SerializerMethodField()
    email = serializers.EmailField(source="user.email")
    department = serializers.CharField(source="department.name")

    class Meta:
        model = Doctor
        fields = [
            "id", "name", "email", "department", "medical_registration_number",
            "qualifications", "years_of_experience", "created_at",
        ]

    def get_name(self, obj):
        return obj.user.get_full_name() or obj.user.username
