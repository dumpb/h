import sqlite3
import uuid
import os
import bcrypt

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hotel.db')


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute('''CREATE TABLE IF NOT EXISTS guests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_number TEXT UNIQUE NOT NULL,
        guest_name TEXT NOT NULL,
        check_in_date TEXT NOT NULL,
        check_out_date TEXT NOT NULL,
        notes TEXT DEFAULT ''
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS services (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        service_key TEXT UNIQUE NOT NULL,
        service_name TEXT NOT NULL
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS guest_services (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_number TEXT NOT NULL,
        service_id INTEGER NOT NULL,
        paid INTEGER DEFAULT 0,
        usage_limit INTEGER DEFAULT NULL,
        usage_count INTEGER DEFAULT 0,
        meal_lunch INTEGER DEFAULT 0,
        meal_dinner INTEGER DEFAULT 0,
        daily_limit INTEGER DEFAULT NULL,
        FOREIGN KEY (service_id) REFERENCES services(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS daily_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_number TEXT NOT NULL,
        service_key TEXT NOT NULL,
        usage_date TEXT NOT NULL,
        meal_type TEXT DEFAULT NULL,
        used_at TEXT NOT NULL
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_number TEXT NOT NULL,
        service_name TEXT NOT NULL,
        action TEXT NOT NULL,
        notes TEXT DEFAULT '',
        timestamp TEXT NOT NULL
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS config (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS service_stats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        service_key TEXT NOT NULL,
        date TEXT NOT NULL,
        count INTEGER DEFAULT 0
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        target_service_key TEXT NOT NULL,
        room_number TEXT NOT NULL,
        guest_name TEXT NOT NULL,
        message TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        seen INTEGER DEFAULT 0
    )''')

    # Safe migration for existing databases
    cols = [row['name'] for row in c.execute("PRAGMA table_info(guest_services)").fetchall()]
    if 'usage_limit' not in cols:
        c.execute("ALTER TABLE guest_services ADD COLUMN usage_limit INTEGER DEFAULT NULL")
    if 'usage_count' not in cols:
        c.execute("ALTER TABLE guest_services ADD COLUMN usage_count INTEGER DEFAULT 0")
    if 'meal_lunch' not in cols:
        c.execute("ALTER TABLE guest_services ADD COLUMN meal_lunch INTEGER DEFAULT 0")
    if 'meal_dinner' not in cols:
        c.execute("ALTER TABLE guest_services ADD COLUMN meal_dinner INTEGER DEFAULT 0")
    if 'daily_limit' not in cols:
        c.execute("ALTER TABLE guest_services ADD COLUMN daily_limit INTEGER DEFAULT NULL")

    # Migrate steam_bath -> massage_room
    existing = c.execute("SELECT service_key FROM services WHERE service_key='steam_bath'").fetchone()
    if existing:
        c.execute("UPDATE services SET service_key='massage_room', service_name='Salle de Massage' WHERE service_key='steam_bath'")

    # Seed services
    seed_services = [
        ('restaurant', 'Restaurant'),
        ('massage_room', 'Salle de Massage'),
        ('cafe', 'Cafe')
    ]
    for sk, sn in seed_services:
        c.execute("INSERT OR IGNORE INTO services (service_key, service_name) VALUES (?, ?)", (sk, sn))

    # Seed config -- password
    row = c.execute("SELECT value FROM config WHERE key='password'").fetchone()
    if not row:
        hashed = bcrypt.hashpw('admin1234'.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        c.execute("INSERT INTO config (key, value) VALUES ('password', ?)", (hashed,))

    # Seed config -- hotel_name
    row = c.execute("SELECT value FROM config WHERE key='hotel_name'").fetchone()
    if not row:
        c.execute("INSERT INTO config (key, value) VALUES ('hotel_name', 'Hotel')")

    # Seed config -- secret_key
    row = c.execute("SELECT value FROM config WHERE key='secret_key'").fetchone()
    if not row:
        c.execute("INSERT INTO config (key, value) VALUES ('secret_key', ?)", (str(uuid.uuid4()),))

    conn.commit()
    conn.close()
