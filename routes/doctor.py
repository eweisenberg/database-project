import mysql.connector
from datetime import date, datetime, timedelta, time
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from db import get_db_connection
from routes.utils import role_required, render_placeholder

doctor_bp = Blueprint("doctor", __name__, url_prefix="/doctor")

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

def get_doctor_time_slots():
    slots = []
    for h in range(8, 17):
        for m in (0, 30):
            time_short = f"{h:02d}:{m:02d}"
            h_12 = 12 if h % 12 == 0 else h % 12
            display_time = f"{h_12}:{m:02d}"
            period = "AM" if h < 12 else "PM"
            slots.append({
                "time_short": time_short,
                "display_time": display_time,
                "label": f"{h_12}:{m:02d} {period}",
                "value": f"{time_short}:00"
            })
    return slots

@doctor_bp.route("/dashboard")
@role_required("doctor")
def dashboard():
    doctor_id = session.get("user_id")
    active_view = request.args.get("view", "day").lower()
    if active_view not in ("day", "week"):
        active_view = "day"

    date_param = request.args.get("date", "").strip()
    if date_param:
        try:
            selected_date = datetime.strptime(date_param, "%Y-%m-%d").date()
        except ValueError:
            selected_date = date.today()
    else:
        selected_date = date.today()

    selected_date_str = selected_date.strftime("%Y-%m-%d")
    today_date_str = date.today().strftime("%Y-%m-%d")
    time_slots = get_doctor_time_slots()

    day_appointments_by_time = {}
    week_appointments_by_time = {}
    total_appointments = 0
    open_slots = len(time_slots)
    no_shows = 0

    header_title = ""
    prev_date_str = ""
    next_date_str = ""
    week_days = []

    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor(dictionary=True)

        if active_view == "day":
            header_title = selected_date.strftime("%a, %b %d, %Y")
            prev_date_str = (selected_date - timedelta(days=1)).strftime("%Y-%m-%d")
            next_date_str = (selected_date + timedelta(days=1)).strftime("%Y-%m-%d")

            cursor.execute(
                """
                SELECT a.appointment_id, a.date, a.time, a.status, a.reason,
                       p.patient_id, p.first_name AS patient_first, p.last_name AS patient_last,
                       p.phone_number, p.email, o.office_id, o.street_address,
                       st.service_id, st.type AS service_type
                FROM Appointment a
                JOIN Patient p ON a.patient_id = p.patient_id
                JOIN Office o ON a.office_id = o.office_id
                LEFT JOIN ServiceType st ON a.service_id = st.service_id
                WHERE a.doctor_id = %s AND a.date = %s
                ORDER BY a.time ASC
                """,
                (doctor_id, selected_date_str)
            )
            raw_appts = cursor.fetchall()
            for a in raw_appts:
                t_short = parse_time_short(a["time"])
                appt_info = {
                    "appointment_id": a["appointment_id"],
                    "date": selected_date_str,
                    "time_short": t_short,
                    "time_display": format_time_display(a["time"]),
                    "status": a["status"],
                    "reason": a.get("reason") or "Consultation",
                    "patient_id": a["patient_id"],
                    "patient_name": f"{a['patient_first']} {a['patient_last']}",
                    "patient_short": format_patient_short(a["patient_first"], a["patient_last"]),
                    "office_display": a["street_address"],
                    "service_type": a.get("service_type") or "General"
                }
                day_appointments_by_time[t_short] = appt_info

                if a["status"] != "cancelled":
                    total_appointments += 1
                if a["status"] == "no-show":
                    no_shows += 1

            open_slots = max(0, len(time_slots) - total_appointments)

        else:
            # Week View
            days_since_sunday = (selected_date.weekday() + 1) % 7
            sunday = selected_date - timedelta(days=days_since_sunday)
            saturday = sunday + timedelta(days=6)

            prev_date_str = (sunday - timedelta(days=7)).strftime("%Y-%m-%d")
            next_date_str = (sunday + timedelta(days=7)).strftime("%Y-%m-%d")

            if sunday.month == saturday.month:
                header_title = f"{sunday.strftime('%B')} {sunday.day} - {saturday.day}, {saturday.year}"
            else:
                header_title = f"{sunday.strftime('%b %e').strip()} - {saturday.strftime('%b %e').strip()}, {saturday.year}"

            for i in range(7):
                d = sunday + timedelta(days=i)
                week_days.append({
                    "date": d,
                    "date_str": d.strftime("%Y-%m-%d"),
                    "day_name": d.strftime("%A"),
                    "short_label": d.strftime("%b %e").strip(),
                    "is_today": (d == date.today())
                })

            cursor.execute(
                """
                SELECT a.appointment_id, a.date, a.time, a.status, a.reason,
                       p.patient_id, p.first_name AS patient_first, p.last_name AS patient_last,
                       p.phone_number, p.email, o.office_id, o.street_address,
                       st.service_id, st.type AS service_type
                FROM Appointment a
                JOIN Patient p ON a.patient_id = p.patient_id
                JOIN Office o ON a.office_id = o.office_id
                LEFT JOIN ServiceType st ON a.service_id = st.service_id
                WHERE a.doctor_id = %s AND a.date >= %s AND a.date <= %s
                ORDER BY a.date ASC, a.time ASC
                """,
                (doctor_id, sunday.strftime("%Y-%m-%d"), saturday.strftime("%Y-%m-%d"))
            )
            raw_appts = cursor.fetchall()
            for a in raw_appts:
                d_str = a["date"].isoformat() if hasattr(a["date"], "isoformat") else str(a["date"])
                t_short = parse_time_short(a["time"])
                key = (d_str, t_short)
                week_appointments_by_time[key] = {
                    "appointment_id": a["appointment_id"],
                    "date": d_str,
                    "time_short": t_short,
                    "status": a["status"],
                    "reason": a.get("reason") or "Consultation",
                    "patient_id": a["patient_id"],
                    "patient_name": f"{a['patient_first']} {a['patient_last']}",
                    "patient_short": format_patient_short(a["patient_first"], a["patient_last"]),
                    "office_display": a["street_address"]
                }
                if a["status"] != "cancelled":
                    total_appointments += 1

        cursor.close()
        conn.close()

    except Exception as e:
        flash(f"Error loading doctor schedule: {str(e)}", "danger")

    return render_template(
        "doctor/dashboard.html",
        active_view=active_view,
        header_title=header_title,
        selected_date_str=selected_date_str,
        today_date_str=today_date_str,
        prev_date_str=prev_date_str,
        next_date_str=next_date_str,
        time_slots=time_slots,
        day_appointments_by_time=day_appointments_by_time,
        week_appointments_by_time=week_appointments_by_time,
        week_days=week_days,
        total_appointments=total_appointments,
        open_slots=open_slots,
        no_shows=no_shows
    )

