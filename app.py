import streamlit as st
import pandas as pd
import sqlite3
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

# ============================================================
# PAGE CONFIG
# ============================================================
st.set_page_config(
    page_title="HR Attendance, OT & Salary Portal",
    page_icon="💼",
    layout="wide",
    initial_sidebar_state="expanded",
)

DB_FILE = "attendance.db"

# ============================================================
# DATABASE
# ============================================================
def get_connection():
    return sqlite3.connect(DB_FILE)


def create_database():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS punching_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_date TEXT NOT NULL,
            punch_time TEXT NOT NULL,
            department TEXT,
            employee_code TEXT NOT NULL,
            employee_name TEXT,
            location_name TEXT,
            entry_exit TEXT,
            UNIQUE(transaction_date, punch_time, employee_code, location_name, entry_exit)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS salary_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT UNIQUE NOT NULL,
            monthly_salary REAL DEFAULT 0,
            working_days REAL DEFAULT 26,
            daily_wage REAL DEFAULT 0,
            ot_rate REAL DEFAULT 0,
            attendance_allowance REAL DEFAULT 0,
            food_allowance REAL DEFAULT 0,
            travel_allowance REAL DEFAULT 0,
            other_allowance REAL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS employee_salary (
            employee_code TEXT PRIMARY KEY,
            employee_name TEXT,
            category TEXT,
            extra_wages REAL DEFAULT 0,
            extra_allowance REAL DEFAULT 0,
            deduction REAL DEFAULT 0,
            remarks TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_punch_date_code ON punching_data(transaction_date, employee_code)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_punch_code_date ON punching_data(employee_code, transaction_date)")
    conn.commit()
    conn.close()


def ensure_default_category():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM salary_categories")
    if cur.fetchone()[0] == 0:
        cur.execute("""
            INSERT INTO salary_categories
            (category, monthly_salary, working_days, daily_wage, ot_rate,
             attendance_allowance, food_allowance, travel_allowance, other_allowance)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ("General", 0, 26, 0, 0, 0, 0, 0, 0))
    conn.commit()
    conn.close()


def insert_punching_data(data):
    """Bulk insert normalized punches; executemany is much faster than row-by-row SQL."""
    if data.empty:
        return 0, 0
    records = [
        (
            str(r[0]), str(r[1]), str(r[2] or ""), str(r[3]),
            str(r[4] or ""), str(r[5] or ""), str(r[6] or "")
        )
        for r in data[["Transaction Date", "Time", "Department", "Employee Code",
                       "Employee Name", "Location Name", "ENTRY/EXIT"]].itertuples(index=False, name=None)
    ]
    conn = get_connection()
    try:
        before = conn.total_changes
        conn.executemany("""
            INSERT OR IGNORE INTO punching_data
            (transaction_date, punch_time, department, employee_code,
             employee_name, location_name, entry_exit)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, records)
        conn.commit()
        inserted = conn.total_changes - before
        return inserted, len(records) - inserted
    finally:
        conn.close()


def load_data():
    conn = get_connection()
    df = pd.read_sql_query("""
        SELECT id, transaction_date, punch_time, department, employee_code,
               employee_name, location_name, entry_exit
        FROM punching_data
        ORDER BY transaction_date DESC, punch_time DESC
    """, conn)
    conn.close()
    if not df.empty:
        df["transaction_date"] = pd.to_datetime(df["transaction_date"], errors="coerce")
        df["punch_time"] = df["punch_time"].astype(str)
    return df


def clear_punching_data():
    conn = get_connection()
    conn.execute("DELETE FROM punching_data")
    conn.commit()
    conn.close()


def load_categories():
    conn = get_connection()
    df = pd.read_sql_query("SELECT * FROM salary_categories ORDER BY category", conn)
    conn.close()
    return df


def save_category(row):
    conn = get_connection()
    conn.execute("""
        INSERT INTO salary_categories
        (category, monthly_salary, working_days, daily_wage, ot_rate,
         attendance_allowance, food_allowance, travel_allowance, other_allowance)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(category) DO UPDATE SET
            monthly_salary=excluded.monthly_salary,
            working_days=excluded.working_days,
            daily_wage=excluded.daily_wage,
            ot_rate=excluded.ot_rate,
            attendance_allowance=excluded.attendance_allowance,
            food_allowance=excluded.food_allowance,
            travel_allowance=excluded.travel_allowance,
            other_allowance=excluded.other_allowance
    """, row)
    conn.commit()
    conn.close()


def delete_category(category):
    conn = get_connection()
    conn.execute("DELETE FROM salary_categories WHERE category=?", (category,))
    conn.commit()
    conn.close()


def load_employee_salary():
    conn = get_connection()
    df = pd.read_sql_query("SELECT * FROM employee_salary ORDER BY employee_code", conn)
    conn.close()
    return df


def save_employee_salary(row):
    conn = get_connection()
    conn.execute("""
        INSERT INTO employee_salary
        (employee_code, employee_name, category, extra_wages, extra_allowance, deduction, remarks)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(employee_code) DO UPDATE SET
            employee_name=excluded.employee_name,
            category=excluded.category,
            extra_wages=excluded.extra_wages,
            extra_allowance=excluded.extra_allowance,
            deduction=excluded.deduction,
            remarks=excluded.remarks
    """, row)
    conn.commit()
    conn.close()


def delete_employee_salary(code):
    conn = get_connection()
    conn.execute("DELETE FROM employee_salary WHERE employee_code=?", (code,))
    conn.commit()
    conn.close()


create_database()
ensure_default_category()

# ============================================================
# HELPERS
# ============================================================
def normalize_direction(value):
    v = str(value).strip().lower()
    if v in {"entry", "in", "checkin", "check-in", "punch in"}:
        return "IN"
    if v in {"exit", "out", "checkout", "check-out", "punch out"}:
        return "OUT"
    return v.upper()


def parse_time(value):
    if pd.isna(value):
        return None
    if isinstance(value, datetime):
        return value.time()
    if hasattr(value, "time") and not isinstance(value, str):
        try:
            return value.time()
        except Exception:
            pass
    if isinstance(value, (int, float)):
        # Excel time fraction
        seconds = int(round(float(value) * 24 * 3600)) % 86400
        return (datetime.min + timedelta(seconds=seconds)).time()
    s = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    try:
        return pd.to_datetime(s).time()
    except Exception:
        return None


def format_td(td):
    if pd.isna(td) or td is None:
        return ""
    total_minutes = max(0, int(td.total_seconds() // 60))
    h, m = divmod(total_minutes, 60)
    return f"{h:02d}:{m:02d}"


def hours_float(td):
    if td is None or pd.isna(td):
        return 0.0
    return max(0.0, td.total_seconds() / 3600)


def duration_hours(value):
    """Convert formatted HH:MM / timedelta values to decimal hours safely."""
    if value is None:
        return 0.0
    try:
        if pd.isna(value):
            return 0.0
    except (TypeError, ValueError):
        pass
    if isinstance(value, pd.Timedelta):
        return max(0.0, value.total_seconds() / 3600)
    s = str(value).strip()
    if not s:
        return 0.0
    # Our reports display durations as HH:MM; parse explicitly because
    # pandas may reject this ambiguous format in newer versions.
    parts = s.split(":")
    if len(parts) == 2:
        try:
            hours, minutes = int(parts[0]), int(parts[1])
            return max(0.0, hours + minutes / 60.0)
        except ValueError:
            pass
    td = pd.to_timedelta(s, errors="coerce")
    if pd.isna(td):
        return 0.0
    return max(0.0, td.total_seconds() / 3600)

def format_hours_hm(value):
    try:
        total_minutes = max(0, int(round(float(value) * 60)))
    except (TypeError, ValueError):
        total_minutes = 0
    h, m = divmod(total_minutes, 60)
    return f"{h:02d}:{m:02d}"


def normalize_punching(raw):
    data = raw.copy()
    mapping = {}
    for c in data.columns:
        key = str(c).strip().lower().replace("\n", " ")
        if key == "transaction date": mapping[c] = "Transaction Date"
        elif key == "time": mapping[c] = "Time"
        elif key == "department": mapping[c] = "Department"
        elif key == "employee code": mapping[c] = "Employee Code"
        elif key == "employee name": mapping[c] = "Employee Name"
        elif key == "location name": mapping[c] = "Location Name"
        elif "entry/exit" in key or ("entry" in key and "exit" in key) or key in {"in/out", "in out"}:
            mapping[c] = "ENTRY/EXIT"
    data = data.rename(columns=mapping)
    required = ["Transaction Date", "Time", "Employee Code", "Employee Name", "ENTRY/EXIT"]
    missing = [c for c in required if c not in data.columns]
    if missing:
        raise ValueError("Missing required columns: " + ", ".join(missing))
    for c in ["Department", "Location Name"]:
        if c not in data.columns:
            data[c] = ""
    data["Transaction Date"] = pd.to_datetime(data["Transaction Date"], errors="coerce").dt.date
    data["Time Parsed"] = data["Time"].apply(parse_time)
    data["ENTRY/EXIT"] = data["ENTRY/EXIT"].apply(normalize_direction)
    data["Employee Code"] = data["Employee Code"].astype(str).str.strip()
    data["Employee Name"] = data["Employee Name"].fillna("").astype(str).str.strip()
    data = data.dropna(subset=["Transaction Date", "Time Parsed", "Employee Code"])
    return data


@st.cache_data(show_spinner=False)
def build_daily_report(punches, duty_hours=9):
    """Vectorized daily attendance and overnight shift pairing."""
    if punches.empty:
        return pd.DataFrame()
    x = punches.copy()
    x["Date"] = pd.to_datetime(x["Transaction Date"], errors="coerce").dt.normalize()
    x["Punch Timestamp"] = x["Date"] + pd.to_timedelta(x["Time Parsed"].astype(str), errors="coerce")
    x = x.dropna(subset=["Date", "Punch Timestamp"])
    x["Employee Code"] = x["Employee Code"].astype(str)
    x["ENTRY/EXIT"] = x["ENTRY/EXIT"].astype(str).str.strip().str.upper()
    x = x.sort_values(["Employee Code", "Punch Timestamp"], kind="mergesort")
    ins = x[x["ENTRY/EXIT"] == "IN"].copy()
    outs = x[x["ENTRY/EXIT"] == "OUT"].copy()
    duty = pd.Timedelta(hours=float(duty_hours))
    if ins.empty:
        if outs.empty:
            return pd.DataFrame()
        absent = outs.drop_duplicates(["Employee Code", "Date"], keep="first")
        result = pd.DataFrame({
            "Employee Code": absent["Employee Code"].to_numpy(),
            "Employee Name": absent["Employee Name"].to_numpy(),
            "Department": absent["Department"].to_numpy(),
            "Location": absent["Location Name"].to_numpy(),
            "Date": absent["Date"].dt.date.to_numpy(),
            "First IN": None,
            "Last OUT": absent["Punch Timestamp"].dt.time.to_numpy(),
            "Working Hours": "",
            "Duty Hours": format_td(duty),
            "OT Hours": format_td(pd.Timedelta(0)),
            "Short Hours": format_td(pd.Timedelta(0)),
            "IN Punches": 0,
            "OUT Punches": 1,
            "Status": "Absent/No IN",
        })
        return result.sort_values(["Date", "Employee Code"]).reset_index(drop=True)

    anchors = (
        ins.drop_duplicates(["Employee Code", "Date"], keep="first")
        [["Employee Code", "Date", "Punch Timestamp", "Employee Name", "Department", "Location Name"]]
        .rename(columns={"Punch Timestamp": "First IN"})
        .copy()
    )
    in_counts = ins.groupby(["Employee Code", "Date"]).size().rename("IN Punches")
    anchors = anchors.merge(in_counts, on=["Employee Code", "Date"], how="left")
    anchors["Next IN"] = anchors.groupby("Employee Code", sort=False)["First IN"].shift(-1)

    if not outs.empty:
        out_work = outs.reset_index().rename(columns={"index": "Punch ID"})
        right = anchors[["Employee Code", "Date", "First IN", "Next IN"]].rename(
            columns={"Date": "Anchor Date"}
        )
        matched = pd.merge_asof(
            out_work.sort_values("Punch Timestamp"),
            right.sort_values("First IN"),
            left_on="Punch Timestamp", right_on="First IN",
            by="Employee Code", direction="backward", allow_exact_matches=False,
        )
        matched = matched[
            matched["First IN"].notna()
            & (matched["Punch Timestamp"] <= matched["First IN"] + pd.Timedelta(hours=24))
            & (matched["Next IN"].isna() | (matched["Punch Timestamp"] < matched["Next IN"]))
        ]
        last_outs = (
            matched.sort_values("Punch Timestamp")
            .drop_duplicates(["Employee Code", "Anchor Date"], keep="last")
            [["Employee Code", "Anchor Date", "Punch Timestamp", "Punch ID"]]
            .rename(columns={"Anchor Date": "Date", "Punch Timestamp": "Last OUT"})
        )
        consumed_ids = set(last_outs["Punch ID"].tolist())
    else:
        last_outs = pd.DataFrame({
            "Employee Code": pd.Series(dtype="object"),
            "Date": pd.Series(dtype=anchors["Date"].dtype),
            "Last OUT": pd.Series(dtype="datetime64[ns]"),
            "Punch ID": pd.Series(dtype="int64"),
        })
        consumed_ids = set()

    daily = anchors.merge(last_outs[["Employee Code", "Date", "Last OUT"]],
                          on=["Employee Code", "Date"], how="left")
    daily["Working Hours"] = daily["Last OUT"] - daily["First IN"]
    daily["Duty Hours"] = duty
    daily["OT Hours"] = (daily["Working Hours"] - duty).clip(lower=pd.Timedelta(0))
    daily["Short Hours"] = (duty - daily["Working Hours"]).clip(lower=pd.Timedelta(0))
    out_counts = outs.groupby(["Employee Code", "Date"]).size().rename("OUT Punches")
    daily = daily.merge(out_counts, on=["Employee Code", "Date"], how="left")
    daily["OUT Punches"] = daily["OUT Punches"].fillna(0).astype(int)
    daily["Status"] = "Present"
    daily = daily.rename(columns={"Location Name": "Location"})
    daily["First IN"] = daily["First IN"].dt.time
    daily["Last OUT"] = pd.to_datetime(daily["Last OUT"]).dt.time
    daily["Date"] = daily["Date"].dt.date

    if not outs.empty:
        unpaired = outs.reset_index().rename(columns={"index": "Punch ID"})
        unpaired = unpaired[~unpaired["Punch ID"].isin(consumed_ids)]
        in_dates = anchors[["Employee Code", "Date"]].drop_duplicates()
        unpaired = unpaired.merge(in_dates.assign(_has_in=True),
                                  on=["Employee Code", "Date"], how="left")
        unpaired = unpaired[unpaired["_has_in"].isna()]
        if not unpaired.empty:
            absent = unpaired.drop_duplicates(["Employee Code", "Date"], keep="first")
            absent_rows = pd.DataFrame({
                "Employee Code": absent["Employee Code"].to_numpy(),
                "Employee Name": absent["Employee Name"].to_numpy(),
                "Department": absent["Department"].to_numpy(),
                "Location": absent["Location Name"].to_numpy(),
                "Date": absent["Date"].dt.date.to_numpy(),
                "First IN": None,
                "Last OUT": absent["Punch Timestamp"].dt.time.to_numpy(),
                "Working Hours": pd.NaT,
                "Duty Hours": duty,
                "OT Hours": pd.Timedelta(0),
                "Short Hours": pd.Timedelta(0),
                "IN Punches": 0,
                "OUT Punches": 1,
                "Status": "Absent/No IN",
            })
            daily = pd.concat([daily, absent_rows], ignore_index=True)

    for col in ["Working Hours", "Duty Hours", "OT Hours", "Short Hours"]:
        daily[col] = daily[col].map(format_td)
    return daily.sort_values(["Date", "Employee Code"]).reset_index(drop=True)

def build_salary_report(daily, categories, employee_master, duty_hours=9):
    if daily.empty:
        return pd.DataFrame()
    d = daily.copy()
    d["Date"] = pd.to_datetime(d["Date"])
    d["OT Hours Decimal"] = d["OT Hours"].apply(lambda x: duration_hours(x))
    attendance = d.groupby(["Employee Code", "Employee Name"], as_index=False).agg(
        Present_Days=("Date", "nunique"),
        OT_Hours=("OT Hours Decimal", "sum"),
    )
    emp = employee_master.copy() if not employee_master.empty else pd.DataFrame(columns=["employee_code", "employee_name", "category", "extra_wages", "extra_allowance", "deduction", "remarks"])
    emp = emp.rename(columns={"employee_code":"Employee Code", "employee_name":"Master Name", "category":"Category", "extra_wages":"Extra Wages", "extra_allowance":"Extra Allowance", "deduction":"Deduction", "remarks":"Remarks"})
    result = attendance.merge(emp, on="Employee Code", how="left")
    result["Employee Name"] = result["Employee Name"].fillna(result.get("Master Name", ""))
    result["Category"] = result["Category"].fillna("General")
    cats = categories.rename(columns={
        "category":"Category", "monthly_salary":"Monthly Salary", "working_days":"Working Days",
        "daily_wage":"Daily Wage", "ot_rate":"OT Rate", "attendance_allowance":"Attendance Allowance",
        "food_allowance":"Food Allowance", "travel_allowance":"Travel Allowance", "other_allowance":"Other Allowance"
    })
    result = result.merge(cats[["Category","Monthly Salary","Working Days","Daily Wage","OT Rate","Attendance Allowance","Food Allowance","Travel Allowance","Other Allowance"]], on="Category", how="left")
    for c in ["Monthly Salary","Working Days","Daily Wage","OT Rate","Attendance Allowance","Food Allowance","Travel Allowance","Other Allowance","Extra Wages","Extra Allowance","Deduction"]:
        if c not in result.columns:
            result[c] = 0.0
        result[c] = pd.to_numeric(result[c], errors="coerce").fillna(0.0)
    result["Daily Wage"] = result.apply(lambda r: r["Daily Wage"] if r["Daily Wage"] > 0 else (r["Monthly Salary"] / r["Working Days"] if r["Working Days"] > 0 else 0), axis=1)
    result["Regular Wages"] = result["Present_Days"] * result["Daily Wage"]
    result["OT Wages"] = result["OT_Hours"] * result["OT Rate"]
    result["Attendance Allowance Total"] = result["Present_Days"] * result["Attendance Allowance"]
    result["Food Allowance Total"] = result["Present_Days"] * result["Food Allowance"]
    result["Travel Allowance Total"] = result["Present_Days"] * result["Travel Allowance"]
    result["Other Allowance Total"] = result["Other Allowance"]
    result["Gross Wages"] = (result["Regular Wages"] + result["OT Wages"] + result["Attendance Allowance Total"] + result["Food Allowance Total"] + result["Travel Allowance Total"] + result["Other Allowance Total"] + result["Extra Wages"] + result["Extra Allowance"])
    result["Net Payable"] = result["Gross Wages"] - result["Deduction"]
    result = result.rename(columns={"Present_Days":"Present Days", "OT_Hours":"OT Hours"})
    cols = ["Employee Code","Employee Name","Category","Present Days","Daily Wage","Regular Wages","OT Hours","OT Rate","OT Wages","Attendance Allowance Total","Food Allowance Total","Travel Allowance Total","Other Allowance Total","Extra Wages","Extra Allowance","Gross Wages","Deduction","Net Payable","Remarks"]
    return result[cols].sort_values(["Category","Employee Code"])


def money(x):
    return f"₹{float(x):,.2f}"


def export_excel(sheets):
    bio = BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        for name, data in sheets.items():
            data.to_excel(writer, index=False, sheet_name=name[:31])
    bio.seek(0)
    return bio

# ============================================================
# LOGIN
# ============================================================
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

if not st.session_state.logged_in:
    st.markdown("""
    <style>
    section[data-testid="stSidebar"], [data-testid="collapsedControl"] { display: none !important; }
    [data-testid="stAppViewContainer"] {
      background: radial-gradient(ellipse at 8% 12%,rgba(23,190,187,.16),transparent 30%),
                  radial-gradient(ellipse at 92% 88%,rgba(47,110,235,.14),transparent 32%),#f3f6fb;
    }
    [data-testid="stHeader"] { background: transparent; }
    .block-container { max-width: 1380px !important; padding: 5vh 2rem 4vh !important; }
    .block-container [data-testid="stHorizontalBlock"] { align-items: stretch !important; gap: 1.5rem !important; }
    .block-container [data-testid="stHorizontalBlock"] > [data-testid="column"] { min-width:0 !important; }
    .login-shell { min-height:545px;height:100%;background:#fff;border:1px solid #e5ebf3;border-radius:28px;overflow:hidden;box-shadow:0 28px 80px rgba(22,42,75,.13); }
    .login-brand-panel { min-height:545px;height:100%;box-sizing:border-box;padding:48px 44px;color:#fff;background:linear-gradient(150deg,#101f3e 0%,#153d68 58%,#087f91 100%);position:relative;overflow:hidden;display:flex;flex-direction:column;justify-content:space-between; }
    .login-brand-mark { width:62px;height:62px;display:grid;place-items:center;border-radius:19px;background:rgba(255,255,255,.13);border:1px solid rgba(255,255,255,.22);font-size:30px;margin-bottom:35px; }
    .login-brand-eyebrow { color:#79e2df;text-transform:uppercase;letter-spacing:2.2px;font-size:10px;font-weight:850; }
    .login-brand-heading { color:#fff;font-size:36px;line-height:1.17;font-weight:850;letter-spacing:-1.1px;margin:14px 0 18px; }
    .login-brand-copy { color:#d3e3f3;font-size:14px;line-height:1.8;max-width:390px; }
    .login-feature-list { display:grid;gap:17px;margin-top:38px;color:#f2fbff;font-size:13px; }
    .login-brand-footer { color:#a9c9df;font-size:10px;letter-spacing:1.5px;font-weight:700; }
    div[data-testid="stVerticalBlockBorderWrapper"] { min-height:545px;box-sizing:border-box;display:flex;justify-content:center;border:1px solid #e5ebf3 !important;border-radius:28px !important;background:#fff !important;padding:42px 38px !important;box-shadow:0 28px 80px rgba(22,42,75,.09) !important; }
    .login-form-eyebrow { color:#078b91;text-transform:uppercase;letter-spacing:2px;font-size:10px;font-weight:850; }
    .login-form-heading { color:#142642;font-size:25px;line-height:1.25;font-weight:850;letter-spacing:-.55px;margin:10px 0 8px; }
    .login-form-copy { color:#7a8799;font-size:13px;line-height:1.6;margin-bottom:24px; }
    div[data-testid="stTextInput"] { width:100%;margin-bottom:12px; }
    div[data-testid="stTextInput"] label { color:#34445b;font-size:12px;font-weight:750; }
    div[data-testid="stTextInput"] input { min-height:49px;border-radius:12px;border:1px solid #dce5ef;background:#f9fbfd;padding-left:13px; }
    div[data-testid="stTextInput"] input:focus { border-color:#0b999d;box-shadow:0 0 0 3px rgba(11,153,157,.11); }
    div[data-testid="stFormSubmitButton"],div[data-testid="stFormSubmitButton"] button { width:100%; }
    div[data-testid="stFormSubmitButton"] button { min-height:50px;margin-top:10px;border-radius:12px;color:#fff;font-weight:800;border:0;background:linear-gradient(100deg,#087f91,#1764b2); }
    .login-secure-note { text-align:center;color:#8a97a8;font-size:10px;margin-top:22px; }
    @media(max-width:760px) {
      .block-container { padding:14px 12px !important; }
      .block-container [data-testid="stHorizontalBlock"] { flex-wrap:wrap !important; }
      .login-brand-panel { min-height:0;padding:30px 26px; }
      .login-brand-heading { font-size:28px; }
      .login-feature-list { display:none; }
      div[data-testid="stVerticalBlockBorderWrapper"] { min-height:0;padding:28px 24px !important; }
    }
    </style>
    """, unsafe_allow_html=True)

    brand_col, form_col = st.columns([1.05, 0.95], gap="large")
    with brand_col:
        st.markdown("""
        <div class="login-shell">
          <div class="login-brand-panel">
            <div>
              <div class="login-brand-mark">💼</div>
              <div class="login-brand-eyebrow">Workforce management suite</div>
              <div class="login-brand-heading">Your people.<br>Your operations.<br>One workspace.</div>
              <div class="login-brand-copy">A connected workspace for attendance, overtime and payroll operations — designed to keep your workforce data organized.</div>
              <div class="login-feature-list">
                <span>✓ &nbsp; Attendance and punch records</span>
                <span>✓ &nbsp; Overtime monitoring and summaries</span>
                <span>✓ &nbsp; Salary, wages and Excel reports</span>
              </div>
            </div>
            <div class="login-brand-footer">HR ATTENDANCE / OT / PAYROLL</div>
          </div>
        </div>
        """, unsafe_allow_html=True)

    with form_col:
        with st.container(border=True):
            st.markdown("""
            <div class="login-form-eyebrow">Secure portal access</div>
            <div class="login-form-heading">Sign in to your account</div>
            <div class="login-form-copy">Welcome back. Enter your credentials below to continue.</div>
            """, unsafe_allow_html=True)
            with st.form("login_form"):
                u = st.text_input("Username", placeholder="Enter your username")
                p = st.text_input("Password", type="password", placeholder="Enter your password")
                remember = st.checkbox("Remember Me", value=True)
                submit = st.form_submit_button("Sign in securely  →", use_container_width=True)
                if submit:
                    if u == "admin" and p == "password":
                        st.session_state.logged_in = True
                        st.rerun()
                    else:
                        st.error("Invalid username or password")
            st.markdown('<div class="login-secure-note">🔒 Secure access · Authorized users only</div>', unsafe_allow_html=True)
    st.stop()

# ============================================================
# STYLE / SIDEBAR
# ============================================================
st.markdown("""
<style>
:root { --hr-ink:#142642; --hr-muted:#718096; --hr-line:#e3eaf3; --hr-teal:#087f91; --hr-blue:#1764b2; }
[data-testid="stAppViewContainer"] { background:linear-gradient(145deg,#f5f8fc 0%,#edf3fa 100%); color:var(--hr-ink); }
[data-testid="stHeader"] { background:rgba(245,248,252,.82); }
.block-container { max-width:1600px; padding-top:1.35rem; padding-bottom:2.2rem; }
h1,h2,h3 { color:var(--hr-ink); letter-spacing:-.45px; font-weight:800; }
h1 { font-size:clamp(1.55rem,2.2vw,2.15rem); }
[data-testid="stSidebar"] { background:linear-gradient(180deg,#ffffff 0%,#f3f7fc 100%); border-right:1px solid var(--hr-line); }
[data-testid="stSidebar"] h1,[data-testid="stSidebar"] h2 { color:var(--hr-ink); }
[data-testid="stSidebar"] [role="radiogroup"] { gap:5px; }
[data-testid="stSidebar"] [role="radiogroup"] label { border-radius:10px; padding:7px 9px; transition:background .15s ease; }
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background:#eaf2fb; }
div[data-testid="stMetric"] { background:linear-gradient(145deg,#fff,#f8fbff); border:1px solid var(--hr-line); padding:16px 17px; border-radius:16px; box-shadow:0 5px 18px rgba(30,64,110,.045); }
div[data-testid="stMetricLabel"] { color:var(--hr-muted); font-weight:650; }
div[data-testid="stMetricValue"] { color:var(--hr-ink); font-weight:850; }
.section-card,div[data-testid="stVerticalBlockBorderWrapper"] { border:1px solid var(--hr-line); border-radius:16px; background:#fff; }
.stButton > button,.stDownloadButton > button { border-radius:11px; min-height:42px; font-weight:700; border:1px solid #d6e1ee; transition:all .15s ease; }
.stButton > button[kind="primary"],.stDownloadButton > button[kind="primary"] { background:linear-gradient(100deg,var(--hr-teal),var(--hr-blue)); color:#fff; border:0; }
.stButton > button:hover,.stDownloadButton > button:hover { border-color:var(--hr-teal); color:var(--hr-teal); }
div[data-testid="stDataFrame"],div[data-testid="stTable"] { border:1px solid var(--hr-line); border-radius:12px; overflow:hidden; }
div[data-testid="stTextInput"] input,div[data-testid="stNumberInput"] input,div[data-testid="stSelectbox"] div[data-baseweb="select"] { border-radius:10px; }
div[data-testid="stAlert"] { border-radius:12px; }
hr { border-color:var(--hr-line); }
@media(max-width:760px) { .block-container { padding:1rem .8rem 1.5rem; } }
</style>
""", unsafe_allow_html=True)

st.sidebar.title("💼 HR Payroll Portal")
st.sidebar.caption("Attendance • OT • Salary • Wages")
page = st.sidebar.radio("Navigation", [
    "📊 Dashboard", "📋 Punching Data", "📤 Upload Data", "👤 Employee View",
    "⏱️ Attendance & OT", "💰 Salary & Wages", "⚙️ Salary Master", "📑 Reports"
])
st.sidebar.divider()
duty_hours = st.sidebar.number_input("Standard Duty Hours / Day", min_value=1.0, max_value=24.0, value=9.0, step=0.5)
if st.sidebar.button("Logout", use_container_width=True):
    st.session_state.logged_in = False
    st.rerun()

# ============================================================
# LOAD
# ============================================================
df = load_data()

# ============================================================
# UPLOAD
# ============================================================
if page == "📤 Upload Data":
    st.title("📤 Upload Punching Data")
    st.info("Upload Excel/CSV. Entry/in are treated as IN; Exit/out are treated as OUT. Multiple punches are retained, but salary/OT pairs the first IN with the last OUT for each shift, including an OUT punch on the following date.")
    uploaded = st.file_uploader("Upload Excel or CSV", type=["xlsx","xls","csv"], help="For large files, CSV is generally faster than Excel.")
    if uploaded:
        try:
            file_bytes = uploaded.getvalue()
            if uploaded.name.lower().endswith(".csv"):
                try:
                    raw = pd.read_csv(BytesIO(file_bytes), low_memory=False, encoding="utf-8-sig")
                except UnicodeDecodeError:
                    raw = pd.read_csv(BytesIO(file_bytes), low_memory=False, encoding="cp1252")
            else:
                book = pd.ExcelFile(BytesIO(file_bytes))
                preferred = next((sh for sh in book.sheet_names if "puching" in sh.lower() or "punch" in sh.lower()), book.sheet_names[0])
                raw = pd.read_excel(BytesIO(file_bytes), sheet_name=preferred, engine="openpyxl")
            normalized = normalize_punching(raw)
            st.success(f"Detected {len(normalized):,} valid punch records. Invalid rows skipped: {len(raw) - len(normalized):,}.")
            st.dataframe(normalized.drop(columns=["Time Parsed"], errors="ignore").head(100), use_container_width=True)
            st.caption("Preview shows the first 100 rows. Import uses bulk database insertion to improve speed.")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("Import / Append Data", type="primary", use_container_width=True):
                    with st.spinner("Importing records…"):
                        n, dups = insert_punching_data(normalized)
                    st.success(f"Imported {n:,} records. Duplicates skipped: {dups:,}.")
                    st.rerun()
            with c2:
                if st.button("Clear All Punching Data", use_container_width=True):
                    clear_punching_data()
                    st.warning("All punching data cleared.")
                    st.rerun()
        except Exception as e:
            st.error(f"Import error: {e}")
    st.stop()

# ============================================================
# COMMON DERIVED DATA
# ============================================================
if not df.empty:
    normalized_db = df.rename(columns={
        "transaction_date":"Transaction Date", "punch_time":"Time", "department":"Department",
        "employee_code":"Employee Code", "employee_name":"Employee Name", "location_name":"Location Name",
        "entry_exit":"ENTRY/EXIT"
    })
    normalized_db["Time Parsed"] = normalized_db["Time"].apply(parse_time)
    normalized_db["ENTRY/EXIT"] = normalized_db["ENTRY/EXIT"].apply(normalize_direction)
    daily = build_daily_report(normalized_db, duty_hours)
else:
    normalized_db = pd.DataFrame()
    daily = pd.DataFrame()

categories = load_categories()
employee_master = load_employee_salary()

# ============================================================
# DASHBOARD
# ============================================================
if page == "📊 Dashboard":
    st.title("📊 HR Attendance Dashboard")
    if df.empty:
        st.info("No punching data available. Go to Upload Data to import your Excel file.")
    else:
        c = st.columns(5)
        c[0].metric("Punch Records", f"{len(df):,}")
        c[1].metric("Employees", f"{df['employee_code'].nunique():,}")
        c[2].metric("Present Days", f"{daily.shape[0]:,}")
        ot_total = sum(duration_hours(x) for x in daily["OT Hours"])
        c[3].metric("OT Hours", format_hours_hm(ot_total))
        c[4].metric("Categories", f"{categories['category'].nunique():,}")
        st.subheader("Latest Punching Data")
        st.dataframe(df.head(100), use_container_width=True, hide_index=True)

# ============================================================
# PUNCHING DATA
# ============================================================
elif page == "📋 Punching Data":
    st.title("📋 Punching Data")
    if df.empty:
        st.info("No data available.")
    else:
        q = st.text_input("Search Employee Code / Name")
        x = df.copy()
        if q:
            mask = x["employee_code"].astype(str).str.contains(q, case=False, na=False) | x["employee_name"].astype(str).str.contains(q, case=False, na=False)
            x = x[mask]
        st.dataframe(x, use_container_width=True, hide_index=True)

# ============================================================
# EMPLOYEE VIEW
# ============================================================
elif page == "👤 Employee View":
    st.title("👤 Employee View")
    if daily.empty:
        st.info("No attendance data available.")
    else:
        employees = daily["Employee Code"].astype(str).unique().tolist()
        code = st.selectbox("Select Employee", employees)
        x = daily[daily["Employee Code"].astype(str) == str(code)].copy()
        if not x.empty:
            st.write(f"**Employee:** {x['Employee Name'].iloc[0]}")
            st.dataframe(x, use_container_width=True, hide_index=True)

# ============================================================
# ATTENDANCE & OT
# ============================================================
elif page == "⏱️ Attendance & OT":
    st.title("⏱️ Attendance & Overtime")
    if daily.empty:
        st.info("No attendance data available.")
    else:
        st.caption("Calculation: First IN + last valid OUT for each shift, including next-day OUT punches. OT starts after configured duty hours and retains actual minutes (HH:MM).")

        att = daily.pivot_table(index=["Employee Code","Employee Name"], columns="Date", values="Status", aggfunc="first")
        att = att.map(lambda x: 1 if x == "Present" else 0)
        att["Grand Total"] = att.sum(axis=1)
        ot = daily.copy()
        ot["OT Hours Decimal"] = ot["OT Hours"].apply(lambda x: duration_hours(x))
        otm = ot.pivot_table(index=["Employee Code","Employee Name"], columns="Date", values="OT Hours Decimal", aggfunc="sum", fill_value=0)
        otm["OT Grand Total Hours"] = otm.sum(axis=1)
        otm_display = otm.copy()
        for col in otm_display.columns:
            otm_display[col] = otm_display[col].map(format_hours_hm)

        # Keep the page compact: users can open the View panel when they need details.
        st.subheader("Attendance & OT Records")
        st.caption(f"Records available: {len(daily):,} daily employee records")
        with st.expander("👁️ View Attendance & OT Details", expanded=False):
            st.markdown("**Daily Attendance & Overtime**")
            st.dataframe(daily, use_container_width=True, hide_index=True)
            st.markdown("**Attendance Matrix**")
            st.dataframe(att, use_container_width=True)
            st.markdown("**OT Matrix**")
            st.dataframe(otm_display, use_container_width=True)

        st.subheader("📥 Download Reports")
        download_file = export_excel({
            "Daily Attendance OT": daily.copy(),
            "Attendance Matrix": att.reset_index(),
            "OT Matrix": otm_display.reset_index()
        })
        csv_data = daily.to_csv(index=False).encode("utf-8-sig")
        d1, d2 = st.columns(2)
        with d1:
            st.download_button(
                "📥 Download Excel Report",
                data=download_file,
                file_name=f"Attendance_OT_Report_{date.today().isoformat()}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True
            )
        with d2:
            st.download_button(
                "📄 Download CSV",
                data=csv_data,
                file_name=f"Daily_Attendance_OT_{date.today().isoformat()}.csv",
                mime="text/csv",
                use_container_width=True
            )

# ============================================================
# SALARY MASTER
# ============================================================
elif page == "⚙️ Salary Master":
    st.title("⚙️ Salary & Wage Master")
    st.caption("Create category-wise wage rules and employee-specific extra wages/allowances. These values are saved in SQLite.")
    st.subheader("Category-wise Wage Rules")
    with st.form("category_form"):
        c1,c2,c3,c4 = st.columns(4)
        cat = c1.text_input("Category", placeholder="Skilled / Semi-Skilled / Helper")
        monthly = c2.number_input("Monthly Salary", min_value=0.0, step=100.0)
        workdays = c3.number_input("Working Days / Month", min_value=1.0, value=26.0, step=1.0)
        daily_rate = c4.number_input("Daily Wage (0 = auto)", min_value=0.0, step=10.0)
        c5,c6,c7,c8 = st.columns(4)
        ot_rate = c5.number_input("OT Rate / Hour", min_value=0.0, step=10.0)
        att_allow = c6.number_input("Attendance Allowance / Day", min_value=0.0, step=10.0)
        food = c7.number_input("Food Allowance / Day", min_value=0.0, step=10.0)
        travel = c8.number_input("Travel Allowance / Day", min_value=0.0, step=10.0)
        other = st.number_input("Other Monthly Allowance", min_value=0.0, step=50.0)
        save = st.form_submit_button("💾 Save / Update Category", type="primary")
        if save:
            if not cat.strip():
                st.error("Enter a category name.")
            else:
                effective_daily = daily_rate if daily_rate > 0 else (monthly / workdays if workdays else 0)
                save_category((cat.strip(), monthly, workdays, effective_daily, ot_rate, att_allow, food, travel, other))
                st.success("Category saved.")
                st.rerun()
    cats_show = load_categories()
    st.dataframe(cats_show, use_container_width=True, hide_index=True)
    if not cats_show.empty:
        delcat = st.selectbox("Delete Category", cats_show["category"].tolist())
        if st.button("Delete Selected Category"):
            if delcat != "General":
                delete_category(delcat)
                st.success("Category deleted.")
                st.rerun()
            else:
                st.warning("General category cannot be deleted.")

    st.divider()
    st.subheader("Employee-specific Extra Wages / Allowances")
    employee_options = []
    if not df.empty:
        employee_options = df[["employee_code","employee_name"]].drop_duplicates().astype(str)
    if employee_options:
        selected = st.selectbox("Employee", employee_options.apply(lambda r: f"{r['employee_code']} — {r['employee_name']}", axis=1).tolist())
        code, name = selected.split(" — ", 1)
        existing = employee_master[employee_master["employee_code"].astype(str) == code]
        old = existing.iloc[0] if not existing.empty else None
        with st.form("employee_salary_form"):
            category_list = load_categories()["category"].tolist()
            default_cat = str(old["category"]) if old is not None and str(old["category"]) in category_list else category_list[0]
            ec1,ec2 = st.columns(2)
            category = ec1.selectbox("Category", category_list, index=category_list.index(default_cat))
            extra_w = ec2.number_input("Extra Wages", min_value=0.0, value=float(old["extra_wages"]) if old is not None else 0.0, step=50.0)
            ec3,ec4,ec5 = st.columns(3)
            extra_a = ec3.number_input("Extra Allowance", min_value=0.0, value=float(old["extra_allowance"]) if old is not None else 0.0, step=50.0)
            deduction = ec4.number_input("Deduction", min_value=0.0, value=float(old["deduction"]) if old is not None else 0.0, step=50.0)
            remarks = ec5.text_input("Remarks", value=str(old["remarks"]) if old is not None else "")
            if st.form_submit_button("💾 Save Employee Salary Setup"):
                save_employee_salary((code, name, category, extra_w, extra_a, deduction, remarks))
                st.success("Employee salary setup saved.")
                st.rerun()
    else:
        st.info("Import punching data first to create the employee list.")
    em = load_employee_salary()
    if not em.empty:
        st.subheader("Employee Salary Setup")
        st.dataframe(em, use_container_width=True, hide_index=True)

# ============================================================
# SALARY & WAGES
# ============================================================
elif page == "💰 Salary & Wages":
    st.title("💰 Salary & Wages")
    st.caption("Category-wise wages + attendance-based pay + OT + extra wages + allowances = gross wages. Deductions are subtracted to show net payable.")
    if daily.empty:
        st.info("Import punching data first.")
    else:
        date_series = pd.to_datetime(daily["Date"])
        min_d, max_d = date_series.min().date(), date_series.max().date()
        c1,c2,c3 = st.columns(3)
        from_d = c1.date_input("From Date", min_d)
        to_d = c2.date_input("To Date", max_d)
        selected_category = c3.selectbox("Category Filter", ["All"] + load_categories()["category"].tolist())
        if from_d > to_d:
            st.error("From Date cannot be after To Date.")
        else:
            period_daily = daily[(pd.to_datetime(daily["Date"]).dt.date >= from_d) & (pd.to_datetime(daily["Date"]).dt.date <= to_d)].copy()
            if selected_category != "All":
                codes = load_employee_salary().query("category == @selected_category")["employee_code"].astype(str).tolist()
                period_daily = period_daily[period_daily["Employee Code"].astype(str).isin(codes)]
            salary = build_salary_report(period_daily, load_categories(), load_employee_salary(), duty_hours)
            if salary.empty:
                st.warning("No employee records match the selected period/category.")
            else:
                c = st.columns(6)
                c[0].metric("Employees", len(salary))
                c[1].metric("Present Days", int(salary["Present Days"].sum()))
                c[2].metric("OT Hours", format_hours_hm(salary["OT Hours"].sum()))
                c[3].metric("Regular Wages", money(salary["Regular Wages"].sum()))
                c[4].metric("OT Wages", money(salary["OT Wages"].sum()))
                c[5].metric("Net Payable", money(salary["Net Payable"].sum()))
                st.subheader("Employee-wise Salary / Wage Calculation")
                display = salary.copy()
                display["OT Hours"] = display["OT Hours"].map(format_hours_hm)
                for col in ["Daily Wage","Regular Wages","OT Rate","OT Wages","Attendance Allowance Total","Food Allowance Total","Travel Allowance Total","Other Allowance Total","Extra Wages","Extra Allowance","Gross Wages","Deduction","Net Payable"]:
                    display[col] = display[col].map(lambda x: round(float(x),2))
                st.dataframe(display, use_container_width=True, hide_index=True)
                st.subheader("Category-wise Wage Summary")
                cat_summary = salary.groupby("Category", as_index=False).agg(
                    Employees=("Employee Code","nunique"),
                    Present_Days=("Present Days","sum"),
                    OT_Hours=("OT Hours","sum"),
                    Regular_Wages=("Regular Wages","sum"),
                    OT_Wages=("OT Wages","sum"),
                    Allowances=("Attendance Allowance Total","sum"),
                    Extra_Wages=("Extra Wages","sum"),
                    Extra_Allowance=("Extra Allowance","sum"),
                    Gross_Wages=("Gross Wages","sum"),
                    Deduction=("Deduction","sum"),
                    Net_Payable=("Net Payable","sum"),
                )
                cat_summary_display = cat_summary.copy()
                cat_summary_display["OT_Hours"] = cat_summary_display["OT_Hours"].map(format_hours_hm)
                st.dataframe(cat_summary_display, use_container_width=True, hide_index=True)
                salary_export = salary.copy()
                salary_export["OT Hours"] = salary_export["OT Hours"].map(format_hours_hm)
                xlsx = export_excel({"Salary Wages": salary_export, "Category Summary": cat_summary_display, "Daily Attendance": period_daily})
                st.download_button("📥 Download Salary & Wages Excel", xlsx, file_name=f"Salary_Wages_{from_d}_{to_d}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# ============================================================
# REPORTS
# ============================================================
elif page == "📑 Reports":
    st.title("📑 Reports & Export")
    if daily.empty:
        st.info("No data available.")
    else:
        att = daily.pivot_table(index=["Employee Code","Employee Name"], columns="Date", values="Status", aggfunc="first")
        att = att.map(lambda x: 1 if x == "Present" else 0)
        att["Grand Total"] = att.sum(axis=1)
        ot = daily.copy()
        ot["OT Hours Decimal"] = ot["OT Hours"].apply(lambda x: duration_hours(x))
        otm = ot.pivot_table(index=["Employee Code","Employee Name"], columns="Date", values="OT Hours Decimal", aggfunc="sum", fill_value=0)
        otm["OT Grand Total Hours"] = otm.sum(axis=1)
        otm_display = otm.copy()
        for col in otm_display.columns:
            otm_display[col] = otm_display[col].map(format_hours_hm)
        salary = build_salary_report(daily, load_categories(), load_employee_salary(), duty_hours)
        xlsx = export_excel({"Daily Attendance": daily, "Attendance Matrix": att.reset_index(), "OT Matrix": otm_display.reset_index(), "Salary Wages": salary.assign(**{"OT Hours": salary["OT Hours"].map(format_hours_hm)})})
        st.download_button("📥 Download Complete HR Excel Report", xlsx, file_name="HR_Attendance_OT_Salary_Report.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        st.write("The Excel contains Daily Attendance, Attendance Matrix, OT Matrix and Salary/Wages.")

st.sidebar.divider()
st.sidebar.caption("Login: admin / password")