from flask import (
    Flask, request, jsonify, session, redirect,
    url_for, render_template, Response, stream_with_context, send_file
)
from flask_cors import CORS
from functools import wraps
import queue
import threading
import json
import datetime
import bcrypt
import os
import shutil
import subprocess
import platform
import time as _time
import sqlite3 as _sqlite3
from database import get_db, init_db, DB_PATH

# ---------------------------------------------------------------------------
# File-based config system (config.json)
# ---------------------------------------------------------------------------
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')

DEFAULT_CONFIG = {
    'host': '0.0.0.0',
    'port': 5000,
    'backup_path': '',
    'auto_backup_interval': 60,
    'room_ranges': '',
    'mdns_hostname': 'hotel-system',
    'first_run_complete': False
}


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r') as f:
                cfg = json.load(f)
            return {**DEFAULT_CONFIG, **cfg}
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg):
    with open(CONFIG_PATH, 'w') as f:
        json.dump(cfg, f, indent=2)


# ---------------------------------------------------------------------------
# Room validation helpers
# ---------------------------------------------------------------------------
def parse_room_ranges(range_str):
    """Parse '101-120,201-220,301' into a set of valid room strings."""
    if not range_str or not range_str.strip():
        return None
    valid = set()
    for part in range_str.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            try:
                start, end = part.split('-', 1)
                for i in range(int(start), int(end) + 1):
                    valid.add(str(i))
            except ValueError:
                continue
        else:
            valid.add(part)
    return valid if valid else None


def validate_room(room_number):
    """Return True if room is valid per config, or if no ranges configured."""
    cfg = load_config()
    valid_rooms = parse_room_ranges(cfg.get('room_ranges', ''))
    if valid_rooms is None:
        return True
    return room_number in valid_rooms

# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------
init_db()

app = Flask(__name__)
CORS(app, supports_credentials=True)

# Load secret key from DB
_db = get_db()
app.secret_key = _db.execute("SELECT value FROM config WHERE key='secret_key'").fetchone()['value']
_db.close()

# ---------------------------------------------------------------------------
# SSE -- thread-safe subscriber queues per service_key
# ---------------------------------------------------------------------------
sse_subscribers = {'restaurant': [], 'massage_room': [], 'cafe': []}
sse_lock = threading.Lock()


def push_sse(service_key, data):
    with sse_lock:
        dead = []
        for q in sse_subscribers.get(service_key, []):
            try:
                q.put_nowait(data)
            except Exception:
                dead.append(q)
        for q in dead:
            try:
                sse_subscribers[service_key].remove(q)
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def calc_stay_days(check_in, check_out):
    """Calculate number of days between check-in and check-out."""
    try:
        d_in = datetime.datetime.strptime(check_in, '%Y-%m-%d')
        d_out = datetime.datetime.strptime(check_out, '%Y-%m-%d')
        delta = (d_out - d_in).days
        return max(delta, 1)
    except Exception:
        return 1


# ---------------------------------------------------------------------------
# Auth decorator
# ---------------------------------------------------------------------------
def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('authenticated'):
            if request.path.startswith('/api/'):
                return jsonify({'error': 'Non authentifie'}), 401
            return redirect(url_for('login_page', next=request.path))
        return f(*args, **kwargs)
    return wrapper