@doctor_bp.route("/chart/<int:patient_id>")
@role_required("doctor")
def patient_chart(patient_id):
    patient = None
    today_appt = None
    target_appt = None
    prescriptions = []
    notes_history = []
    all_appts = []

    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor(dictionary=True)

        # 1. Fetch patient demographics
        cursor.execute(
            """
            SELECT p.patient_id, p.first_name, p.last_name, p.phone_number, p.email,
                   p.dob, p.gender, p.street_address, p.zip_code, p.insurance,
                   p.member_id, p.emergency_contact,
                   z.city, z.state
            FROM Patient p
            LEFT JOIN ZipCode z ON p.zip_code = z.zip_code
            WHERE p.patient_id = %s
            """,
            (patient_id,)
        )
        patient = cursor.fetchone()

        if not patient:
            cursor.close()
            conn.close()
            flash(f"Patient #{patient_id} not found.", "warning")
            return redirect(url_for("doctor.dashboard"))

        # Calculate age and format DOB
        dob = patient.get("dob")
        age = None
        dob_formatted = ""
        if dob:
            if hasattr(dob, "year"):
                today = date.today()
                age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
                dob_formatted = dob.strftime("%m/%d/%Y")
            else:
                dob_formatted = str(dob)

        patient["age"] = age if age is not None else "N/A"
        patient["dob_formatted"] = dob_formatted if dob_formatted else "Not specified"
        patient["patient_short"] = format_patient_short(patient.get("first_name"), patient.get("last_name"))
        patient["patient_num"] = f"{patient['patient_id']:04d}" if isinstance(patient["patient_id"], int) else str(patient["patient_id"])

        # 2. Fetch all appointments for this patient
        cursor.execute(
            """
            SELECT a.appointment_id, a.date, a.time, a.status, a.reason,
                   a.diagnosis, a.clinical_notes,
                   o.office_id, o.street_address AS office_address, z.city AS office_city, z.state AS office_state,
                   d.doctor_id, d.first_name AS doc_first, d.last_name AS doc_last
            FROM Appointment a
            LEFT JOIN Office o ON a.office_id = o.office_id
            LEFT JOIN ZipCode z ON o.zip_code = z.zip_code
            LEFT JOIN Doctor d ON a.doctor_id = d.doctor_id
            WHERE a.patient_id = %s
            ORDER BY a.date DESC, a.time DESC
            """,
            (patient_id,)
        )
        all_appts = cursor.fetchall()

        # Check for today's appointment
        today_date = date.today()
        for a in all_appts:
            a_date = a["date"]
            if hasattr(a_date, "isoformat"):
                is_today = (a_date == today_date)
            else:
                is_today = (str(a_date) == today_date.strftime("%Y-%m-%d"))

            if is_today and a["status"] != "cancelled":
                today_appt = a
                today_appt["time_display"] = format_time_display(a["time"])
                today_appt["office_display"] = a.get("office_address") or "Clinic"
                break

        # Determine target appointment for "+ Add visit note" & "Reason for Visit"
        if today_appt:
            target_appt = today_appt
        else:
            # Check for upcoming non-cancelled appointment
            upcoming = [a for a in all_appts if (hasattr(a["date"], "isoformat") and a["date"] >= today_date or str(a["date"]) >= today_date.strftime("%Y-%m-%d")) and a["status"] != "cancelled"]
            if upcoming:
                target_appt = upcoming[-1] # closest upcoming
            elif all_appts:
                target_appt = all_appts[0] # most recent

        if target_appt and "time_display" not in target_appt:
            target_appt["time_display"] = format_time_display(target_appt["time"])
            target_appt["office_display"] = target_appt.get("office_address") or "Clinic"

        # 3. Prescriptions for this patient
        cursor.execute(
            """
            SELECT p.prescription_id, p.medication, p.dosage, p.duration, p.appointment_id,
                   a.date AS appt_date
            FROM Prescription p
            JOIN Appointment a ON p.appointment_id = a.appointment_id
            WHERE a.patient_id = %s
            ORDER BY p.prescription_id DESC
            """,
            (patient_id,)
        )
        prescriptions = cursor.fetchall()

        # 4. Clinical notes & diagnosis history
        for a in all_appts:
            if a.get("clinical_notes") or a.get("diagnosis"):
                v_date = a["date"]
                date_disp = v_date.strftime("%b %d, %Y") if hasattr(v_date, "strftime") else str(v_date)
                doc_name = f"Dr. {a.get('doc_first', '')} {a.get('doc_last', '')}".strip()
                notes_history.append({
                    "appointment_id": a["appointment_id"],
                    "date_display": date_disp,
                    "doctor": doc_name,
                    "diagnosis": a.get("diagnosis"),
                    "clinical_notes": a.get("clinical_notes")
                })

        cursor.close()
        conn.close()

    except Exception as e:
        flash(f"Error loading patient chart: {str(e)}", "danger")

    return render_template(
        "doctor/chart.html",
        patient=patient,
        today_appt=today_appt,
        target_appt=target_appt,
        prescriptions=prescriptions,
        notes_history=notes_history,
        all_appts=all_appts
    )

