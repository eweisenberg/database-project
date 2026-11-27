import io
import csv
import mysql.connector
from datetime import date, datetime, timedelta, time
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, Response, make_response
from werkzeug.security import generate_password_hash
from db import get_db_connection
from routes.utils import role_required, render_placeholder

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")

def format_short_doctor(first, last):
    initial = f"{first[0]}." if first else ""
    return f"Dr. {initial} {last}".strip()

def format_patient_short(first, last):
    initial = f"{first[0]}." if first else ""
    return f"{initial} {last}".strip()

def parse_time_short(t):
    if not t:
        return ""
    if isinstance(t, str):
        return t[:5]
    if isinstance(t, timedelta):
        total_seconds = int(t.total_seconds())
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        return f"{hours:02d}:{minutes:02d}"
    if isinstance(t, time):
        return t.strftime("%H:%M")
    return str(t)[:5]

@staff_bp.route("/dashboard")
@role_required("staff")
def dashboard():
    today = date.today()
    date_param = request.args.get("date", "").strip()
    office_id_param = request.args.get("office_id", "").strip()

    # Parse date or default to today
    try:
        if date_param:
            selected_date = datetime.strptime(date_param, "%Y-%m-%d").date()
        else:
            selected_date = today
    except ValueError:
        selected_date = today

    selected_date_str = selected_date.isoformat()
    today_str = today.isoformat()
    prev_date_str = (selected_date - timedelta(days=1)).isoformat()
    next_date_str = (selected_date + timedelta(days=1)).isoformat()

    # Format header: e.g. "Sat. March 14, 2026"
    formatted_date_header = selected_date.strftime("%A, %B %d, %Y").replace(" 0", " ")

    # 18 Standard 30-min time slots from 8:00 AM to 5:00 PM
    time_slots = [
        {"time": "08:00:00", "time_short": "08:00", "label": "8:00 AM"},
        {"time": "08:30:00", "time_short": "08:30", "label": "8:30 AM"},
        {"time": "09:00:00", "time_short": "09:00", "label": "9:00 AM"},
        {"time": "09:30:00", "time_short": "09:30", "label": "9:30 AM"},
        {"time": "10:00:00", "time_short": "10:00", "label": "10:00 AM"},
        {"time": "10:30:00", "time_short": "10:30", "label": "10:30 AM"},
        {"time": "11:00:00", "time_short": "11:00", "label": "11:00 AM"},
        {"time": "11:30:00", "time_short": "11:30", "label": "11:30 AM"},
        {"time": "12:00:00", "time_short": "12:00", "label": "12:00 PM"},
        {"time": "12:30:00", "time_short": "12:30", "label": "12:30 PM"},
        {"time": "13:00:00", "time_short": "13:00", "label": "1:00 PM"},
        {"time": "13:30:00", "time_short": "13:30", "label": "1:30 PM"},
        {"time": "14:00:00", "time_short": "14:00", "label": "2:00 PM"},
        {"time": "14:30:00", "time_short": "14:30", "label": "2:30 PM"},
        {"time": "15:00:00", "time_short": "15:00", "label": "3:00 PM"},
        {"time": "15:30:00", "time_short": "15:30", "label": "3:30 PM"},
        {"time": "16:00:00", "time_short": "16:00", "label": "4:00 PM"},
        {"time": "16:30:00", "time_short": "16:30", "label": "4:30 PM"},
    ]

    offices = []
    doctors = []
    schedule_grid = {}
    kpis = {
        "scheduled_count": 0,
        "checked_in_count": 0,
        "noshow_count": 0,
        "open_count": 0
    }

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)

        # 1. Fetch offices for dropdown filter
        cursor.execute(
            """
            SELECT o.office_id, o.street_address, z.city, z.state
            FROM Office o
            JOIN ZipCode z ON o.zip_code = z.zip_code
            ORDER BY z.city ASC, o.street_address ASC
            """
        )
        offices = cursor.fetchall()

        # 2. Fetch doctors for selected office (or all doctors if no office selected)
        if office_id_param:
            cursor.execute(
                """
                SELECT d.doctor_id, d.first_name, d.last_name, d.practice, w.office_id
                FROM Doctor d
                JOIN WorksAt w ON d.doctor_id = w.doctor_id
                WHERE w.office_id = %s
                ORDER BY d.last_name ASC, d.first_name ASC
                """,
                (office_id_param,)
            )
        else:
            cursor.execute(
                """
                SELECT DISTINCT d.doctor_id, d.first_name, d.last_name, d.practice
                FROM Doctor d
                JOIN WorksAt w ON d.doctor_id = w.doctor_id
                ORDER BY d.last_name ASC, d.first_name ASC
                """
            )
        raw_doctors = cursor.fetchall()
        for doc in raw_doctors:
            doctors.append({
                "doctor_id": doc["doctor_id"],
                "name_display": format_short_doctor(doc["first_name"], doc["last_name"]),
                "practice": doc.get("practice") or ""
            })

        # 3. Fetch appointments for selected date
        where_clauses = ["a.date = %s"]
        params = [selected_date_str]
        if office_id_param:
            where_clauses.append("a.office_id = %s")
            params.append(office_id_param)

        where_sql = " AND ".join(where_clauses)
        cursor.execute(
            f"""
            SELECT a.appointment_id, a.date, a.time, a.doctor_id, a.office_id, a.reason, a.status,
                   p.patient_id, p.first_name AS patient_first, p.last_name AS patient_last,
                   o.street_address, z.city, z.state
            FROM Appointment a
            JOIN Patient p ON a.patient_id = p.patient_id
            JOIN Office o ON a.office_id = o.office_id
            JOIN ZipCode z ON o.zip_code = z.zip_code
            WHERE {where_sql}
            ORDER BY a.time ASC
            """,
            tuple(params)
        )
        appts = cursor.fetchall()
        cursor.close()
        conn.close()

        # Populate schedule grid and KPI counts
        total_booked_cells = 0
        for a in appts:
            st = a["status"]
            if st == "scheduled":
                kpis["scheduled_count"] += 1
            elif st == "attended":
                kpis["checked_in_count"] += 1
            elif st == "no-show":
                kpis["noshow_count"] += 1

            if st != "cancelled":
                total_booked_cells += 1

            time_short = parse_time_short(a["time"])
            grid_key = (a["doctor_id"], time_short)
            schedule_grid[grid_key] = {
                "appointment_id": a["appointment_id"],
                "status": st,
                "reason": a.get("reason") or "Consultation",
                "patient_name": f"{a['patient_first']} {a['patient_last']}",
                "patient_short": format_patient_short(a["patient_first"], a["patient_last"]),
                "office_display": f"{a['city']}, {a['state']} ({a['street_address']})"
            }

        # Calculate Open Slots KPI: total doctor daily slots minus booked
        total_capacity = len(doctors) * len(time_slots)
        kpis["open_count"] = max(0, total_capacity - total_booked_cells)

    except Exception as e:
        flash(f"Error loading front desk dashboard: {str(e)}", "danger")

    return render_template(
        "staff/dashboard.html",
        formatted_date_header=formatted_date_header,
        selected_date_str=selected_date_str,
        today_str=today_str,
        prev_date_str=prev_date_str,
        next_date_str=next_date_str,
        selected_office_id=office_id_param,
        offices=offices,
        doctors=doctors,
        time_slots=time_slots,
        schedule_grid=schedule_grid,
        kpis=kpis
    )

