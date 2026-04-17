"""
Danya AI Platform — Backend
API keys, billing, usage tracking
"""
from flask import Flask, request, jsonify, session, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
import os, re, secrets, traceback

app = Flask(__name__, static_folder='.')
app.secret_key = os.environ.get('SECRET_KEY', 'platform-danya-secret-2026')
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('RAILWAY_ENVIRONMENT') == 'production',
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

_db_url = os.environ.get('DATABASE_URL', 'sqlite:///platform.db')
if _db_url.startswith('postgres://'): _db_url = _db_url.replace('postgres://', 'postgresql://', 1)
app.config.update(SQLALCHEMY_DATABASE_URI=_db_url, SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SQLALCHEMY_ENGINE_OPTIONS={'pool_pre_ping': True, 'pool_recycle': 300})
CORS(app, supports_credentials=True, origins=os.environ.get('ALLOWED_ORIGINS', '*').split(','))
db = SQLAlchemy(app)

ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', 'admin@danya.ai')
ADMIN_PASS  = os.environ.get('ADMIN_PASSWORD', 'admin2026')

PLANS = {
    'free':  {'credits': 350,   'price': 0,   'label': 'Free'},
    'pro':   {'credits': 1000,  'price': 9,   'label': 'Pro'},
    'max':   {'credits': 5000,  'price': 29,  'label': 'Max'},
    'ultra': {'credits': -1,    'price': 99,  'label': 'Ultra'},
}

MODELS_COST = {
    'danya-1.0': 1, 'danya-1.7-mj': 1, 'danya-2.5-turbo': 1, 'danya-coala-3.7': 1,
    'danya-g-4.4': 5, 'danya-coala-4.8': 10,
    'danya-coala-5.0': 50, 'danya-ai-5.5': 80, 'danya-5.5-pro': 100, 'danya-6-turbo-pro': 150,
}