@doctor_bp.route("/chart/<int:patient_id>/prescription/add", methods=["POST"])
@role_required("doctor")
def add_prescription(patient_id):
    medication = request.form.get("medication", "").strip()
    dosage = request.form.get("dosage", "").strip()
    duration = request.form.get("duration", "").strip()
    appointment_id = request.form.get("appointment_id", "").strip()

    if not medication or not dosage or not duration:
        flash("Please provide medication name, dosage, and duration.", "warning")
        return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor(dictionary=True)

        # If appointment_id is not provided, associate with patient's latest appointment
        if not appointment_id:
            cursor.execute(
                "SELECT appointment_id FROM Appointment WHERE patient_id = %s ORDER BY date DESC, time DESC LIMIT 1",
                (patient_id,)
            )
            appt_row = cursor.fetchone()
            if appt_row:
                appointment_id = appt_row["appointment_id"]
            else:
                cursor.close()
                conn.close()
                flash("Cannot prescribe medication: Patient has no recorded appointments to associate with.", "danger")
                return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

        cursor.execute(
            """
            INSERT INTO Prescription (medication, dosage, duration, appointment_id)
            VALUES (%s, %s, %s, %s)
            """,
            (medication, dosage, duration, appointment_id)
        )
        conn.commit()
        cursor.close()
        conn.close()
        flash(f"Prescription for {medication} added successfully.", "success")
    except Exception as e:
        flash(f"Error adding prescription: {str(e)}", "danger")

    return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

