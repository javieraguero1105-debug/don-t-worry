from flask import Flask, render_template, request, jsonify, send_from_directory, redirect, url_for, session, flash
import sqlite3, os
from werkzeug.utils import secure_filename
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "cámbialo_en_producción")
UPLOAD_FOLDER = "uploads"
SYSTEM_VOICES_FOLDER = "system_voices"
DB_NAME = "panic.db"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(SYSTEM_VOICES_FOLDER, exist_ok=True)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

def get_db_conn():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        email TEXT UNIQUE,
        password_hash TEXT,
        created_at TEXT
    )""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS user_profile (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        first_name TEXT,
        last_name TEXT,
        phone TEXT,
        latitude REAL,
        longitude REAL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS contacts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        first_name TEXT,
        last_name TEXT,
        phone TEXT,
        email TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS voice_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        filename TEXT,
        label TEXT,
        uploaded_at TEXT,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS episodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        timestamp TEXT,
        duration INTEGER,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    conn.commit()
    conn.close()

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)
    return wrapper

# ---------- Autenticación ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")
    data = request.form
    username = data.get("username", "").strip()
    email = data.get("email", "").strip()
    password = data.get("password", "")
    if not username or not email or not password:
        flash("Completa todos los campos", "error")
        return redirect(url_for("register"))
    password_hash = generate_password_hash(password)
    conn = get_db_conn()
    c = conn.cursor()
    try:
        c.execute("INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                  (username, email, password_hash, datetime.utcnow().isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        flash("Usuario o email ya registrado", "error")
        conn.close()
        return redirect(url_for("register"))
    conn.close()
    flash("Registro exitoso, inicia sesión", "success")
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")
    data = request.form
    username = data.get("username", "").strip()
    password = data.get("password", "")
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("SELECT id, password_hash FROM users WHERE username = ? OR email = ? LIMIT 1", (username, username))
    row = c.fetchone()
    conn.close()
    if not row or not check_password_hash(row["password_hash"], password):
        flash("Usuario o contraseña incorrecta", "error")
        return redirect(url_for("login"))
    session.clear()
    session["user_id"] = row["id"]
    flash("Sesión iniciada", "success")
    next_url = request.args.get("next") or url_for("configuracion")
    return redirect(next_url)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))

# ---------- Voces del sistema ----------


# ---------- Rutas protegidas y APIs por usuario ----------
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/configuracion")
@login_required
def configuracion():
    return render_template("configuracion.html")

@app.route("/api/save-profile", methods=["POST"])
@login_required
def save_profile():
    data = request.get_json() or {}
    user_id = session["user_id"]
    first_name = data.get("first_name")
    last_name = data.get("last_name")
    phone = data.get("phone")
    lat = data.get("latitude")
    lng = data.get("longitude")
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("SELECT id FROM user_profile WHERE user_id = ?", (user_id,))
    if c.fetchone():
        c.execute("""UPDATE user_profile SET first_name=?, last_name=?, phone=?, latitude=?, longitude=? WHERE user_id=?""",
                  (first_name, last_name, phone, lat, lng, user_id))
    else:
        c.execute("""INSERT INTO user_profile (user_id, first_name, last_name, phone, latitude, longitude) VALUES (?,?,?,?,?,?)""",
                  (user_id, first_name, last_name, phone, lat, lng))
    conn.commit()
    conn.close()
    return jsonify({"status": "ok"})

@app.route("/api/get-profile", methods=["GET"])
@login_required
def get_profile():
    user_id = session["user_id"]
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM user_profile WHERE user_id = ? LIMIT 1", (user_id,))
    row = c.fetchone()
    conn.close()
    return jsonify(dict(row) if row else {})

@app.route("/api/contacts", methods=["GET","POST"])
@login_required
def contacts():
    user_id = session["user_id"]
    conn = get_db_conn()
    c = conn.cursor()
    if request.method == "GET":
        c.execute("SELECT id, first_name, last_name, phone, email FROM contacts WHERE user_id = ?", (user_id,))
        rows = c.fetchall()
        conn.close()
        return jsonify([dict(r) for r in rows])
    data = request.get_json() or {}
    c.execute("INSERT INTO contacts (user_id, first_name, last_name, phone, email) VALUES (?, ?, ?, ?, ?)",
              (user_id, data.get("first_name"), data.get("last_name"), data.get("phone"), data.get("email")))
    conn.commit()
    conn.close()
    return jsonify({"status": "ok"})

@app.route("/api/contacts/<int:contact_id>", methods=["DELETE"])
@login_required
def delete_contact(contact_id):
    user_id = session["user_id"]
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("DELETE FROM contacts WHERE id = ? AND user_id = ?", (contact_id, user_id))
    conn.commit()
    conn.close()
    return jsonify({"status": "ok"})

@app.route("/system_voices", methods=["GET"])
def list_system_voices():
    folder = "system_voices"
    files = [f for f in os.listdir(folder) if f.lower().endswith(".mp3")]
    return jsonify([
        {"filename": f, "label": os.path.splitext(f)[0]}
        for f in files
    ])

@app.route("/system_voices/<path:filename>")
def serve_system_voice(filename):
    return send_from_directory("system_voices", filename)


@app.route("/api/log-episode", methods=["POST"])
@login_required
def log_episode():
    data = request.get_json() or {}
    duration = data.get("duration")
    if duration is None:
        return jsonify({"error": "Duración no enviada"}), 400
    user_id = session["user_id"]
    conn = get_db_conn()
    c = conn.cursor()
    c.execute("INSERT INTO episodes (user_id, timestamp, duration) VALUES (?, ?, ?)",
              (user_id, datetime.utcnow().isoformat(), int(duration)))
    conn.commit()
    conn.close()
    return jsonify({"status": "ok", "duration": duration})

# ---------- Acción SOS ----------
@app.route("/api/sos-action", methods=["POST"])
@login_required
def sos_action():
    user_id = session["user_id"]
    data = request.get_json() or {}
    action = data.get("action")  # "sms", "whatsapp", "call"
    contact_id = data.get("contact_id")
    message = data.get("message", "Necesito ayuda. Estoy teniendo un ataque de pánico.")

    conn = get_db_conn()
    c = conn.cursor()
    c.execute("SELECT phone FROM contacts WHERE id = ? AND user_id = ?", (contact_id, user_id))
    row = c.fetchone()
    conn.close()

    if not row:
        return jsonify({"error": "Contacto no encontrado"}), 404

    phone = row["phone"]

    # Aquí deberías integrar Twilio, Vonage u otro proveedor para enviar el mensaje o realizar la llamada.
    # Este ejemplo solo simula la acción.
    return jsonify({"status": "requested", "action": action, "to": phone})

# ---------- Inicio de la aplicación ----------
if __name__ == "__main__":
    init_db()
    app.run(debug=True)