class User(db.Model):
    __tablename__ = 'users'
    id            = db.Column(db.Integer, primary_key=True)
    email         = db.Column(db.String(120), unique=True, nullable=False, index=True)
    username      = db.Column(db.String(80), nullable=False)
    password_hash = db.Column(db.String(256))
    credits       = db.Column(db.Integer, default=350)
    plan          = db.Column(db.String(20), default='free')
    is_admin      = db.Column(db.Boolean, default=False)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    api_keys      = db.relationship('ApiKey', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    usage_logs    = db.relationship('UsageLog', backref='user', lazy='dynamic', cascade='all, delete-orphan')

    def set_password(self, pw): self.password_hash = generate_password_hash(pw)
    def check_password(self, pw): return bool(self.password_hash and check_password_hash(self.password_hash, pw))

    def to_dict(self):
        total = -1 if self.plan == 'ultra' else (self.credits or 0)
        return {'id': self.id, 'email': self.email, 'username': self.username,
                'credits': self.credits or 0, 'total_credits': total,
                'plan': self.plan or 'free', 'is_admin': self.is_admin or False,
                'created_at': self.created_at.isoformat() if self.created_at else None}

    def has_credits(self, n=1):
        if self.plan == 'ultra': return True
        return (self.credits or 0) >= n

    def deduct(self, n=1):
        if self.plan == 'ultra': return
        self.credits = max(0, (self.credits or 0) - n)
        db.session.commit()


class ApiKey(db.Model):
    __tablename__ = 'api_keys'
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    name       = db.Column(db.String(100), nullable=False)
    key        = db.Column(db.String(64), unique=True, nullable=False, index=True)
    key_prefix = db.Column(db.String(20))
    is_active  = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used  = db.Column(db.DateTime)
    total_requests = db.Column(db.Integer, default=0)

    def to_dict(self):
        return {'id': self.id, 'name': self.name,
                'key_prefix': self.key_prefix or (self.key[:16] + '...'),
                'is_active': self.is_active,
                'created_at': self.created_at.isoformat() if self.created_at else None,
                'last_used': self.last_used.isoformat() if self.last_used else None,
                'total_requests': self.total_requests or 0}


class UsageLog(db.Model):
    __tablename__ = 'usage_logs'
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    model      = db.Column(db.String(50))
    credits    = db.Column(db.Integer, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    def to_dict(self):
        return {'id': self.id, 'model': self.model, 'credits': self.credits,
                'created_at': self.created_at.isoformat() if self.created_at else None}


PLAN_PRICES = {
    'pro':   {'credits': 1000, 'price': 299,  'label': 'Pro'},
    'max':   {'credits': 5000, 'price': 999,  'label': 'Max'},
    'ultra': {'credits': -1,   'price': 2999, 'label': 'Ultra'},
}

class Transaction(db.Model):
    __tablename__ = 'transactions'
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    plan       = db.Column(db.String(20))
    amount     = db.Column(db.Integer)
    status     = db.Column(db.String(20), default='pending')
    order_id   = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    paid_at    = db.Column(db.DateTime)

    def to_dict(self):
        return {'id': self.id, 'plan': self.plan, 'amount': self.amount,
                'status': self.status, 'order_id': self.order_id,
                'created_at': self.created_at.isoformat() if self.created_at else None,
                'paid_at': self.paid_at.isoformat() if self.paid_at else None}


with app.app_context():
    db.create_all()
    if not User.query.filter_by(email=ADMIN_EMAIL).first():
        a = User(email=ADMIN_EMAIL, username='Admin', credits=-1, plan='ultra', is_admin=True)
        a.set_password(ADMIN_PASS); db.session.add(a); db.session.commit()


def login_required(f):
    @wraps(f)
    def d(*args, **kwargs):
        uid = session.get('user_id')
        if not uid: return jsonify({'error': 'Unauthorized'}), 401
        user = db.session.get(User, uid)
        if not user: session.clear(); return jsonify({'error': 'Unauthorized'}), 401
        return f(*args, user=user, **kwargs)
    return d


@app.route('/')
def index(): return send_from_directory('.', 'index.html')

@app.route('/<path:f>')
def static_files(f):
    try: return send_from_directory('.', f)
    except: return jsonify({'error': 'Not found'}), 404


# ── Auth ──────────────────────────────────────────────────────────────
@app.route('/api/auth/register', methods=['POST'])
def register():
    d = request.get_json(silent=True) or {}
    username = d.get('username', '').strip()
    email    = d.get('email', '').strip().lower()
    password = d.get('password', '')
    if not username or not email or not password:
        return jsonify({'error': 'All fields required'}), 400
    if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
        return jsonify({'error': 'Invalid email'}), 400
    if len(password) < 6:
        return jsonify({'error': 'Password must be at least 6 characters'}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({'error': 'Email already registered'}), 409
    try:
        user = User(email=email, username=username, credits=350)
        user.set_password(password)
        db.session.add(user); db.session.commit()
        session.clear(); session['user_id'] = user.id; session.permanent = True
        return jsonify({'success': True, 'user': user.to_dict()})
    except Exception:
        db.session.rollback(); return jsonify({'error': 'Registration failed'}), 500


@app.route('/api/auth/login', methods=['POST'])
def login():
    d = request.get_json(silent=True) or {}
    email    = d.get('email', '').strip().lower()
    password = d.get('password', '')
    if not email or not password: return jsonify({'error': 'Email and password required'}), 400
    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password): return jsonify({'error': 'Invalid credentials'}), 401
    session.clear(); session['user_id'] = user.id; session.permanent = True
    return jsonify({'success': True, 'user': user.to_dict()})


@app.route('/api/auth/me')
@login_required
def me(user): return jsonify(user.to_dict())


@app.route('/api/auth/logout', methods=['POST'])
def logout():
    session.clear(); return jsonify({'success': True})


# ── API Keys ──────────────────────────────────────────────────────────
@app.route('/api/keys', methods=['GET'])
@login_required
def get_keys(user):
    keys = ApiKey.query.filter_by(user_id=user.id).order_by(ApiKey.created_at.desc()).all()
    return jsonify([k.to_dict() for k in keys])


@app.route('/api/keys', methods=['POST'])
@login_required
def create_key(user):
    d = request.get_json(silent=True) or {}
    name = d.get('name', '').strip()
    if not name: return jsonify({'error': 'Name required'}), 400
    if ApiKey.query.filter_by(user_id=user.id).count() >= 10:
        return jsonify({'error': 'Max 10 API keys allowed'}), 400
    raw_key = 'sk-dan-' + secrets.token_urlsafe(32)
    prefix  = raw_key[:16] + '...' + raw_key[-4:]
    key = ApiKey(user_id=user.id, name=name, key=raw_key, key_prefix=prefix)
    db.session.add(key); db.session.commit()
    # Return full key only once
    d = key.to_dict(); d['key'] = raw_key
    return jsonify(d), 201


@app.route('/api/keys/<int:kid>', methods=['DELETE'])
@login_required
def delete_key(user, kid):
    key = ApiKey.query.filter_by(id=kid, user_id=user.id).first()
    if not key: return jsonify({'error': 'Not found'}), 404
    db.session.delete(key); db.session.commit()
    return jsonify({'ok': True})


# ── Usage ─────────────────────────────────────────────────────────────
@app.route('/api/usage', methods=['GET'])
@login_required
def get_usage(user):
    logs = UsageLog.query.filter_by(user_id=user.id).order_by(UsageLog.created_at.desc()).limit(100).all()
    total_requests = UsageLog.query.filter_by(user_id=user.id).count()
    total_credits  = db.session.query(db.func.sum(UsageLog.credits)).filter_by(user_id=user.id).scalar() or 0
    return jsonify({
        'logs': [l.to_dict() for l in logs],
        'total_requests': total_requests,
        'total_credits_used': total_credits,
    })


# ── Chat via API key ──────────────────────────────────────────────────
@app.route('/api/v1/chat/completions', methods=['POST'])
def api_chat():
    """OpenAI-compatible endpoint for API key users."""
    import requests as req
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return jsonify({'error': {'message': 'Missing API key', 'type': 'auth_error'}}), 401
    raw_key = auth[7:].strip()
    key_obj = ApiKey.query.filter_by(key=raw_key, is_active=True).first()
    if not key_obj:
        return jsonify({'error': {'message': 'Invalid API key', 'type': 'auth_error'}}), 401

    user = db.session.get(User, key_obj.user_id)
    if not user: return jsonify({'error': {'message': 'User not found'}}), 404

    d = request.get_json(silent=True) or {}
    model    = d.get('model', 'danya-2.5-turbo')
    messages = d.get('messages', [])
    stream   = d.get('stream', False)
    cost     = MODELS_COST.get(model, 1)

    if not user.has_credits(cost):
        return jsonify({'error': {'message': 'Insufficient credits', 'type': 'credits_error'}}), 402

    groq_key = os.environ.get('GROQ_API_KEY', '')
    if not groq_key:
        return jsonify({'error': {'message': 'Service not configured'}}), 503

    GROQ_MODELS = {
        'danya-1.0': 'llama-3.1-8b-instant', 'danya-1.7-mj': 'llama-3.1-8b-instant',
        'danya-2.5-turbo': 'llama-3.3-70b-versatile', 'danya-coala-3.7': 'llama-3.1-8b-instant',
        'danya-g-4.4': 'llama-3.3-70b-versatile', 'danya-coala-4.8': 'llama-3.3-70b-versatile',
        'danya-coala-5.0': 'llama-3.3-70b-versatile', 'danya-ai-5.5': 'llama-3.3-70b-versatile',
        'danya-5.5-pro': 'qwen-qwq-32b', 'danya-6-turbo-pro': 'qwen-qwq-32b',
    }
    groq_model = GROQ_MODELS.get(model, 'llama-3.3-70b-versatile')

    headers = {'Authorization': f'Bearer {groq_key}', 'Content-Type': 'application/json'}
    payload = {'model': groq_model, 'messages': messages, 'stream': stream,
               'temperature': d.get('temperature', 0.7), 'max_tokens': d.get('max_tokens', 4096)}

    try:
        resp = req.post('https://api.groq.com/openai/v1/chat/completions',
            headers=headers, json=payload, stream=stream, timeout=60)
        if not resp.ok:
            return jsonify({'error': {'message': f'Upstream error {resp.status_code}'}}), resp.status_code

        # Update usage
        user.deduct(cost)
        key_obj.last_used = datetime.utcnow()
        key_obj.total_requests = (key_obj.total_requests or 0) + 1
        log = UsageLog(user_id=user.id, model=model, credits=cost)
        db.session.add(log); db.session.commit()

        if stream:
            from flask import Response, stream_with_context
            def gen():
                for line in resp.iter_lines():
                    if line:
                        yield (line.decode('utf-8') if isinstance(line, bytes) else line) + '\n\n'
            return Response(stream_with_context(gen()), content_type='text/event-stream',
                headers={'X-Accel-Buffering': 'no', 'Cache-Control': 'no-cache'})
        return jsonify(resp.json())
    except Exception as e:
        return jsonify({'error': {'message': str(e)}}), 500


# ── User ──────────────────────────────────────────────────────────────
@app.route('/api/user/update', methods=['POST'])
@login_required
def update_user(user):
    d = request.get_json(silent=True) or {}
    if 'username' in d:
        n = d['username'].strip()
        if 2 <= len(n) <= 50: user.username = n
    if 'password' in d and len(d['password']) >= 6:
        user.set_password(d['password'])
    db.session.commit()
    return jsonify(user.to_dict())


@app.route('/api/user/delete', methods=['DELETE'])
@login_required
def delete_user(user):
    db.session.delete(user); db.session.commit(); session.clear()
    return jsonify({'success': True})


# ── Stats ─────────────────────────────────────────────────────────────
@app.route('/api/stats')
@login_required
def get_stats(user):
    total_requests = UsageLog.query.filter_by(user_id=user.id).count()
    credits_used   = db.session.query(db.func.sum(UsageLog.credits)).filter_by(user_id=user.id).scalar() or 0
    api_keys_count = ApiKey.query.filter_by(user_id=user.id, is_active=True).count()
    plan_info      = PLANS.get(user.plan or 'free', PLANS['free'])
    credits_total  = plan_info['credits']
    credits_remaining = user.credits if user.plan != 'ultra' else -1

    # Daily requests for last 7 days
    daily = []
    for i in range(6, -1, -1):
        day_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=i)
        day_end   = day_start + timedelta(days=1)
        count = UsageLog.query.filter(
            UsageLog.user_id == user.id,
            UsageLog.created_at >= day_start,
            UsageLog.created_at < day_end
        ).count()
        daily.append(count)

    return jsonify({
        'total_requests':    total_requests,
        'credits_used':      credits_used,
        'credits_remaining': credits_remaining,
        'credits_total':     credits_total,
        'api_keys_count':    api_keys_count,
        'plan':              user.plan or 'free',
        'daily_requests':    daily,
    })


@app.route('/api/usage/recent')
@login_required
def get_recent_usage(user):
    logs = UsageLog.query.filter_by(user_id=user.id).order_by(UsageLog.created_at.desc()).limit(10).all()
    return jsonify([l.to_dict() for l in logs])


# ── Billing / HQD Pays ───────────────────────────────────────────────
HQDPAYS_URL    = os.environ.get('HQDPAYS_URL', 'https://hqdpays.up.railway.app')
HQDPAYS_SECRET = os.environ.get('HQDPAYS_SECRET', 'hqd-secret-2026')


@app.route('/api/billing/checkout', methods=['POST'])
@login_required
def billing_checkout(user):
    d = request.get_json(silent=True) or {}
    plan = d.get('plan', 'pro')
    if plan not in PLAN_PRICES:
        return jsonify({'error': 'Invalid plan'}), 400

    plan_info = PLAN_PRICES[plan]
    order_id  = 'danya-' + secrets.token_hex(12)

    # Save pending transaction
    tx = Transaction(user_id=user.id, plan=plan,
                     amount=plan_info['price'], order_id=order_id, status='pending')
    db.session.add(tx); db.session.commit()

    # Build HQD Pays URL — pass all params so hqdpays can auto-create the order
    callback_url = os.environ.get('PLATFORM_URL', 'https://platform-danya.up.railway.app')
    pay_url = (
        f"{HQDPAYS_URL}/pay"
        f"?order_id={order_id}"
        f"&amount={plan_info['price']}"
        f"&description=Danya+AI+{plan_info['label']}+Plan"
        f"&callback={callback_url}/api/billing/webhook"
        f"&success={callback_url}/billing/success?order={order_id}"
        f"&fail={callback_url}/billing/fail"
    )

    return jsonify({'url': pay_url, 'order_id': order_id, 'amount': plan_info['price']})


@app.route('/api/billing/webhook', methods=['POST'])
def billing_webhook():
    d = request.get_json(silent=True) or {}
    secret = d.get('secret', '')
    order_id = d.get('order_id', '')
    status   = d.get('status', '')

    if secret != HQDPAYS_SECRET:
        return jsonify({'error': 'Invalid secret'}), 403

    tx = Transaction.query.filter_by(order_id=order_id).first()
    if not tx:
        return jsonify({'error': 'Order not found'}), 404

    if status == 'paid' and tx.status != 'paid':
        tx.status = 'paid'
        tx.paid_at = datetime.utcnow()
        user = db.session.get(User, tx.user_id)
        if user:
            user.plan = tx.plan
            plan_info = PLAN_PRICES.get(tx.plan, {})
            if tx.plan == 'ultra':
                user.credits = -1
            else:
                user.credits = plan_info.get('credits', 0)
            log = UsageLog(user_id=user.id, model=f'plan_upgrade_{tx.plan}', credits=0)
            db.session.add(log)
        db.session.commit()
    elif status == 'failed':
        tx.status = 'failed'
        db.session.commit()

    return jsonify({'ok': True})


@app.route('/api/billing/transactions')
@login_required
def billing_transactions(user):
    txs = Transaction.query.filter_by(user_id=user.id).order_by(Transaction.created_at.desc()).limit(20).all()
    return jsonify([t.to_dict() for t in txs])


@app.route('/api/billing/status/<order_id>')
@login_required
def billing_status(user, order_id):
    tx = Transaction.query.filter_by(order_id=order_id, user_id=user.id).first()
    if not tx: return jsonify({'error': 'Not found'}), 404
    return jsonify(tx.to_dict())


@app.route('/billing/success')
def billing_success():
    return send_from_directory('.', 'billing-success.html')

@app.route('/billing/fail')
def billing_fail():
    return send_from_directory('.', 'index.html')

# ── Health ────────────────────────────────────────────────────────────
@app.route('/api/health')
def health():
    return jsonify({'status': 'ok', 'groq': bool(os.environ.get('GROQ_API_KEY')),
                    'db': 'sqlite' if 'sqlite' in app.config['SQLALCHEMY_DATABASE_URI'] else 'postgres'})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
