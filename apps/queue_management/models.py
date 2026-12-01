"""
Models for the queue-management app.

Deliberately empty: there is no separate QueueEntry model. Queue state
IS appointment state - Appointment.status already includes waiting/
called/in_session/completed/no_show (see apps.appointments.models), and
Appointment.checked_in_at (added in this milestone) is what orders the
queue. A separate QueueEntry table would just be the same state
duplicated in two places, with the two guaranteed to drift out of sync
eventually. services.py in this app operates directly on Appointment;
consumers.py broadcasts its changes over Channels.
"""
