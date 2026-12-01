from rest_framework import serializers

from .models import Consultation, FirstVisitIntake, FollowUpNote, MedicationRecord


class FirstVisitIntakeSerializer(serializers.ModelSerializer):
    class Meta:
        model = FirstVisitIntake
        fields = [
            "presenting_complaint", "medical_history", "current_medications",
            "allergies", "assessment", "treatment_plan",
        ]


class FollowUpNoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = FollowUpNote
        fields = [
            "reason_for_follow_up", "progress_since_previous", "current_symptoms",
            "updated_observations", "medication_changes",
        ]


class MedicationRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = MedicationRecord
        fields = ["id", "name", "dosage", "frequency", "route", "instructions", "start_date", "end_date"]
        read_only_fields = ["id"]


class ConsultationSerializer(serializers.ModelSerializer):
    first_visit_intake = FirstVisitIntakeSerializer(read_only=True)
    follow_up_note = FollowUpNoteSerializer(read_only=True)
    medications = MedicationRecordSerializer(many=True, read_only=True)
    patient_name = serializers.CharField(source="appointment.patient.user.get_full_name", read_only=True)
    doctor_name = serializers.CharField(source="appointment.doctor.user.get_full_name", read_only=True)

    class Meta:
        model = Consultation
        fields = [
            "id", "appointment", "patient_name", "doctor_name", "is_follow_up",
            "previous_consultation", "started_at", "ended_at", "recommendations",
            "follow_up_required", "first_visit_intake", "follow_up_note", "medications",
        ]
        read_only_fields = [
            "id", "appointment", "is_follow_up", "previous_consultation", "started_at",
        ]