@staff_bp.route("/update_appointment_status", methods=["POST"])
@role_required("staff")
def update_appointment_status():
    appointment_id = request.form.get("appointment_id")
    new_status = request.form.get("status")
    redirect_date = request.form.get("redirect_date", "")
    redirect_office = request.form.get("redirect_office_id", "")

    if not appointment_id or not new_status:
        flash("Invalid status update request.", "danger")
        return redirect(url_for("staff.dashboard", date=redirect_date, office_id=redirect_office))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE Appointment
            SET status = %s
            WHERE appointment_id = %s
            """,
            (new_status, appointment_id)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash(f"Appointment status updated to '{new_status}'.", "success")
    except Exception as e:
        flash(f"Error updating appointment status: {str(e)}", "danger")

    return redirect(url_for("staff.dashboard", date=redirect_date, office_id=redirect_office))

@staff_bp.route("/patients")
@role_required("staff")
def patients():
    tab = request.args.get("tab", "directory")
    q = request.args.get("q", "").strip()
    insurance_filter = request.args.get("insurance", "").strip()
    doctor_filter = request.args.get("doctor_id", "").strip()

    page = request.args.get("page", 1, type=int)
    if page < 1:
        page = 1
    per_page = 25

    patients_list = []
    total_patients = 0
    overdue_patients = []
    insurance_providers = []
    doctors = []

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)

        # 1. Distinct insurance providers for dropdown
        cursor.execute("SELECT DISTINCT insurance FROM Patient WHERE insurance IS NOT NULL AND insurance != '' ORDER BY insurance ASC")
        insurance_providers = [r["insurance"] for r in cursor.fetchall()]

        # 2. Doctors for provider filter dropdown
        cursor.execute("SELECT doctor_id, first_name, last_name, practice FROM Doctor ORDER BY last_name ASC, first_name ASC")
        raw_docs = cursor.fetchall()
        for d in raw_docs:
            doctors.append({
                "doctor_id": d["doctor_id"],
                "name_display": format_short_doctor(d["first_name"], d["last_name"]),
                "practice": d.get("practice") or ""
            })

        # 3. Patient Directory filters & count
        where_clauses = ["1=1"]
        params = []
        if q:
            where_clauses.append("(p.first_name LIKE %s OR p.last_name LIKE %s OR p.phone_number LIKE %s OR p.email LIKE %s)")
            qlike = f"%{q}%"
            params.extend([qlike, qlike, qlike, qlike])
        if insurance_filter:
            where_clauses.append("p.insurance = %s")
            params.append(insurance_filter)
        if doctor_filter:
            where_clauses.append("p.patient_id IN (SELECT patient_id FROM Appointment WHERE doctor_id = %s)")
            params.append(doctor_filter)

        where_sql = " AND ".join(where_clauses)

        cursor.execute(f"SELECT COUNT(*) AS cnt FROM Patient p WHERE {where_sql}", tuple(params))
        total_patients = cursor.fetchone()["cnt"]

        offset = (page - 1) * per_page
        cursor.execute(
            f"""
            SELECT p.patient_id, p.first_name, p.last_name, p.phone_number, p.email, p.insurance,
                   (
                       SELECT CONCAT(DATE_FORMAT(a1.date, '%M %e'), ' - ', CASE WHEN MINUTE(a1.time) = 0 THEN TRIM(TIME_FORMAT(a1.time, '%l %p')) ELSE TRIM(TIME_FORMAT(a1.time, '%l:%i %p')) END)
                       FROM Appointment a1
                       WHERE a1.patient_id = p.patient_id AND a1.status = 'scheduled' AND a1.date >= CURRENT_DATE
                       ORDER BY a1.date ASC, a1.time ASC
                       LIMIT 1
                   ) AS next_appt_str,
                   (
                       SELECT DATE_FORMAT(MAX(a2.date), '%M %e')
                       FROM Appointment a2
                       WHERE a2.patient_id = p.patient_id AND a2.status = 'attended'
                   ) AS last_seen_str
            FROM Patient p
            WHERE {where_sql}
            ORDER BY p.last_name ASC, p.first_name ASC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [per_page, offset])
        )
        patients_list = cursor.fetchall()

        # 4. Overdue Patients Query
        cursor.execute(
            """
            SELECT p.patient_id, p.first_name, p.last_name, p.phone_number, p.email,
                   st.type AS service_type, st.recall_interval,
                   MAX(a.date) AS last_visit_date,
                   DATE_ADD(MAX(a.date), INTERVAL st.recall_interval MONTH) AS overdue_since
            FROM Patient p
            JOIN Appointment a ON p.patient_id = a.patient_id
            JOIN ServiceType st ON a.service_id = st.service_id
            WHERE a.status = 'attended'
            GROUP BY p.patient_id, p.first_name, p.last_name, p.phone_number, p.email, st.type, st.recall_interval
            HAVING DATE_ADD(MAX(a.date), INTERVAL st.recall_interval MONTH) < CURRENT_DATE
            ORDER BY overdue_since ASC
            """
        )
        raw_overdue = cursor.fetchall()
        cursor.close()
        conn.close()

        for ro in raw_overdue:
            lv_date = ro["last_visit_date"]
            lv_str = lv_date.strftime("%b %d, %Y") if hasattr(lv_date, "strftime") else str(lv_date)
            os_date = ro["overdue_since"]
            os_str = os_date.strftime("%b %d, %Y") if hasattr(os_date, "strftime") else str(os_date)
            overdue_patients.append({
                "patient_id": ro["patient_id"],
                "first_name": ro["first_name"],
                "last_name": ro["last_name"],
                "phone_number": ro["phone_number"],
                "email": ro["email"],
                "service_type": ro["service_type"],
                "recall_interval": ro["recall_interval"],
                "last_visit_str": lv_str,
                "overdue_since_str": os_str
            })

    except Exception as e:
        flash(f"Error loading patients: {str(e)}", "danger")

    total_pages = max(1, (total_patients + per_page - 1) // per_page)

    return render_template(
        "staff/patients.html",
        active_tab=tab,
        patients=patients_list,
        total_patients=total_patients,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        overdue_patients=overdue_patients,
        insurance_providers=insurance_providers,
        doctors=doctors,
        current_q=q,
        current_insurance=insurance_filter,
        current_doctor_id=doctor_filter,
        min=min,
        max=max
    )

@staff_bp.route("/export_overdue")
@role_required("staff")
def export_overdue_csv():
    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT p.patient_id, p.first_name, p.last_name, p.phone_number, p.email,
                   st.type AS service_type, st.recall_interval,
                   MAX(a.date) AS last_visit_date,
                   DATE_ADD(MAX(a.date), INTERVAL st.recall_interval MONTH) AS overdue_since
            FROM Patient p
            JOIN Appointment a ON p.patient_id = a.patient_id
            JOIN ServiceType st ON a.service_id = st.service_id
            WHERE a.status = 'attended'
            GROUP BY p.patient_id, p.first_name, p.last_name, p.phone_number, p.email, st.type, st.recall_interval
            HAVING DATE_ADD(MAX(a.date), INTERVAL st.recall_interval MONTH) < CURRENT_DATE
            ORDER BY overdue_since ASC
            """
        )
        rows = cursor.fetchall()
        cursor.close()
        conn.close()

        si = io.StringIO()
        cw = csv.writer(si)
        cw.writerow(["Patient ID", "First Name", "Last Name", "Phone Number", "Email", "Service Type", "Recall Interval (Months)", "Last Visit Date", "Overdue Since"])
        for r in rows:
            cw.writerow([
                r["patient_id"],
                r["first_name"],
                r["last_name"],
                r["phone_number"],
                r["email"],
                r["service_type"],
                r["recall_interval"],
                r["last_visit_date"],
                r["overdue_since"]
            ])

        response = make_response(si.getvalue())
        response.headers["Content-Disposition"] = "attachment; filename=overdue_patients.csv"
        response.headers["Content-Type"] = "text/csv"
        return response

    except Exception as e:
        flash(f"Error generating CSV export: {str(e)}", "danger")
        return redirect(url_for("staff.patients", tab="outreach"))

@staff_bp.route("/send_outreach", methods=["POST"])
@role_required("staff")
def send_outreach_campaign():
    staff_id = session.get("user_id")
    template = request.form.get("template", "").strip()
    patient_ids = request.form.getlist("patient_ids")

    if not template or not patient_ids:
        flash("Please provide a message template and select at least one recipient.", "warning")
        return redirect(url_for("staff.patients", tab="outreach"))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()

        cursor.execute(
            """
            INSERT INTO Message (template, date, time, staff_id)
            VALUES (%s, CURRENT_DATE, CURRENT_TIME, %s)
            """,
            (template, staff_id)
        )
        message_id = cursor.lastrowid

        receives_data = [(message_id, int(pid)) for pid in patient_ids]
        cursor.executemany(
            "INSERT INTO Receives (message_id, patient_id) VALUES (%s, %s)",
            receives_data
        )

        conn.commit()
        cursor.close()
        conn.close()

        flash(f"Outreach campaign successfully sent to {len(patient_ids)} patients!", "success")
    except Exception as e:
        flash(f"Error launching campaign: {str(e)}", "danger")

    return redirect(url_for("staff.patients", tab="outreach"))

@staff_bp.route("/patients/new", methods=["GET", "POST"])
@role_required("staff")
def new_patient():
    if request.method == "POST":
        first_name = request.form.get("first_name", "").strip()
        last_name = request.form.get("last_name", "").strip()
        dob = request.form.get("dob", "").strip()
        gender = request.form.get("gender", "").strip()
        phone_number = request.form.get("phone_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "").strip()
        street_address = request.form.get("street_address", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip().upper()
        zip_code = request.form.get("zip_code", "").strip()
        insurance = request.form.get("insurance", "").strip() or None
        member_id = request.form.get("member_id", "").strip() or None
        emergency_contact = request.form.get("emergency_contact", "").strip() or None

        if not all([first_name, last_name, dob, gender, phone_number, email, street_address, city, state, zip_code, password]):
            flash("Please fill in all required fields, including password.", "danger")
            return render_template(
                "staff/patient_form.html",
                title="Register New Patient",
                action_url=url_for("staff.new_patient"),
                submit_text="Save Changes",
                is_new=True,
                patient=request.form
            )

        if len(state) != 2:
            flash("State must be a 2-letter abbreviation (e.g., VA).", "danger")
            return render_template(
                "staff/patient_form.html",
                title="Register New Patient",
                action_url=url_for("staff.new_patient"),
                submit_text="Save Changes",
                is_new=True,
                patient=request.form
            )

        password_hash = generate_password_hash(password)

        try:
            conn = get_db_connection("staff")
            cursor = conn.cursor()

            cursor.execute(
                "INSERT IGNORE INTO ZipCode (zip_code, city, state) VALUES (%s, %s, %s)",
                (zip_code, city, state)
            )

            cursor.execute(
                """
                INSERT INTO Patient (first_name, last_name, phone_number, email, insurance, gender, street_address, zip_code, password_hash, dob, member_id, emergency_contact)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (first_name, last_name, phone_number, email, insurance, gender, street_address, zip_code, password_hash, dob, member_id, emergency_contact)
            )
            conn.commit()
            cursor.close()
            conn.close()

            flash(f"Patient {first_name} {last_name} registered successfully!", "success")
            return redirect(url_for("staff.patients"))

        except mysql.connector.Error as err:
            if err.errno == 1062:
                flash("A patient with this email or phone number already exists.", "danger")
            else:
                flash(f"Database error: {err.msg}", "danger")
            return render_template(
                "staff/patient_form.html",
                title="Register New Patient",
                action_url=url_for("staff.new_patient"),
                submit_text="Save Changes",
                is_new=True,
                patient=request.form
            )
        except Exception as e:
            flash(f"Unexpected error: {str(e)}", "danger")
            return render_template(
                "staff/patient_form.html",
                title="Register New Patient",
                action_url=url_for("staff.new_patient"),
                submit_text="Save Changes",
                is_new=True,
                patient=request.form
            )

    return render_template(
        "staff/patient_form.html",
        title="Register New Patient",
        action_url=url_for("staff.new_patient"),
        submit_text="Save Changes",
        is_new=True,
        patient=None
    )