# =========================================================================
#  HEALTH & SERVER CONFIG
# =========================================================================
@app.route('/api/ping')
def api_ping():
    return jsonify({'pong': True, 'time': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')})


@app.route('/api/server-config', methods=['GET'])
@require_auth
def api_server_config_get():
    cfg = load_config()
    return jsonify(cfg)


@app.route('/api/server-config', methods=['POST'])
@require_auth
def api_server_config_post():
    data = request.json or {}
    cfg = load_config()
    for key in ['port', 'backup_path', 'auto_backup_interval', 'room_ranges', 'mdns_hostname']:
        if key in data:
            cfg[key] = data[key]
    cfg['first_run_complete'] = True
    save_config(cfg)
    return jsonify({'success': True, 'message': 'Configuration serveur sauvegardee'})


@app.route('/setup')
def setup_wizard():
    cfg = load_config()
    if cfg.get('first_run_complete'):
        return redirect('/')
    return render_template('setup.html')


@app.route('/api/setup', methods=['POST'])
def api_setup():
    data = request.json or {}
    cfg = load_config()
    if data.get('port'):
        cfg['port'] = int(data['port'])
    cfg['first_run_complete'] = True
    save_config(cfg)

    db = get_db()
    if data.get('hotel_name'):
        db.execute("UPDATE config SET value=? WHERE key='hotel_name'", (data['hotel_name'],))
    if data.get('password'):
        hashed = bcrypt.hashpw(data['password'].encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        db.execute("UPDATE config SET value=? WHERE key='password'", (hashed,))
    db.commit()
    db.close()
    return jsonify({'success': True, 'message': 'Configuration initiale terminee'})


# =========================================================================
#  AUTH ROUTES
# =========================================================================
@app.route('/login', methods=['GET'])
def login_page():
    if session.get('authenticated'):
        return redirect('/')
    db = get_db()
    hotel_name = db.execute("SELECT value FROM config WHERE key='hotel_name'").fetchone()['value']
    db.close()
    next_url = request.args.get('next', '/')
    return render_template('login.html', hotel_name=hotel_name, next_url=next_url)


@app.route('/login', methods=['POST'])
def login_post():
    password = request.form.get('password', '')
    db = get_db()
    stored = db.execute("SELECT value FROM config WHERE key='password'").fetchone()['value']
    hotel_name = db.execute("SELECT value FROM config WHERE key='hotel_name'").fetchone()['value']
    db.close()
    if bcrypt.checkpw(password.encode('utf-8'), stored.encode('utf-8')):
        session['authenticated'] = True
        next_url = request.form.get('next', '/')
        return redirect(next_url)
    return render_template('login.html', hotel_name=hotel_name,
                           next_url=request.form.get('next', '/'),
                           error="Mot de passe incorrect")


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login_page'))


# =========================================================================
#  DASHBOARD ROUTES
# =========================================================================
@app.route('/')
@app.route('/hotel')
@require_auth
def hotel_dashboard():
    return render_template('hotel.html')


@app.route('/restaurant')
@require_auth
def restaurant_dashboard():
    return render_template('restaurant.html')


@app.route('/massage')
@require_auth
def massage_dashboard():
    return render_template('massage.html')


@app.route('/cafe')
@require_auth
def cafe_dashboard():
    return render_template('cafe.html')


# =========================================================================
#  API -- CHECK-IN / CHECK-OUT / GUESTS
# =========================================================================
@app.route('/api/checkin', methods=['POST'])
@require_auth
def api_checkin():
    data = request.json or {}
    room = str(data.get('room_number', '')).strip()
    name = str(data.get('guest_name', '')).strip()
    cin = data.get('check_in_date', '')
    cout = data.get('check_out_date', '')
    notes = data.get('notes', '')
    paid_services = data.get('services', [])

    if not room or not name:
        return jsonify({'error': 'Numero de chambre et nom requis'}), 400

    if not validate_room(room):
        return jsonify({'error': f'Numero de chambre invalide: {room}. Verifiez les plages autorisees.'}), 400

    stay_days = calc_stay_days(cin, cout)

    db = get_db()
    try:
        if db.execute("SELECT id FROM guests WHERE room_number=?", (room,)).fetchone():
            return jsonify({'error': 'Chambre deja occupee'}), 400

        db.execute(
            "INSERT INTO guests (room_number, guest_name, check_in_date, check_out_date, notes) VALUES (?,?,?,?,?)",
            (room, name, cin, cout, notes)
        )

        now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        for svc_data in paid_services:
            # svc_data can be a string (service_key) or an object with details
            if isinstance(svc_data, str):
                sk = svc_data
                meal_lunch = 0
                meal_dinner = 0
            else:
                sk = svc_data.get('key', '')
                meal_lunch = 1 if svc_data.get('lunch') else 0
                meal_dinner = 1 if svc_data.get('dinner') else 0

            svc = db.execute("SELECT id, service_name FROM services WHERE service_key=?", (sk,)).fetchone()
            if svc:
                # Determine usage_limit and daily_limit based on service type
                usage_limit = None
                daily_limit = None

                if sk == 'cafe':
                    # Coffee: 1 per day, total = number of stay days
                    usage_limit = stay_days
                    daily_limit = 1
                elif sk == 'restaurant':
                    # Restaurant: unlimited total, daily check for lunch/dinner
                    usage_limit = None
                    daily_limit = None  # controlled via meal_type checks
                elif sk == 'massage_room':
                    # Massage room: unlimited access
                    usage_limit = None
                    daily_limit = None

                db.execute(
                    "INSERT INTO guest_services (room_number, service_id, paid, usage_limit, usage_count, meal_lunch, meal_dinner, daily_limit) "
                    "VALUES (?,?,?,?,0,?,?,?)",
                    (room, svc['id'], 1, usage_limit, meal_lunch, meal_dinner, daily_limit)
                )
                # Build notification message
                details = []
                if sk == 'restaurant':
                    if meal_lunch:
                        details.append('Dejeuner')
                    if meal_dinner:
                        details.append('Diner')
                    meal_info = ' (' + ' + '.join(details) + ')' if details else ''
                    msg = f"Chambre {room} -- {name} a acces au {svc['service_name']}{meal_info}"
                elif sk == 'cafe':
                    msg = f"Chambre {room} -- {name} a acces au {svc['service_name']} ({stay_days} jours, 1/jour)"
                else:
                    msg = f"Chambre {room} -- {name} a acces au {svc['service_name']}"

                db.execute(
                    "INSERT INTO notifications (target_service_key, room_number, guest_name, message, timestamp, seen) "
                    "VALUES (?,?,?,?,?,0)",
                    (sk, room, name, msg, now)
                )
                push_sse(sk, {
                    'room_number': room,
                    'guest_name': name,
                    'service_name': svc['service_name'],
                    'message': msg,
                    'timestamp': now
                })

        svc_labels = ', '.join([s if isinstance(s, str) else s.get('key', '') for s in paid_services]) if paid_services else 'Aucun'
        db.execute(
            "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
            (room, 'Reception', 'Arrivee', f"Services: {svc_labels}", now)
        )
        db.commit()
        return jsonify({'success': True, 'message': f"Chambre {room} enregistree"})
    except Exception as e:
        db.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        db.close()


@app.route('/api/checkout', methods=['POST'])
@require_auth
def api_checkout():
    data = request.json or {}
    room = str(data.get('room_number', '')).strip()

    db = get_db()
    guest = db.execute("SELECT * FROM guests WHERE room_number=?", (room,)).fetchone()
    if not guest:
        db.close()
        return jsonify({'error': 'Aucun client dans cette chambre'}), 404

    services = db.execute(
        "SELECT s.service_key, s.service_name, gs.meal_lunch, gs.meal_dinner, gs.usage_limit, gs.usage_count "
        "FROM guest_services gs "
        "JOIN services s ON gs.service_id = s.id WHERE gs.room_number=? AND gs.paid=1",
        (room,)
    ).fetchall()

    logs = db.execute(
        "SELECT * FROM logs WHERE room_number=? ORDER BY timestamp DESC", (room,)
    ).fetchall()

    # Get daily usage summary
    usage_records = db.execute(
        "SELECT * FROM daily_usage WHERE room_number=? ORDER BY usage_date, used_at", (room,)
    ).fetchall()

    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    summary = {
        'guest_name': guest['guest_name'],
        'room_number': guest['room_number'],
        'check_in_date': guest['check_in_date'],
        'check_out_date': guest['check_out_date'],
        'notes': guest['notes'],
        'services': [{
            'service_key': s['service_key'],
            'service_name': s['service_name'],
            'meal_lunch': s['meal_lunch'],
            'meal_dinner': s['meal_dinner'],
            'usage_limit': s['usage_limit'],
            'usage_count': s['usage_count']
        } for s in services],
        'usage_records': [{
            'service_key': u['service_key'],
            'usage_date': u['usage_date'],
            'meal_type': u['meal_type'],
            'used_at': u['used_at']
        } for u in usage_records],
        'logs': [{'service_name': l['service_name'], 'action': l['action'],
                  'notes': l['notes'], 'timestamp': l['timestamp']} for l in logs]
    }

    db.execute("DELETE FROM daily_usage WHERE room_number=?", (room,))
    db.execute("DELETE FROM guest_services WHERE room_number=?", (room,))
    db.execute("DELETE FROM guests WHERE room_number=?", (room,))
    db.execute(
        "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
        (room, 'Reception', 'Depart', f"Client: {guest['guest_name']}", now)
    )
    db.commit()
    db.close()
    return jsonify({'success': True, 'summary': summary})


@app.route('/api/guest/<room_number>')
@require_auth
def api_guest(room_number):
    db = get_db()
    guest = db.execute("SELECT * FROM guests WHERE room_number=?", (room_number,)).fetchone()
    if not guest:
        db.close()
        return jsonify({'error': 'Client non trouve'}), 404

    services = db.execute(
        "SELECT s.service_key, s.service_name, gs.meal_lunch, gs.meal_dinner, gs.usage_limit, gs.usage_count, gs.daily_limit "
        "FROM guest_services gs "
        "JOIN services s ON gs.service_id = s.id WHERE gs.room_number=? AND gs.paid=1",
        (room_number,)
    ).fetchall()

    logs = db.execute(
        "SELECT * FROM logs WHERE room_number=? ORDER BY timestamp DESC LIMIT 50",
        (room_number,)
    ).fetchall()

    # Get daily usage records
    usage_records = db.execute(
        "SELECT * FROM daily_usage WHERE room_number=? ORDER BY usage_date DESC, used_at DESC",
        (room_number,)
    ).fetchall()

    db.close()
    return jsonify({
        'guest_name': guest['guest_name'],
        'room_number': guest['room_number'],
        'check_in_date': guest['check_in_date'],
        'check_out_date': guest['check_out_date'],
        'notes': guest['notes'],
        'services': [{
            'service_key': s['service_key'],
            'service_name': s['service_name'],
            'meal_lunch': s['meal_lunch'],
            'meal_dinner': s['meal_dinner'],
            'usage_limit': s['usage_limit'],
            'usage_count': s['usage_count'],
            'daily_limit': s['daily_limit']
        } for s in services],
        'usage_records': [{
            'service_key': u['service_key'],
            'usage_date': u['usage_date'],
            'meal_type': u['meal_type'],
            'used_at': u['used_at']
        } for u in usage_records],
        'logs': [{'service_name': l['service_name'], 'action': l['action'],
                  'notes': l['notes'], 'timestamp': l['timestamp']} for l in logs]
    })


@app.route('/api/guests')
@require_auth
def api_guests():
    db = get_db()
    guests = db.execute("SELECT * FROM guests ORDER BY room_number").fetchall()
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    result = []
    for g in guests:
        svcs = db.execute(
            "SELECT s.service_key, s.service_name, gs.meal_lunch, gs.meal_dinner, gs.usage_limit, gs.usage_count, gs.daily_limit "
            "FROM guest_services gs "
            "JOIN services s ON gs.service_id = s.id WHERE gs.room_number=? AND gs.paid=1",
            (g['room_number'],)
        ).fetchall()

        # Get usage records for this guest
        usage_records = db.execute(
            "SELECT service_key, usage_date, meal_type, used_at FROM daily_usage WHERE room_number=?",
            (g['room_number'],)
        ).fetchall()

        result.append({
            'guest_name': g['guest_name'],
            'room_number': g['room_number'],
            'check_in_date': g['check_in_date'],
            'check_out_date': g['check_out_date'],
            'notes': g['notes'],
            'services': [{
                'service_key': s['service_key'],
                'service_name': s['service_name'],
                'meal_lunch': s['meal_lunch'],
                'meal_dinner': s['meal_dinner'],
                'usage_limit': s['usage_limit'],
                'usage_count': s['usage_count'],
                'daily_limit': s['daily_limit']
            } for s in svcs],
            'usage_records': [{
                'service_key': u['service_key'],
                'usage_date': u['usage_date'],
                'meal_type': u['meal_type'],
                'used_at': u['used_at']
            } for u in usage_records]
        })
    db.close()
    return jsonify(result)


# =========================================================================
#  API -- VERIFY
# =========================================================================
@app.route('/api/verify', methods=['POST'])
@require_auth
def api_verify():
    data = request.json or {}
    room = str(data.get('room_number', '')).strip()
    service_key = str(data.get('service_key', '')).strip()
    meal_type = data.get('meal_type', None)  # 'lunch' or 'dinner' for restaurant

    db = get_db()
    guest = db.execute("SELECT * FROM guests WHERE room_number=?", (room,)).fetchone()
    svc = db.execute("SELECT id, service_name FROM services WHERE service_key=?", (service_key,)).fetchone()

    if not guest or not svc:
        guest_name = guest['guest_name'] if guest else ''
        svc_name = svc['service_name'] if svc else ''
        now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if svc:
            db.execute(
                "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
                (room, svc['service_name'], 'Acces refuse', 'Chambre non trouvee', now)
            )
            db.commit()
        db.close()
        return jsonify({'allowed': False, 'guest_name': guest_name, 'service_name': svc_name,
                        'remaining_uses': 0, 'meal_lunch': 0, 'meal_dinner': 0})

    access = db.execute(
        "SELECT id, usage_limit, usage_count, meal_lunch, meal_dinner, daily_limit "
        "FROM guest_services WHERE room_number=? AND service_id=? AND paid=1",
        (room, svc['id'])
    ).fetchone()

    allowed = False
    remaining_uses = 0
    today = datetime.datetime.now().strftime('%Y-%m-%d')

    if access:
        usage_limit = access['usage_limit']
        usage_count = access['usage_count'] or 0
        daily_limit = access['daily_limit']

        if service_key == 'restaurant':
            # For restaurant, check meal type availability
            if meal_type == 'lunch':
                allowed = bool(access['meal_lunch'])
                if allowed:
                    # Check if already used lunch today
                    used_today = db.execute(
                        "SELECT COUNT(*) as c FROM daily_usage WHERE room_number=? AND service_key=? AND usage_date=? AND meal_type='lunch'",
                        (room, service_key, today)
                    ).fetchone()['c']
                    if used_today > 0:
                        allowed = False
            elif meal_type == 'dinner':
                allowed = bool(access['meal_dinner'])
                if allowed:
                    used_today = db.execute(
                        "SELECT COUNT(*) as c FROM daily_usage WHERE room_number=? AND service_key=? AND usage_date=? AND meal_type='dinner'",
                        (room, service_key, today)
                    ).fetchone()['c']
                    if used_today > 0:
                        allowed = False
            else:
                # No meal type specified, just check if has any restaurant access
                allowed = bool(access['meal_lunch'] or access['meal_dinner'])
            remaining_uses = None  # unlimited total for restaurant

        elif service_key == 'cafe':
            # Coffee: check daily limit AND total limit
            if usage_limit is not None:
                remaining_uses = max(usage_limit - usage_count, 0)
                allowed = remaining_uses > 0
            else:
                allowed = True
                remaining_uses = None

            if allowed and daily_limit is not None:
                used_today = db.execute(
                    "SELECT COUNT(*) as c FROM daily_usage WHERE room_number=? AND service_key=? AND usage_date=?",
                    (room, service_key, today)
                ).fetchone()['c']
                if used_today >= daily_limit:
                    allowed = False

        else:
            # Massage room or other: check usage limit
            if usage_limit is None:
                allowed = True
                remaining_uses = None
            else:
                remaining_uses = max(usage_limit - usage_count, 0)
                allowed = remaining_uses > 0

    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    action = 'Acces accorde' if allowed else 'Acces refuse'
    details = f"Client: {guest['guest_name']}"
    if meal_type:
        details += f" | Repas: {meal_type}"
    if remaining_uses is not None:
        details += f" | Restant: {remaining_uses}"

    db.execute(
        "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
        (room, svc['service_name'], action, details, now)
    )

    db.commit()
    db.close()

    resp = {
        'allowed': allowed,
        'guest_name': guest['guest_name'],
        'service_name': svc['service_name'],
        'remaining_uses': remaining_uses
    }
    if access:
        resp['meal_lunch'] = access['meal_lunch']
        resp['meal_dinner'] = access['meal_dinner']
    return jsonify(resp)


@app.route('/api/consume-service', methods=['POST'])
@require_auth
def api_consume_service():
    data = request.json or {}
    room = str(data.get('room_number', '')).strip()
    service_key = str(data.get('service_key', '')).strip()
    meal_type = data.get('meal_type', None)  # 'lunch' or 'dinner' for restaurant

    db = get_db()
    guest = db.execute("SELECT * FROM guests WHERE room_number=?", (room,)).fetchone()
    svc = db.execute("SELECT id, service_name FROM services WHERE service_key=?", (service_key,)).fetchone()

    if not guest or not svc:
        db.close()
        return jsonify({'success': False, 'error': 'Client ou service introuvable'}), 404

    access = db.execute(
        "SELECT id, usage_limit, usage_count, paid, meal_lunch, meal_dinner, daily_limit "
        "FROM guest_services WHERE room_number=? AND service_id=? AND paid=1",
        (room, svc['id'])
    ).fetchone()

    if not access:
        db.close()
        return jsonify({'success': False, 'error': 'Service non autorise'}), 403

    usage_limit = access['usage_limit']
    usage_count = access['usage_count'] or 0
    daily_limit = access['daily_limit']
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    today = datetime.datetime.now().strftime('%Y-%m-%d')

    # Service-specific checks
    if service_key == 'restaurant':
        if not meal_type:
            db.close()
            return jsonify({'success': False, 'error': 'Type de repas requis (dejeuner ou diner)'}), 400

        if meal_type == 'lunch' and not access['meal_lunch']:
            db.close()
            return jsonify({'success': False, 'error': 'Dejeuner non inclus'}), 403
        if meal_type == 'dinner' and not access['meal_dinner']:
            db.close()
            return jsonify({'success': False, 'error': 'Diner non inclus'}), 403

        # Check if already used this meal today
        used_today = db.execute(
            "SELECT COUNT(*) as c FROM daily_usage WHERE room_number=? AND service_key=? AND usage_date=? AND meal_type=?",
            (room, service_key, today, meal_type)
        ).fetchone()['c']
        if used_today > 0:
            meal_label = 'Dejeuner' if meal_type == 'lunch' else 'Diner'
            db.execute(
                "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
                (room, svc['service_name'], 'Utilisation refusee', f'{meal_label} deja utilise aujourd\'hui', now)
            )
            db.commit()
            db.close()
            return jsonify({'success': False, 'error': f'{meal_label} deja utilise aujourd\'hui'}), 403

    elif service_key == 'cafe':
        # Check total usage limit
        if usage_limit is not None and usage_count >= usage_limit:
            db.execute(
                "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
                (room, svc['service_name'], 'Utilisation refusee', 'Quota total deja consomme', now)
            )
            db.commit()
            db.close()
            return jsonify({'success': False, 'error': 'Quota total de cafe epuise'}), 403

        # Check daily limit
        if daily_limit is not None:
            used_today = db.execute(
                "SELECT COUNT(*) as c FROM daily_usage WHERE room_number=? AND service_key=? AND usage_date=?",
                (room, service_key, today)
            ).fetchone()['c']
            if used_today >= daily_limit:
                db.execute(
                    "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
                    (room, svc['service_name'], 'Utilisation refusee', 'Limite quotidienne atteinte (1/jour)', now)
                )
                db.commit()
                db.close()
                return jsonify({'success': False, 'error': 'Cafe deja utilise aujourd\'hui (1 par jour)'}), 403

    else:
        # Massage room or other
        if usage_limit is not None and usage_count >= usage_limit:
            db.execute(
                "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
                (room, svc['service_name'], 'Utilisation refusee', 'Quota deja consomme', now)
            )
            db.commit()
            db.close()
            return jsonify({'success': False, 'error': 'Cette prestation a deja ete utilisee'}), 403

    # Record the usage
    db.execute(
        "UPDATE guest_services SET usage_count = usage_count + 1 WHERE id=?",
        (access['id'],)
    )

    # Record in daily_usage
    db.execute(
        "INSERT INTO daily_usage (room_number, service_key, usage_date, meal_type, used_at) VALUES (?,?,?,?,?)",
        (room, service_key, today, meal_type, now)
    )

    meal_label = ''
    if meal_type == 'lunch':
        meal_label = ' (Dejeuner)'
    elif meal_type == 'dinner':
        meal_label = ' (Diner)'

    db.execute(
        "INSERT INTO logs (room_number, service_name, action, notes, timestamp) VALUES (?,?,?,?,?)",
        (room, svc['service_name'], 'Prestation consommee', f"Client: {guest['guest_name']}{meal_label}", now)
    )

    stat = db.execute(
        "SELECT id, count FROM service_stats WHERE service_key=? AND date=?",
        (service_key, today)
    ).fetchone()
    if stat:
        db.execute("UPDATE service_stats SET count=count+1 WHERE id=?", (stat['id'],))
    else:
        db.execute("INSERT INTO service_stats (service_key, date, count) VALUES (?,?,1)", (service_key, today))

    db.commit()
    db.close()

    remaining_uses = None if usage_limit is None else max(usage_limit - (usage_count + 1), 0)
    return jsonify({
        'success': True,
        'guest_name': guest['guest_name'],
        'service_name': svc['service_name'],
        'remaining_uses': remaining_uses,
        'meal_type': meal_type
    })


# =========================================================================
#  API -- LOGS / STATS / CONFIG
# =========================================================================
@app.route('/api/logs')
@require_auth
def api_logs():
    db = get_db()
    rows = db.execute("SELECT * FROM logs ORDER BY timestamp DESC LIMIT 100").fetchall()
    db.close()
    return jsonify([{
        'id': r['id'], 'room_number': r['room_number'],
        'service_name': r['service_name'], 'action': r['action'],
        'notes': r['notes'], 'timestamp': r['timestamp']
    } for r in rows])


@app.route('/api/stats')
@require_auth
def api_stats():
    db = get_db()
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    now = datetime.datetime.now().strftime('%H:%M:%S')
    occupied = db.execute("SELECT COUNT(*) as c FROM guests").fetchone()['c']
    stats = db.execute("SELECT service_key, count FROM service_stats WHERE date=?", (today,)).fetchall()
    service_counts = {s['service_key']: s['count'] for s in stats}
    services = db.execute("SELECT service_key, service_name FROM services").fetchall()
    service_names = {s['service_key']: s['service_name'] for s in services}
    hotel_name = db.execute("SELECT value FROM config WHERE key='hotel_name'").fetchone()['value']
    db.close()
    return jsonify({
        'occupied_rooms': occupied,
        'service_counts': service_counts,
        'service_names': service_names,
        'hotel_name': hotel_name,
        'current_time': now,
        'current_date': today
    })


@app.route('/api/config', methods=['GET'])
@require_auth
def api_config_get():
    db = get_db()
    hotel_name = db.execute("SELECT value FROM config WHERE key='hotel_name'").fetchone()['value']
    services = db.execute("SELECT service_key, service_name FROM services").fetchall()
    db.close()
    return jsonify({
        'hotel_name': hotel_name,
        'services': {s['service_key']: s['service_name'] for s in services}
    })


@app.route('/api/config', methods=['POST'])
@require_auth
def api_config_post():
    data = request.json or {}
    db = get_db()
    if 'hotel_name' in data:
        db.execute("UPDATE config SET value=? WHERE key='hotel_name'", (data['hotel_name'],))
    if 'services' in data:
        for sk, sn in data['services'].items():
            db.execute("UPDATE services SET service_name=? WHERE service_key=?", (sn, sk))
    db.commit()
    db.close()
    return jsonify({'success': True, 'message': 'Configuration mise a jour'})


@app.route('/api/change-password', methods=['POST'])
@require_auth
def api_change_password():
    data = request.json or {}
    current = data.get('current_password', '')
    new_pw = data.get('new_password', '')
    confirm = data.get('confirm_password', '')

    if new_pw != confirm:
        return jsonify({'error': 'Les mots de passe ne correspondent pas'}), 400
    if len(new_pw) < 4:
        return jsonify({'error': 'Le mot de passe doit contenir au moins 4 caracteres'}), 400

    db = get_db()
    stored = db.execute("SELECT value FROM config WHERE key='password'").fetchone()['value']
    if not bcrypt.checkpw(current.encode('utf-8'), stored.encode('utf-8')):
        db.close()
        return jsonify({'error': 'Mot de passe actuel incorrect'}), 400

    hashed = bcrypt.hashpw(new_pw.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    db.execute("UPDATE config SET value=? WHERE key='password'", (hashed,))
    db.commit()
    db.close()
    return jsonify({'success': True, 'message': 'Mot de passe modifie avec succes'})


# =========================================================================
#  API -- NOTIFICATIONS
# =========================================================================
@app.route('/api/notifications/<service_key>')
@require_auth
def api_notifications(service_key):
    db = get_db()
    rows = db.execute(
        "SELECT * FROM notifications WHERE target_service_key=? AND seen=0 "
        "ORDER BY timestamp DESC LIMIT 20",
        (service_key,)
    ).fetchall()
    db.close()
    return jsonify([{
        'id': n['id'], 'room_number': n['room_number'],
        'guest_name': n['guest_name'], 'message': n['message'],
        'timestamp': n['timestamp']
    } for n in rows])


@app.route('/api/notifications/mark-seen', methods=['POST'])
@require_auth
def api_mark_seen():
    data = request.json or {}
    ids = data.get('ids', [])
    if not ids:
        return jsonify({'success': True})
    db = get_db()
    placeholders = ','.join('?' * len(ids))
    db.execute(f"UPDATE notifications SET seen=1 WHERE id IN ({placeholders})", ids)
    db.commit()
    db.close()
    return jsonify({'success': True})


# =========================================================================
#  API -- BACKUP / RESTORE
# =========================================================================
@app.route('/api/backup', methods=['GET'])
@require_auth
def api_backup():
    """Download a safe copy of hotel.db"""
    backup_path = DB_PATH + '.backup'
    db = get_db()
    backup_db = _sqlite3.connect(backup_path)
    db.backup(backup_db)
    backup_db.close()
    db.close()
    timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    return send_file(
        backup_path,
        as_attachment=True,
        download_name=f'hotel_backup_{timestamp}.db',
        mimetype='application/octet-stream'
    )


@app.route('/api/restore', methods=['POST'])
@require_auth
def api_restore():
    """Upload a .db file to replace hotel.db"""
    if 'file' not in request.files:
        return jsonify({'error': 'Aucun fichier envoye'}), 400
    file = request.files['file']
    if not file.filename.endswith('.db'):
        return jsonify({'error': 'Format invalide (fichier .db requis)'}), 400

    temp_path = DB_PATH + '.upload'
    file.save(temp_path)

    try:
        test_conn = _sqlite3.connect(temp_path)
        test_conn.execute("SELECT count(*) FROM sqlite_master")
        tables = [r[0] for r in test_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        required = {'guests', 'services', 'config', 'logs'}
        if not required.issubset(set(tables)):
            test_conn.close()
            os.remove(temp_path)
            return jsonify({'error': 'Base de donnees invalide (tables manquantes)'}), 400
        test_conn.close()
    except Exception as e:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        return jsonify({'error': f'Fichier SQLite invalide: {str(e)}'}), 400

    # Backup current DB before replacing
    shutil.copy2(DB_PATH, DB_PATH + '.pre_restore')
    shutil.move(temp_path, DB_PATH)
    return jsonify({'success': True, 'message': 'Base de donnees restauree. Redemarrage recommande.'})


# =========================================================================
#  API -- REPORTS
# =========================================================================
@app.route('/api/reports/usage')
@require_auth
def api_reports_usage():
    date_from = request.args.get('from', '')
    date_to = request.args.get('to', '')
    if not date_from or not date_to:
        return jsonify({'error': 'Parametres from et to requis'}), 400

    db = get_db()
    usage = db.execute(
        "SELECT du.room_number, du.service_key, du.usage_date, du.meal_type, du.used_at "
        "FROM daily_usage du "
        "WHERE du.usage_date BETWEEN ? AND ? "
        "ORDER BY du.usage_date, du.room_number",
        (date_from, date_to)
    ).fetchall()

    logs = db.execute(
        "SELECT room_number, service_name, action, notes, timestamp "
        "FROM logs WHERE date(timestamp) BETWEEN ? AND ? "
        "ORDER BY timestamp DESC",
        (date_from, date_to)
    ).fetchall()

    stats = db.execute(
        "SELECT service_key, date, count FROM service_stats "
        "WHERE date BETWEEN ? AND ? ORDER BY date",
        (date_from, date_to)
    ).fetchall()

    db.close()
    return jsonify({
        'usage': [dict(u) for u in usage],
        'logs': [dict(l) for l in logs],
        'stats': [dict(s) for s in stats],
        'date_from': date_from,
        'date_to': date_to
    })


# =========================================================================
#  API -- ROOM PRESETS
# =========================================================================
@app.route('/api/valid-rooms')
@require_auth
def api_valid_rooms():
    cfg = load_config()
    rooms = parse_room_ranges(cfg.get('room_ranges', ''))
    return jsonify({'rooms': sorted(rooms) if rooms else [], 'configured': rooms is not None})


# =========================================================================
#  API -- TERMINAL STATUS (Network Health)
# =========================================================================
@app.route('/api/terminals/status')
@require_auth
def api_terminals_status():
    with sse_lock:
        status = {}
        for key in sse_subscribers:
            status[key] = {
                'connected_count': len(sse_subscribers[key]),
                'online': len(sse_subscribers[key]) > 0
            }
    return jsonify(status)


# =========================================================================
#  API -- FIREWALL CONFIG (Windows)
# =========================================================================
def configure_firewall():
    """On Windows, add a firewall rule for the hotel system port."""
    if platform.system() != 'Windows':
        return
    cfg = load_config()
    port = int(cfg.get('port', 5000))
    rule_name = 'HotelSystem'
    try:
        result = subprocess.run(
            ['netsh', 'advfirewall', 'firewall', 'show', 'rule', f'name={rule_name}'],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0 and rule_name in result.stdout:
            print(f"  Firewall: regle '{rule_name}' deja presente")
            return
        subprocess.run([
            'netsh', 'advfirewall', 'firewall', 'add', 'rule',
            f'name={rule_name}', 'dir=in', 'action=allow',
            'protocol=TCP', f'localport={port}'
        ], capture_output=True, text=True, timeout=10)
        print(f"  Firewall: regle ajoutee pour le port {port}")
    except FileNotFoundError:
        print("  [WARN] netsh non trouve -- configuration pare-feu ignoree")
    except subprocess.TimeoutExpired:
        print("  [WARN] Timeout configuration pare-feu")
    except Exception as e:
        print(f"  [WARN] Firewall config error: {e}")


@app.route('/api/configure-firewall', methods=['POST'])
@require_auth
def api_configure_firewall():
    if platform.system() != 'Windows':
        return jsonify({'error': 'Disponible uniquement sur Windows'}), 400
    try:
        configure_firewall()
        return jsonify({'success': True, 'message': 'Regle de pare-feu configuree'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# =========================================================================
#  API -- AUTO-START ON BOOT (Windows)
# =========================================================================
@app.route('/api/autostart', methods=['GET'])
@require_auth
def api_autostart_status():
    if platform.system() != 'Windows':
        return jsonify({'enabled': False, 'available': False})
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_QUERY_VALUE)
        try:
            winreg.QueryValueEx(key, 'HotelSystem')
            enabled = True
        except FileNotFoundError:
            enabled = False
        winreg.CloseKey(key)
        return jsonify({'enabled': enabled, 'available': True})
    except Exception:
        return jsonify({'enabled': False, 'available': False})


@app.route('/api/autostart', methods=['POST'])
@require_auth
def api_autostart_post():
    if platform.system() != 'Windows':
        return jsonify({'error': 'Disponible uniquement sur Windows'}), 400
    data = request.json or {}
    enable = data.get('enable', True)
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_path = os.path.abspath(os.path.join(os.path.dirname(__file__), 'start.bat'))
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                             winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)
        if enable:
            winreg.SetValueEx(key, 'HotelSystem', 0, winreg.REG_SZ, app_path)
            msg = 'Demarrage automatique active'
        else:
            try:
                winreg.DeleteValue(key, 'HotelSystem')
            except FileNotFoundError:
                pass
            msg = 'Demarrage automatique desactive'
        winreg.CloseKey(key)
        return jsonify({'success': True, 'message': msg})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# =========================================================================
#  SSE STREAM
# =========================================================================
@app.route('/api/stream/<service_key>')
def stream(service_key):
    if service_key not in sse_subscribers:
        return jsonify({'error': 'Service inconnu'}), 404

    q = queue.Queue()
    with sse_lock:
        sse_subscribers[service_key].append(q)

    def generate():
        try:
            while True:
                try:
                    data = q.get(timeout=30)
                    yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            with sse_lock:
                try:
                    sse_subscribers[service_key].remove(q)
                except ValueError:
                    pass

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        }
    )


# =========================================================================
#  AUTO-BACKUP THREAD
# =========================================================================
def auto_backup_loop():
    """Background thread: periodically backup hotel.db to configured path."""
    while True:
        cfg = load_config()
        interval = max(int(cfg.get('auto_backup_interval', 60)), 5) * 60
        backup_dir = cfg.get('backup_path', '').strip()

        if backup_dir and os.path.isdir(backup_dir):
            try:
                timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
                dest = os.path.join(backup_dir, f'hotel_auto_{timestamp}.db')
                src_conn = _sqlite3.connect(DB_PATH)
                dst_conn = _sqlite3.connect(dest)
                src_conn.backup(dst_conn)
                dst_conn.close()
                src_conn.close()
                # Keep only last 24 backups
                backups = sorted([
                    f for f in os.listdir(backup_dir)
                    if f.startswith('hotel_auto_') and f.endswith('.db')
                ])
                while len(backups) > 24:
                    os.remove(os.path.join(backup_dir, backups.pop(0)))
            except Exception as e:
                print(f"[AUTO-BACKUP ERROR] {e}")

        _time.sleep(interval)


_backup_thread = threading.Thread(target=auto_backup_loop, daemon=True)
_backup_thread.start()


# =========================================================================
#  mDNS SERVICE REGISTRATION
# =========================================================================
def start_mdns(port):
    """Register mDNS service so terminals can find the server."""
    try:
        from zeroconf import Zeroconf, ServiceInfo
        import socket
        cfg = load_config()
        hostname = cfg.get('mdns_hostname', 'hotel-system')

        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 80))
            local_ip = s.getsockname()[0]
        except Exception:
            local_ip = '127.0.0.1'
        finally:
            s.close()

        zc = Zeroconf()
        info = ServiceInfo(
            "_http._tcp.local.",
            f"{hostname}._http._tcp.local.",
            addresses=[socket.inet_aton(local_ip)],
            port=port,
            properties={'path': '/', 'version': '2.0'},
            server=f"{hostname}.local."
        )
        zc.register_service(info)
        print(f"  mDNS: {hostname}.local:{port} enregistre ({local_ip})")
        return zc, info
    except ImportError:
        print("  [INFO] zeroconf non installe -- mDNS desactive (pip install zeroconf)")
        return None, None
    except Exception as e:
        print(f"  [WARN] mDNS error: {e}")
        return None, None


# =========================================================================
#  MAIN
# =========================================================================
if __name__ == '__main__':
    cfg = load_config()
    if not os.path.exists(CONFIG_PATH):
        save_config(cfg)

    host = cfg.get('host', '0.0.0.0')
    port = int(cfg.get('port', 5000))

    # Auto-configure Windows firewall
    configure_firewall()

    # Start mDNS
    zc, zc_info = start_mdns(port)

    print("=" * 50)
    print("  Systeme de Gestion Hoteliere")
    print(f"  Serveur demarre sur http://{host}:{port}")
    print("=" * 50)

    try:
        app.run(host=host, port=port, threaded=True, debug=False)
    finally:
        if zc and zc_info:
            zc.unregister_service(zc_info)
            zc.close()
