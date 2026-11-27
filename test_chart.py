import unittest
from unittest.mock import MagicMock, patch
from datetime import date, time
from app import app

class VisitNoteTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-secret"
        self.client = self.app.test_client()

    @patch("routes.doctor.get_db_connection")
    def test_visit_note_render(self, mock_get_conn):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cursor

        mock_appt = {
            "appointment_id": 105,
            "date": date(2026, 3, 14),
            "time": time(10, 30),
            "status": "scheduled",
            "reason": "Annual physical",
            "diagnosis": "Hypertension Stage 1",
            "clinical_notes": "Assessment and plan: Continue current medication.",
            "service_id": 1,
            "doctor_id": 3,
            "office_id": 2,
            "patient_id": 21,
            "patient_first": "Jonah",
            "patient_last": "Linker",
            "office_address": "1224 W Main St",
            "service_type_name": "Annual Physical",
            "recall_interval": 6
        }

        mock_service_types = [
            {"service_id": 1, "type": "Annual Physical", "recall_interval": 6},
            {"service_id": 2, "type": "Follow-up", "recall_interval": 3}
        ]

        mock_prescriptions = [
            {"prescription_id": 8, "medication": "Vitamin D3", "dosage": "2000 IU", "duration": "daily 90 days"}
        ]

        # fetchone for appt
        mock_cursor.fetchone.return_value = mock_appt
        # fetchall for service_types and prescriptions
        mock_cursor.fetchall.side_effect = [mock_service_types, mock_prescriptions]

        with self.client.session_transaction() as sess:
            sess["user_id"] = 3
            sess["role"] = "doctor"
            sess["user_name"] = "Dr. Alice Chen"

        response = self.client.get("/doctor/visit/105")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        # Wireframe checks
        self.assertIn("Visit note", html)
        self.assertIn("Jonah Linker", html)
        self.assertIn("Appointment", html)
        self.assertIn("Visit type", html)
        self.assertIn("Mark status", html)
        self.assertIn("Diagnosis", html)
        self.assertIn("Clinical notes", html)
        self.assertIn("Assessment and plan...", html)
        self.assertIn("Prescriptions", html)
        self.assertIn("Vitamin D3", html)
        self.assertIn("2000 IU daily 90 days", html)
        self.assertIn("Follow-up interval", html)
        self.assertIn("Suggested date", html)
        self.assertIn("Save visit note", html)
        self.assertIn("Save and book follow-up", html)
        self.assertIn("Discard", html)

        print("TEST PASSED: Visit note page rendered with all wireframe fields.")

    @patch("routes.doctor.get_db_connection")
    def test_visit_note_save(self, mock_get_conn):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cursor

        mock_cursor.fetchone.return_value = {
            "patient_id": 21,
            "date": date(2026, 3, 14),
            "doctor_id": 3
        }

        with self.client.session_transaction() as sess:
            sess["user_id"] = 3
            sess["role"] = "doctor"
            sess["user_name"] = "Dr. Alice Chen"

        # Test Save visit note
        res = self.client.post("/doctor/visit/105", data={
            "action": "save",
            "status": "attended",
            "service_id": "1",
            "diagnosis": "Healthy",
            "clinical_notes": "Routine exam normal.",
            "medication": "Lisinopril",
            "dosage": "10 mg",
            "duration": "daily"
        }, follow_redirects=False)

        self.assertEqual(res.status_code, 302)
        self.assertIn("/doctor/chart/21", res.headers["Location"])
        mock_cursor.execute.assert_called()

        print("TEST PASSED: Visit note save operation succeeds and redirects to chart.")

    @patch("routes.doctor.get_db_connection")
    def test_delete_visit_prescription(self, mock_get_conn):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cursor

        with self.client.session_transaction() as sess:
            sess["user_id"] = 3
            sess["role"] = "doctor"
            sess["user_name"] = "Dr. Alice Chen"

        res = self.client.post("/doctor/visit/105/prescription/8/delete", follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertIn("/doctor/visit/105", res.headers["Location"])

        print("TEST PASSED: Visit note prescription deletion succeeds.")

if __name__ == "__main__":
    unittest.main()
