"""Accounts, e-mail OTP and sessions (standard library only)."""
import urllib.request
import hashlib, hmac, json, os, re, secrets, smtplib, sqlite3, threading, time
from email.message import EmailMessage
from pathlib import Path

ENV = Path(__file__).with_name(".env")
if ENV.exists():
    for line in ENV.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and value.strip() and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())

# DATABASE_URL (hosted Postgres) keeps accounts across restarts; without it, a local SQLite file is used.
DATABASE_URL = os.environ.get("DATABASE_URL", "")


def _run(sql, args=()):
    """Run one statement on a fresh connection; return the first row of a SELECT."""
    if DATABASE_URL:
        import psycopg
        conn, sql = psycopg.connect(DATABASE_URL), sql.replace("?", "%s")
    else:
        conn = sqlite3.connect(Path(__file__).with_name("users.db"))
    try:
        cur = conn.execute(sql, args)
        row = cur.fetchone() if cur.description else None
        conn.commit()
        return row and tuple(bytes(v) if isinstance(v, memoryview) else v for v in row)
    finally:
        conn.close()


_run("CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY, name TEXT, salt BYTEA, pw BYTEA)")
_run("CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, email TEXT, expires DOUBLE PRECISION)")
LOCK = threading.RLock()
PENDING, TRIES = {}, {}

def _hash(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)

def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def _limit(key, most=6, window=600):
    now = time.time()
    TRIES[key] = [t for t in TRIES.get(key, []) if now - t < window]
    if len(TRIES[key]) >= most:
        raise ValueError("Too many attempts. Wait 10 minutes and try again.")
    TRIES[key].append(now)

def _send(email, code):
    key = os.environ.get("BREVO_API_KEY")
    if key:
        body = {"sender": {"email": os.environ.get("MAIL_FROM", ""), "name": "Pyxelplot"}, "to": [{"email": email}],
                "subject": "Your Pyxelplot code", "textContent": f"Your code is {code}. It expires in 10 minutes."}
        req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", json.dumps(body).encode(),
                                     {"api-key": key, "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).close()
        return
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    if not (user and password):
        print(f"[dev] OTP for {email}: {code}", flush=True)
        return
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = "Your Pyxelplot code", user, email
    msg.set_content(f"Your code is {code}. It expires in 10 minutes.")
    with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"), 465, timeout=15) as s:
        s.login(user, password)
        s.send_message(msg)

def start(kind, data):
    """Step 1 of sign up / sign in: check the details, then e-mail a code."""
    email = str(data.get("email", "")).strip().lower()
    pw = str(data.get("password", ""))
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Enter a valid e-mail address.")
    with LOCK:
        _limit(email)
        row = _run("SELECT name,salt,pw FROM users WHERE email=?", (email,))
        if kind == "signup":
            if len(pw) < 8 or not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
                raise ValueError("Use 8 or more characters with letters and numbers.")
            if row:
                raise ValueError("This e-mail already has an account. Sign in instead.")
            salt = secrets.token_bytes(16)
            user = (str(data.get("name", "")).strip()[:60] or email.split("@")[0], salt, _hash(pw, salt))
        else:
            if not row or not hmac.compare_digest(_hash(pw, row[1]), row[2]):
                raise ValueError("Wrong e-mail or password.")
            user = None
        code = f"{secrets.randbelow(10**6):06d}"
        PENDING[email] = {"code": _digest(code), "expires": time.time() + 600, "left": 5, "user": user}
    _send(email, code)

def verify(data):
    email = str(data.get("email", "")).strip().lower()
    with LOCK:
        p = PENDING.get(email)
        if not p or time.time() > p["expires"] or p["left"] <= 0:
            raise ValueError("Code expired. Start again.")
        p["left"] -= 1
        if not hmac.compare_digest(p["code"], _digest(str(data.get("code", "")))):
            raise ValueError("That code is not right.")
        del PENDING[email]
        if p["user"]:
            _run("INSERT INTO users VALUES(?,?,?,?) ON CONFLICT (email) DO NOTHING", (email, *p["user"]))
        token = secrets.token_urlsafe(32)
        _run("INSERT INTO sessions VALUES(?,?,?)", (_digest(token), email, time.time() + 7 * 86400))
    return token

def who(token):
    with LOCK:
        row = _run("SELECT u.name FROM sessions s JOIN users u USING(email) WHERE token=? AND expires>?",
                   (_digest(token), time.time()))
    return row and row[0]

def logout(token):
    with LOCK:
        _run("DELETE FROM sessions WHERE token=?", (_digest(token),))

FEEDBACK_TO = os.environ.get("FEEDBACK_TO", "mbprojects000@gmail.com")

def feedback(data):
    """E-mail one feedback message to the team, using the same mail settings as the codes."""
    message = str(data.get("message", "")).strip()
    reply = str(data.get("email", "")).strip()
    if not 5 <= len(message) <= 2000:
        raise ValueError("Write between 5 and 2000 characters.")
    if reply and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", reply):
        raise ValueError("Enter a valid e-mail address, or leave it empty.")
    with LOCK:
        _limit("feedback", most=20)  # shared limit, so nobody can flood the inbox
    subject, text = "Pyxelplot feedback", f"From: {reply or 'not given'}\n\n{message}"
    key = os.environ.get("BREVO_API_KEY")
    if key:
        body = {"sender": {"email": os.environ.get("MAIL_FROM", ""), "name": "Pyxelplot"}, "to": [{"email": FEEDBACK_TO}],
                "subject": subject, "textContent": text}
        if reply:
            body["replyTo"] = {"email": reply}
        req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", json.dumps(body).encode(),
                                     {"api-key": key, "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).close()
        return
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    if not (user and password):
        raise OSError("Mail is not set up.")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, FEEDBACK_TO
    if reply:
        msg["Reply-To"] = reply
    msg.set_content(text)
    with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"), 465, timeout=15) as s:
        s.login(user, password)
        s.send_message(msg)
