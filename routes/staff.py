import mysql.connector
from datetime import date, datetime, timedelta, time
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, Response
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
    return render_placeholder("Patient Roster")

@staff_bp.route("/appointments")
@role_required("staff")
def appointments():
    return render_placeholder("Appointments Calendar")

@staff_bp.route("/practice")
@role_required("staff")
def practice():
    return render_placeholder("Practice Management")