@doctor_bp.route("/chart/<int:patient_id>/prescription/<int:prescription_id>/edit", methods=["POST"])
@role_required("doctor")
def edit_prescription(patient_id, prescription_id):
    medication = request.form.get("medication", "").strip()
    dosage = request.form.get("dosage", "").strip()
    duration = request.form.get("duration", "").strip()

    if not medication or not dosage or not duration:
        flash("Please provide medication name, dosage, and duration.", "warning")
        return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE Prescription
            SET medication = %s, dosage = %s, duration = %s
            WHERE prescription_id = %s
            """,
            (medication, dosage, duration, prescription_id)
        )
        conn.commit()
        cursor.close()
        conn.close()
        flash("Prescription updated successfully.", "success")
    except Exception as e:
        flash(f"Error updating prescription: {str(e)}", "danger")

    return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

@doctor_bp.route("/chart/<int:patient_id>/prescription/<int:prescription_id>/delete", methods=["POST"])
@role_required("doctor")
def delete_prescription(patient_id, prescription_id):
    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM Prescription WHERE prescription_id = %s",
            (prescription_id,)
        )
        conn.commit()
        cursor.close()
        conn.close()
        flash("Prescription removed successfully.", "success")
    except Exception as e:
        flash(f"Error deleting prescription: {str(e)}", "danger")

    return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

def add_months_to_date(d, months):
    if not d:
        return date.today()
    if isinstance(d, str):
        try:
            d = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            d = date.today()
    new_month = d.month + months
    new_year = d.year + (new_month - 1) // 12
    new_month = (new_month - 1) % 12 + 1
    days_in_month = [31, 29 if (new_year % 4 == 0 and (new_year % 100 != 0 or new_year % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    day = min(d.day, days_in_month[new_month - 1])
    return date(new_year, new_month, day)

@doctor_bp.route("/visit/<int:appointment_id>", methods=["GET", "POST"])
@role_required("doctor")
def visit_note(appointment_id):
    if request.method == "POST":
        action = request.form.get("action", "save")
        status = request.form.get("status", "attended").strip()
        service_id = request.form.get("service_id", "").strip() or None
        diagnosis = request.form.get("diagnosis", "").strip() or None
        clinical_notes = request.form.get("clinical_notes", "").strip() or None
        follow_up_date = request.form.get("follow_up_date", "").strip()

        # Optional prescription row inputs
        medication = request.form.get("medication", "").strip()
        dosage = request.form.get("dosage", "").strip()
        duration = request.form.get("duration", "").strip()

        try:
            conn = get_db_connection("doctor")
            cursor = conn.cursor(dictionary=True)

            cursor.execute(
                "SELECT patient_id, date, doctor_id FROM Appointment WHERE appointment_id = %s",
                (appointment_id,)
            )
            appt = cursor.fetchone()
            if not appt:
                cursor.close()
                conn.close()
                flash("Appointment not found.", "danger")
                return redirect(url_for("doctor.dashboard"))

            patient_id = appt["patient_id"]

            # Update Appointment record
            cursor.execute(
                """
                UPDATE Appointment
                SET status = %s,
                    service_id = %s,
                    diagnosis = %s,
                    clinical_notes = %s
                WHERE appointment_id = %s
                """,
                (status, service_id, diagnosis, clinical_notes, appointment_id)
            )

            # Insert prescription if medication was provided
            if medication and dosage and duration:
                cursor.execute(
                    """
                    INSERT INTO Prescription (medication, dosage, duration, appointment_id)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (medication, dosage, duration, appointment_id)
                )

            conn.commit()
            cursor.close()
            conn.close()

            if action == "add_prescription":
                flash(f"Prescription for {medication} added.", "success")
                return redirect(url_for("doctor.visit_note", appointment_id=appointment_id))

            if action == "save_and_book":
                flash(f"Visit note saved! Follow-up suggested for {follow_up_date or 'selected interval'}.", "success")
                if follow_up_date:
                    return redirect(url_for("doctor.dashboard", view="day", date=follow_up_date))
                return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

            flash("Visit note saved successfully.", "success")
            return redirect(url_for("doctor.patient_chart", patient_id=patient_id))

        except Exception as e:
            flash(f"Error saving visit note: {str(e)}", "danger")
            return redirect(url_for("doctor.visit_note", appointment_id=appointment_id))

    # GET request: load appointment, patient, prescriptions, service types
    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT a.appointment_id, a.date, a.time, a.status, a.reason,
                   a.diagnosis, a.clinical_notes, a.service_id, a.doctor_id, a.office_id,
                   p.patient_id, p.first_name AS patient_first, p.last_name AS patient_last,
                   o.street_address AS office_address,
                   st.type AS service_type_name, st.recall_interval
            FROM Appointment a
            JOIN Patient p ON a.patient_id = p.patient_id
            LEFT JOIN Office o ON a.office_id = o.office_id
            LEFT JOIN ServiceType st ON a.service_id = st.service_id
            WHERE a.appointment_id = %s
            """,
            (appointment_id,)
        )
        appt = cursor.fetchone()

        if not appt:
            cursor.close()
            conn.close()
            flash(f"Appointment #{appointment_id} not found.", "warning")
            return redirect(url_for("doctor.dashboard"))

        # Format appointment display string
        a_date = appt["date"]
        date_str = a_date.strftime("%B %e, %Y") if hasattr(a_date, "strftime") else str(a_date)
        time_str = format_time_display(appt["time"])
        appt["display_str"] = f"{date_str} · {time_str}"
        appt["date_iso"] = a_date.strftime("%Y-%m-%d") if hasattr(a_date, "strftime") else str(a_date)

        # Service Types for dropdown
        cursor.execute("SELECT service_id, type, recall_interval FROM ServiceType ORDER BY type ASC")
        service_types = cursor.fetchall()

        # Prescriptions for this visit
        cursor.execute(
            """
            SELECT prescription_id, medication, dosage, duration
            FROM Prescription
            WHERE appointment_id = %s
            ORDER BY prescription_id ASC
            """,
            (appointment_id,)
        )
        prescriptions = cursor.fetchall()

        # Calculate default follow-up interval and suggested date
        recall_months = appt.get("recall_interval") or 6
        if hasattr(a_date, "year"):
            suggested_date_obj = add_months_to_date(a_date, recall_months)
        else:
            suggested_date_obj = add_months_to_date(date.today(), recall_months)

        suggested_date_str = suggested_date_obj.strftime("%b %e, %Y")
        suggested_date_iso = suggested_date_obj.strftime("%Y-%m-%d")

        cursor.close()
        conn.close()

    except Exception as e:
        flash(f"Error loading visit note: {str(e)}", "danger")
        return redirect(url_for("doctor.dashboard"))

    return render_template(
        "doctor/visit.html",
        appt=appt,
        service_types=service_types,
        prescriptions=prescriptions,
        suggested_date_str=suggested_date_str,
        suggested_date_iso=suggested_date_iso,
        recall_months=recall_months
    )

@doctor_bp.route("/visit/<int:appointment_id>/prescription/<int:prescription_id>/delete", methods=["POST"])
@role_required("doctor")
def delete_visit_prescription(appointment_id, prescription_id):
    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM Prescription WHERE prescription_id = %s AND appointment_id = %s",
            (prescription_id, appointment_id)
        )
        conn.commit()
        cursor.close()
        conn.close()
        flash("Prescription removed.", "success")
    except Exception as e:
        flash(f"Error deleting prescription: {str(e)}", "danger")

    return redirect(url_for("doctor.visit_note", appointment_id=appointment_id))

@doctor_bp.route("/patients")
@role_required("doctor")
def patients():
    doctor_id = session.get("user_id")
    q = request.args.get("q", "").strip()
    insurance_filter = request.args.get("insurance", "").strip()
    scope = request.args.get("scope", "my").strip().lower()
    if scope not in ("my", "all"):
        scope = "my"

    try:
        page = int(request.args.get("page", 1))
        if page < 1:
            page = 1
    except ValueError:
        page = 1

    per_page = 15
    patients_list = []
    total_patients = 0
    total_pages = 1
    insurance_providers = []
    my_patients_count = 0

    try:
        conn = get_db_connection("doctor")
        cursor = conn.cursor(dictionary=True)

        # 1. Fetch distinct insurance providers
        cursor.execute(
            """
            SELECT DISTINCT insurance
            FROM Patient
            WHERE insurance IS NOT NULL AND insurance != ''
            ORDER BY insurance ASC
            """
        )
        insurance_rows = cursor.fetchall()
        insurance_providers = [r["insurance"] for r in insurance_rows]

        # 2. Get total count of this doctor's patients
        cursor.execute(
            """
            SELECT COUNT(DISTINCT patient_id) AS cnt
            FROM Appointment
            WHERE doctor_id = %s
            """,
            (doctor_id,)
        )
        my_cnt_row = cursor.fetchone()
        if my_cnt_row:
            my_patients_count = my_cnt_row["cnt"]

        # 3. Build where clauses for filtering
        where_clauses = ["1=1"]
        params = []

        if scope == "my":
            where_clauses.append("p.patient_id IN (SELECT DISTINCT patient_id FROM Appointment WHERE doctor_id = %s)")
            params.append(doctor_id)

        if q:
            where_clauses.append(
                "(p.first_name LIKE %s OR p.last_name LIKE %s OR CONCAT(p.first_name, ' ', p.last_name) LIKE %s OR p.phone_number LIKE %s OR p.email LIKE %s)"
            )
            qlike = f"%{q}%"
            params.extend([qlike, qlike, qlike, qlike, qlike])

        if insurance_filter:
            where_clauses.append("p.insurance = %s")
            params.append(insurance_filter)

        where_sql = " AND ".join(where_clauses)

        # 4. Count total matching
        cursor.execute(f"SELECT COUNT(*) AS cnt FROM Patient p WHERE {where_sql}", tuple(params))
        cnt_row = cursor.fetchone()
        total_patients = cnt_row["cnt"] if cnt_row else 0
        total_pages = max(1, (total_patients + per_page - 1) // per_page)
        if page > total_pages:
            page = total_pages

        offset = (page - 1) * per_page

        # 5. Query patient rows with next appointment and last attended appointment
        query = f"""
            SELECT p.patient_id, p.first_name, p.last_name, p.phone_number, p.email, p.insurance, p.dob,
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
        """
        cursor.execute(query, tuple(params + [per_page, offset]))
        patients_list = cursor.fetchall()

        today = date.today()
        for p in patients_list:
            dob = p.get("dob")
            if dob and hasattr(dob, "year"):
                p["age"] = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            else:
                p["age"] = None

        cursor.close()
        conn.close()

    except Exception as e:
        flash(f"Error loading patients: {str(e)}", "danger")

    return render_template(
        "doctor/patients.html",
        patients=patients_list,
        total_patients=total_patients,
        my_patients_count=my_patients_count,
        insurance_providers=insurance_providers,
        current_q=q,
        current_insurance=insurance_filter,
        current_scope=scope,
        page=page,
        total_pages=total_pages
    )
