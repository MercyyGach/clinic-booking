from rest_framework import serializers

from apps.doctors.models import Doctor

from .models import Appointment, AppointmentType


class AppointmentTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppointmentType
        fields = ["id", "name", "default_duration_minutes"]


class SlotSerializer(serializers.Serializer):
    start_time = serializers.DateTimeField()
    end_time = serializers.DateTimeField()


class AppointmentSerializer(serializers.ModelSerializer):
    doctor_name = serializers.CharField(source="doctor.user.get_full_name", read_only=True)
    appointment_type_name = serializers.CharField(source="appointment_type.name", read_only=True)

    class Meta:
        model = Appointment
        fields = [
            "id", "doctor", "doctor_name", "appointment_type", "appointment_type_name",
            "start_time", "end_time", "status", "created_at",
        ]
        read_only_fields = ["id", "status", "created_at"]


class BookAppointmentSerializer(serializers.Serializer):
    doctor_id = serializers.PrimaryKeyRelatedField(queryset=Doctor.objects.all(), source="doctor")
    appointment_type_id = serializers.PrimaryKeyRelatedField(
        queryset=AppointmentType.objects.filter(is_active=True), source="appointment_type"
    )
    start_time = serializers.DateTimeField()


class RescheduleAppointmentSerializer(serializers.Serializer):
    new_start_time = serializers.DateTimeField()
