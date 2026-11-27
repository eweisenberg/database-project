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

def format_time_display(t):
    if not t:
        return ""
    if isinstance(t, str):
        try:
            parts = t.split(":")
            h = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 else 0
            period = "AM" if h < 12 else "PM"
            h_12 = 12 if h % 12 == 0 else h % 12
            return f"{h_12}:{m:02d} {period}"
        except Exception:
            return t[:5]
    if isinstance(t, timedelta):
        tot = int(t.total_seconds())
        h = (tot // 3600) % 24
        m = (tot % 3600) // 60
        period = "AM" if h < 12 else "PM"
        h_12 = 12 if h % 12 == 0 else h % 12
        return f"{h_12}:{m:02d} {period}"
    if hasattr(t, "strftime"):
        return t.strftime("%I:%M %p").lstrip("0")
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
    redirect_url = request.form.get("redirect_url", "")

    if not appointment_id or not new_status:
        flash("Invalid status update request.", "danger")
        if redirect_url:
            return redirect(redirect_url)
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

    if redirect_url:
        return redirect(redirect_url)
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
    date_param = request.args.get("date", "").strip()
    q = request.args.get("q", "").strip()
    doctor_filter = request.args.get("doctor_id", "").strip()
    status_filter = request.args.get("status", "").strip()

    if date_param:
        try:
            selected_date = datetime.strptime(date_param, "%Y-%m-%d").date()
        except ValueError:
            selected_date = date.today()
    else:
        selected_date = date.today()

    # Calculate week from Sunday to Saturday (matching wireframe)
    # Python: weekday() is Monday=0 ... Sunday=6
    days_since_sunday = (selected_date.weekday() + 1) % 7
    sunday = selected_date - timedelta(days=days_since_sunday)
    saturday = sunday + timedelta(days=6)

    prev_week_date = (sunday - timedelta(days=7)).strftime("%Y-%m-%d")
    next_week_date = (sunday + timedelta(days=7)).strftime("%Y-%m-%d")
    today_date = date.today().strftime("%Y-%m-%d")
    selected_date_str = selected_date.strftime("%Y-%m-%d")

    # Header date range: e.g. "March. 8 - 14"
    if sunday.month == saturday.month:
        header_date_range = f"{sunday.strftime('%B')} {sunday.day} - {saturday.day}"
    else:
        header_date_range = f"{sunday.strftime('%b')} {sunday.day} - {saturday.strftime('%b')} {saturday.day}"

    week_num = saturday.isocalendar()[1]

    week_days = []
    for i in range(7):
        d = sunday + timedelta(days=i)
        week_days.append({
            "date": d,
            "date_str": d.strftime("%Y-%m-%d"),
            "day_name": d.strftime("%A"),
            "short_label": d.strftime("%b %e").replace(" 0", " "),
            "is_today": (d == date.today())
        })

    # Standard 30-minute time slots from 08:00 to 17:00 (last slot is 16:30)
    time_slots = []
    for h in range(8, 17):
        for m in (0, 30):
            time_short = f"{h:02d}:{m:02d}"
            period = "AM" if h < 12 else "PM"
            h_12 = 12 if h % 12 == 0 else h % 12
            time_slots.append({
                "time_short": time_short,
                "label": time_short,
                "label_ampm": f"{h_12}:{m:02d} {period}",
                "value": f"{time_short}:00"
            })

    doctors = []
    offices = []
    patients_list = []
    service_types = []
    schedule_grid = {}

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)

        # 1. Doctors for filter & booking
        cursor.execute("SELECT doctor_id, first_name, last_name, practice FROM Doctor ORDER BY last_name ASC, first_name ASC")
        raw_docs = cursor.fetchall()
        for d in raw_docs:
            doctors.append({
                "doctor_id": d["doctor_id"],
                "name_display": format_short_doctor(d["first_name"], d["last_name"]),
                "practice": d.get("practice") or ""
            })

        # 2. Offices for booking
        cursor.execute("SELECT office_id, street_address FROM Office ORDER BY street_address ASC")
        offices = cursor.fetchall()

        # 3. Patients for booking
        cursor.execute("SELECT patient_id, first_name, last_name, phone_number, email FROM Patient ORDER BY last_name ASC, first_name ASC")
        patients_list = cursor.fetchall()

        # 4. ServiceTypes for booking
        cursor.execute("SELECT service_id, type FROM ServiceType ORDER BY type ASC")
        service_types = cursor.fetchall()

        # 5. Appointments in week range with filters
        where_clauses = ["a.date >= %s", "a.date <= %s"]
        params = [sunday.strftime("%Y-%m-%d"), saturday.strftime("%Y-%m-%d")]

        if q:
            where_clauses.append("(p.first_name LIKE %s OR p.last_name LIKE %s OR p.phone_number LIKE %s OR p.email LIKE %s)")
            qlike = f"%{q}%"
            params.extend([qlike, qlike, qlike, qlike])
        if doctor_filter:
            where_clauses.append("a.doctor_id = %s")
            params.append(doctor_filter)
        if status_filter:
            where_clauses.append("a.status = %s")
            params.append(status_filter)

        where_sql = " AND ".join(where_clauses)
        cursor.execute(
            f"""
            SELECT a.appointment_id, a.date, a.time, a.status, a.reason,
                   p.patient_id, p.first_name AS patient_first, p.last_name AS patient_last, p.phone_number, p.email,
                   d.doctor_id, d.first_name AS doc_first, d.last_name AS doc_last, d.practice,
                   o.office_id, o.street_address,
                   st.service_id, st.type AS service_type
            FROM Appointment a
            JOIN Patient p ON a.patient_id = p.patient_id
            JOIN Doctor d ON a.doctor_id = d.doctor_id
            JOIN Office o ON a.office_id = o.office_id
            LEFT JOIN ServiceType st ON a.service_id = st.service_id
            WHERE {where_sql}
            ORDER BY a.date ASC, a.time ASC
            """,
            tuple(params)
        )
        raw_appts = cursor.fetchall()
        cursor.close()
        conn.close()

        for a in raw_appts:
            d_str = a["date"].isoformat() if hasattr(a["date"], "isoformat") else str(a["date"])
            t_short = parse_time_short(a["time"])

            key = (d_str, t_short)
            if key not in schedule_grid:
                schedule_grid[key] = []

            schedule_grid[key].append({
                "appointment_id": a["appointment_id"],
                "date": d_str,
                "date_formatted": a["date"].strftime("%b %d, %Y") if hasattr(a["date"], "strftime") else str(a["date"]),
                "time_str": format_time_display(a["time"]),
                "time_short": t_short,
                "status": a["status"],
                "reason": a.get("reason") or "Routine Consultation",
                "patient_id": a["patient_id"],
                "patient_name": f"{a['patient_first']} {a['patient_last']}",
                "patient_short": format_patient_short(a["patient_first"], a["patient_last"]),
                "patient_phone": a["phone_number"],
                "patient_email": a["email"],
                "doctor_id": a["doctor_id"],
                "doctor_name": f"Dr. {a['doc_first']} {a['doc_last']}",
                "doctor_short": format_short_doctor(a["doc_first"], a["doc_last"]),
                "practice": a.get("practice") or "General Practice",
                "office_id": a["office_id"],
                "office_display": a["street_address"],
                "service_id": a.get("service_id"),
                "service_type": a.get("service_type") or "General Consultation"
            })

    except Exception as e:
        flash(f"Error loading appointment calendar: {str(e)}", "danger")

    return render_template(
        "staff/appointments.html",
        header_date_range=header_date_range,
        week_days=week_days,
        time_slots=time_slots,
        schedule_grid=schedule_grid,
        slot_options=time_slots,
        doctors=doctors,
        offices=offices,
        patients=patients_list,
        service_types=service_types,
        selected_date_str=selected_date_str,
        prev_week_date=prev_week_date,
        next_week_date=next_week_date,
        today_date=today_date,
        current_q=q,
        current_doctor_id=doctor_filter,
        current_status=status_filter
    )