@staff_bp.route("/patients/<int:patient_id>/edit", methods=["GET", "POST"])
@role_required("staff")
def edit_patient(patient_id):
    if request.method == "POST":
        first_name = request.form.get("first_name", "").strip()
        last_name = request.form.get("last_name", "").strip()
        dob = request.form.get("dob", "").strip()
        gender = request.form.get("gender", "").strip()
        phone_number = request.form.get("phone_number", "").strip()
        email = request.form.get("email", "").strip().lower()
        street_address = request.form.get("street_address", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip().upper()
        zip_code = request.form.get("zip_code", "").strip()
        insurance = request.form.get("insurance", "").strip() or None
        member_id = request.form.get("member_id", "").strip() or None
        emergency_contact = request.form.get("emergency_contact", "").strip() or None

        if not all([first_name, last_name, dob, gender, phone_number, email, street_address, city, state, zip_code]):
            flash("Please fill in all required fields.", "danger")
            return redirect(url_for("staff.edit_patient", patient_id=patient_id))

        try:
            conn = get_db_connection("staff")
            cursor = conn.cursor()

            cursor.execute(
                "INSERT IGNORE INTO ZipCode (zip_code, city, state) VALUES (%s, %s, %s)",
                (zip_code, city, state)
            )

            cursor.execute(
                """
                UPDATE Patient
                SET first_name = %s, last_name = %s, phone_number = %s, email = %s,
                    insurance = %s, gender = %s, street_address = %s, zip_code = %s,
                    dob = %s, member_id = %s, emergency_contact = %s
                WHERE patient_id = %s
                """,
                (first_name, last_name, phone_number, email, insurance, gender, street_address, zip_code, dob, member_id, emergency_contact, patient_id)
            )
            conn.commit()
            cursor.close()
            conn.close()

            flash(f"Patient {first_name} {last_name} updated successfully!", "success")
            return redirect(url_for("staff.patients"))

        except mysql.connector.Error as err:
            if err.errno == 1062:
                flash("A patient with this email or phone number already exists.", "danger")
            else:
                flash(f"Database error: {err.msg}", "danger")
            return redirect(url_for("staff.edit_patient", patient_id=patient_id))
        except Exception as e:
            flash(f"Error updating patient: {str(e)}", "danger")
            return redirect(url_for("staff.edit_patient", patient_id=patient_id))

    patient_data = None
    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT p.*, z.city, z.state
            FROM Patient p
            LEFT JOIN ZipCode z ON p.zip_code = z.zip_code
            WHERE p.patient_id = %s
            """,
            (patient_id,)
        )
        patient_data = cursor.fetchone()
        cursor.close()
        conn.close()

        if patient_data and patient_data.get("dob"):
            patient_data["dob_iso"] = patient_data["dob"].isoformat() if hasattr(patient_data["dob"], "isoformat") else str(patient_data["dob"])
    except Exception as e:
        flash(f"Error loading patient record: {str(e)}", "danger")

    if not patient_data:
        flash("Patient not found.", "danger")
        return redirect(url_for("staff.patients"))

    return render_template(
        "staff/patient_form.html",
        title=f"Edit Patient: {patient_data['first_name']} {patient_data['last_name']}",
        action_url=url_for("staff.edit_patient", patient_id=patient_id),
        submit_text="Save Changes",
        is_new=False,
        patient=patient_data
    )

@staff_bp.route("/patients/<int:patient_id>/delete", methods=["POST"])
@role_required("staff")
def delete_patient(patient_id):
    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()

        cursor.execute("DELETE FROM Receives WHERE patient_id = %s", (patient_id,))
        cursor.execute("DELETE FROM Appointment WHERE patient_id = %s", (patient_id,))
        cursor.execute("DELETE FROM Patient WHERE patient_id = %s", (patient_id,))
        conn.commit()
        cursor.close()
        conn.close()

        flash("Patient record successfully removed from the practice.", "info")
    except Exception as e:
        flash(f"Error deleting patient record: {str(e)}", "danger")

    return redirect(url_for("staff.patients"))

@staff_bp.route("/appointments")
@role_required("staff")
def appointments():
    return render_placeholder("Appointments Calendar")

@staff_bp.route("/practice")
@role_required("staff")
def practice():
    return render_placeholder("Practice Management")