@staff_bp.route("/appointments/book", methods=["POST"])
@role_required("staff")
def book_appointment():
    patient_id = request.form.get("patient_id")
    doctor_id = request.form.get("doctor_id")
    office_id = request.form.get("office_id")
    service_id = request.form.get("service_id")
    appt_date = request.form.get("date")
    appt_time = request.form.get("time")
    reason = request.form.get("reason", "").strip() or "Walk-in consultation"
    redirect_url = request.form.get("redirect_url") or url_for("staff.appointments", date=appt_date)

    if not all([patient_id, doctor_id, office_id, service_id, appt_date, appt_time]):
        flash("Please fill in all required appointment fields.", "danger")
        return redirect(redirect_url)

    if len(appt_time) == 5:
        appt_time = f"{appt_time}:00"

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO Appointment (date, time, reason, status, patient_id, service_id, doctor_id, office_id)
            VALUES (%s, %s, %s, 'scheduled', %s, %s, %s, %s)
            """,
            (appt_date, appt_time, reason, patient_id, service_id, doctor_id, office_id)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash("Appointment successfully booked!", "success")
    except mysql.connector.Error as err:
        if err.errno == 1644 or getattr(err, "sqlstate", None) == "45000":
            flash(f"Cannot book appointment: {err.msg}", "danger")
        elif err.errno == 1062:
            flash("This time slot is already booked for this provider. Please select another slot.", "danger")
        else:
            flash(f"Database error: {err.msg}", "danger")
    except Exception as e:
        flash(f"Error booking appointment: {str(e)}", "danger")

    return redirect(redirect_url)

def calculate_next_open_date(doctor_id, fully_booked_set):
    check_date = date.today()
    for _ in range(60):
        if check_date.weekday() < 5:  # Weekdays only (Mon-Fri)
            date_key = (doctor_id, check_date.isoformat())
            if date_key not in fully_booked_set:
                return check_date.strftime("%B %e").replace(" 0", " ")
        check_date += timedelta(days=1)
    return "Check Schedule"

@staff_bp.route("/practice")
@role_required("staff")
def practice():
    office_id_param = request.args.get("office_id", type=int)
    active_tab = request.args.get("tab", "office")

    offices = []
    current_office = None
    office_doctors = []
    unassigned_doctors = []
    all_specialties = []
    all_doctors_specialties = []

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor(dictionary=True)

        # 1. Fetch all offices with zip/city/state
        cursor.execute(
            """
            SELECT o.office_id, o.street_address, o.zip_code, z.city, z.state
            FROM Office o
            LEFT JOIN ZipCode z ON o.zip_code = z.zip_code
            ORDER BY o.street_address ASC
            """
        )
        offices = cursor.fetchall()

        if offices:
            if office_id_param:
                for off in offices:
                    if off["office_id"] == office_id_param:
                        current_office = off
                        break
            if not current_office:
                current_office = offices[0]

        # 2. Fetch doctors for selected office (WorksAt) + Next Open date
        if current_office:
            cursor.execute(
                """
                SELECT doctor_id, date
                FROM Appointment
                WHERE date >= CURRENT_DATE AND status != 'cancelled'
                GROUP BY doctor_id, date
                HAVING COUNT(*) >= 14
                """
            )
            booked_rows = cursor.fetchall()
            fully_booked_set = set()
            for br in booked_rows:
                d_val = br["date"]
                d_str = d_val.isoformat() if hasattr(d_val, "isoformat") else str(d_val)
                fully_booked_set.add((br["doctor_id"], d_str))

            cursor.execute(
                """
                SELECT d.doctor_id, d.first_name, d.last_name, d.practice,
                       GROUP_CONCAT(DISTINCT s.specialty_name ORDER BY s.specialty_name SEPARATOR ', ') AS specialty_display
                FROM Doctor d
                JOIN WorksAt w ON d.doctor_id = w.doctor_id
                LEFT JOIN SpecializesIn s ON d.doctor_id = s.doctor_id
                WHERE w.office_id = %s
                GROUP BY d.doctor_id, d.first_name, d.last_name, d.practice
                ORDER BY d.last_name ASC, d.first_name ASC
                """,
                (current_office["office_id"],)
            )
            raw_docs = cursor.fetchall()
            for rd in raw_docs:
                next_open_str = calculate_next_open_date(rd["doctor_id"], fully_booked_set)
                office_doctors.append({
                    "doctor_id": rd["doctor_id"],
                    "name_display": format_short_doctor(rd["first_name"], rd["last_name"]),
                    "specialty_display": rd["specialty_display"] or rd.get("practice") or "General Medicine",
                    "practice": rd.get("practice") or "",
                    "next_open": next_open_str
                })

            # Unassigned doctors for this office
            cursor.execute(
                """
                SELECT d.doctor_id, d.first_name, d.last_name, d.practice
                FROM Doctor d
                WHERE d.doctor_id NOT IN (SELECT doctor_id FROM WorksAt WHERE office_id = %s)
                ORDER BY d.last_name ASC, d.first_name ASC
                """,
                (current_office["office_id"],)
            )
            raw_unassigned = cursor.fetchall()
            for ud in raw_unassigned:
                unassigned_doctors.append({
                    "doctor_id": ud["doctor_id"],
                    "name_display": format_short_doctor(ud["first_name"], ud["last_name"]),
                    "practice": ud.get("practice") or ""
                })

        # 3. Doctor Specialties directory (Tab 2)
        cursor.execute("SELECT name, description FROM Specialty ORDER BY name ASC")
        all_specialties = cursor.fetchall()

        cursor.execute(
            """
            SELECT d.doctor_id, d.first_name, d.last_name, d.practice,
                   GROUP_CONCAT(DISTINCT s.specialty_name ORDER BY s.specialty_name SEPARATOR '||') AS raw_specs
            FROM Doctor d
            LEFT JOIN SpecializesIn s ON d.doctor_id = s.doctor_id
            GROUP BY d.doctor_id, d.first_name, d.last_name, d.practice
            ORDER BY d.last_name ASC, d.first_name ASC
            """
        )
        raw_doc_specs = cursor.fetchall()
        for rds in raw_doc_specs:
            specs = [s.strip() for s in rds["raw_specs"].split("||") if s.strip()] if rds.get("raw_specs") else []
            all_doctors_specialties.append({
                "doctor_id": rds["doctor_id"],
                "name_display": format_short_doctor(rds["first_name"], rds["last_name"]),
                "practice": rds.get("practice") or "",
                "specialties": specs
            })

        cursor.close()
        conn.close()

    except Exception as e:
        flash(f"Error loading practice management: {str(e)}", "danger")

    return render_template(
        "staff/practice.html",
        offices=offices,
        current_office=current_office,
        office_doctors=office_doctors,
        unassigned_doctors=unassigned_doctors,
        all_specialties=all_specialties,
        all_doctors_specialties=all_doctors_specialties,
        active_tab=active_tab
    )

@staff_bp.route("/practice/office/<int:office_id>/update", methods=["POST"])
@role_required("staff")
def update_office(office_id):
    street_address = request.form.get("street_address", "").strip()
    city = request.form.get("city", "").strip()
    state = request.form.get("state", "").strip().upper()
    zip_code = request.form.get("zip_code", "").strip()

    if not all([street_address, city, state, zip_code]):
        flash("Please fill in all address fields.", "danger")
        return redirect(url_for("staff.practice", office_id=office_id))

    if len(state) != 2:
        flash("State must be a 2-letter abbreviation (e.g., VA).", "danger")
        return redirect(url_for("staff.practice", office_id=office_id))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()

        cursor.execute(
            "INSERT IGNORE INTO ZipCode (zip_code, city, state) VALUES (%s, %s, %s)",
            (zip_code, city, state)
        )
        cursor.execute(
            """
            UPDATE Office
            SET street_address = %s, zip_code = %s
            WHERE office_id = %s
            """,
            (street_address, zip_code, office_id)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash("Office address updated successfully!", "success")
    except Exception as e:
        flash(f"Error updating office address: {str(e)}", "danger")

    return redirect(url_for("staff.practice", office_id=office_id))

@staff_bp.route("/practice/office/<int:office_id>/assign_doctor", methods=["POST"])
@role_required("staff")
def assign_doctor_office(office_id):
    doctor_id = request.form.get("doctor_id")
    if not doctor_id:
        flash("Please select a provider to assign.", "warning")
        return redirect(url_for("staff.practice", office_id=office_id))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO WorksAt (doctor_id, office_id) VALUES (%s, %s)",
            (doctor_id, office_id)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash("Provider successfully assigned to office location!", "success")
    except mysql.connector.Error as err:
        if err.errno == 1062:
            flash("Provider is already assigned to this location.", "info")
        else:
            flash(f"Database error: {err.msg}", "danger")
    except Exception as e:
        flash(f"Error assigning provider: {str(e)}", "danger")

    return redirect(url_for("staff.practice", office_id=office_id))

@staff_bp.route("/practice/office/<int:office_id>/remove_doctor/<int:doctor_id>", methods=["POST"])
@role_required("staff")
def remove_doctor_office(office_id, doctor_id):
    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM WorksAt WHERE doctor_id = %s AND office_id = %s",
            (doctor_id, office_id)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash("Provider unassigned from this office location.", "info")
    except Exception as e:
        flash(f"Error removing provider assignment: {str(e)}", "danger")

    return redirect(url_for("staff.practice", office_id=office_id))

@staff_bp.route("/practice/doctor/<int:doctor_id>/add_specialty", methods=["POST"])
@role_required("staff")
def add_doctor_specialty(doctor_id):
    specialty_name = request.form.get("specialty_name", "").strip()
    office_id = request.form.get("office_id", "")

    if not specialty_name:
        flash("Please select a specialty.", "warning")
        return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            "INSERT IGNORE INTO SpecializesIn (doctor_id, specialty_name) VALUES (%s, %s)",
            (doctor_id, specialty_name)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash(f"Specialty '{specialty_name}' assigned to provider!", "success")
    except Exception as e:
        flash(f"Error assigning specialty: {str(e)}", "danger")

    return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))

@staff_bp.route("/practice/doctor/<int:doctor_id>/remove_specialty", methods=["POST"])
@role_required("staff")
def remove_doctor_specialty(doctor_id):
    specialty_name = request.form.get("specialty_name", "").strip()
    office_id = request.form.get("office_id", "")

    if not specialty_name:
        return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM SpecializesIn WHERE doctor_id = %s AND specialty_name = %s",
            (doctor_id, specialty_name)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash(f"Specialty '{specialty_name}' removed from provider.", "info")
    except Exception as e:
        flash(f"Error removing specialty: {str(e)}", "danger")

    return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))

@staff_bp.route("/practice/specialty/new", methods=["POST"])
@role_required("staff")
def new_specialty():
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip() or None
    office_id = request.form.get("office_id", "")

    if not name:
        flash("Specialty name is required.", "danger")
        return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))

    try:
        conn = get_db_connection("staff")
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO Specialty (name, description) VALUES (%s, %s)",
            (name, description)
        )
        conn.commit()
        cursor.close()
        conn.close()

        flash(f"New specialty '{name}' created successfully!", "success")
    except mysql.connector.Error as err:
        if err.errno == 1062:
            flash(f"Specialty '{name}' already exists.", "warning")
        else:
            flash(f"Database error: {err.msg}", "danger")
    except Exception as e:
        flash(f"Error creating specialty: {str(e)}", "danger")

    return redirect(url_for("staff.practice", tab="specialties", office_id=office_id))
