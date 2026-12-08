import os, sys, re, json, time, shutil, signal, zipfile, sqlite3, secrets, threading, subprocess
from collections import deque
from pathlib import Path
try:
    import psutil
except Exception:
    psutil = None
from flask import Flask, request, session, redirect, jsonify, render_template, abort, Response
from werkzeug.security import generate_password_hash, check_password_hash

BASE = Path(__file__).parent
ON_VERCEL = bool(os.environ.get("VERCEL"))
DATA = Path(os.environ.get("DATA_DIR", "/tmp/voidx" if ON_VERCEL else BASE / "data")).resolve()
PROJ = DATA / "projects"
PROJ.mkdir(parents=True, exist_ok=True)
DB = DATA / "voidx.db"
MAX_ZIP = 15 * 1024 * 1024
REG = os.environ.get("ALLOW_REGISTER", "1") == "1"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_ZIP + 512 * 1024
kf = DATA / ".secret"
if not kf.exists():
    kf.write_text(secrets.token_hex(32))
app.secret_key = os.environ.get("SECRET_KEY") or kf.read_text()
app.config.update(SESSION_COOKIE_NAME="voidx_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30)

procs, installing, hist, cache, last = {}, set(), {}, {}, {}
lock = threading.Lock()
ALIAS = {"telegram": "python-telegram-bot", "cv2": "opencv-python-headless", "PIL": "Pillow", "yaml": "pyyaml",
         "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "sklearn": "scikit-learn", "pyrogram": "pyrogram tgcrypto",
         "telethon": "telethon", "flask_cors": "flask-cors", "jwt": "pyjwt", "dateutil": "python-dateutil", "Crypto": "pycryptodome"}


ALIAS.update({"telebot": "pyTelegramBotAPI", "magic": "python-magic", "serial": "pyserial", "docx": "python-docx", "fitz": "PyMuPDF",
              "git": "GitPython", "skimage": "scikit-image", "psycopg2": "psycopg2-binary", "MySQLdb": "mysqlclient", "OpenSSL": "pyopenssl",
              "discord": "discord.py", "nacl": "pynacl", "socks": "pysocks", "attr": "attrs", "dns": "dnspython", "slugify": "python-slugify",
              "multipart": "python-multipart", "jose": "python-jose", "flask_sqlalchemy": "flask-sqlalchemy", "flask_login": "flask-login",
              "flask_socketio": "flask-socketio", "flask_migrate": "flask-migrate", "flask_wtf": "flask-wtf", "googleapiclient": "google-api-python-client"})

PGURL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")


class _Cur:
    def __init__(self, cur): self.cur = cur
    def _d(self, r): return None if r is None else dict(zip([d[0] for d in self.cur.description], r))
    def fetchone(self): return self._d(self.cur.fetchone())
    def fetchall(self): return [self._d(r) for r in self.cur.fetchall()]


class _PG:
    def __init__(self):
        import ssl
        from urllib.parse import urlparse, unquote
        import pg8000.dbapi as d
        u = urlparse(PGURL)
        self.c = d.connect(user=unquote(u.username or ""), password=unquote(u.password or ""), host=u.hostname,
                           port=u.port or 5432, database=(u.path or "/postgres").lstrip("/"), ssl_context=ssl.create_default_context())
    def execute(self, sql, params=()):
        cur = self.c.cursor()
        cur.execute(sql.replace("?", "%s"), tuple(params))
        return _Cur(cur)
    def __enter__(self): return self
    def __exit__(self, t, v, tb):
        try:
            self.c.rollback() if t else self.c.commit()
        finally:
            self.c.close()


def db():
    if PGURL: return _PG()
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init():
    pk = "serial primary key" if PGURL else "integer primary key"
    with db() as c:
        c.execute(f"create table if not exists users(id {pk}, name text unique, pw text, admin integer default 0)")
        c.execute("create table if not exists projects(id text primary key, uid integer, name text, cmd text, want integer default 0, created double precision)")
        au, ap = (os.environ.get("ADMIN_USER") or "").strip().lower(), os.environ.get("ADMIN_PASS")
        if au and ap and not c.execute("select 1 from users where name=?", (au,)).fetchone():
            c.execute("insert into users(name,pw,admin) values(?,?,1)", (au, generate_password_hash(ap)))


def warnings():
    w = []
    if ON_VERCEL and not PGURL: w.append("No database connected, so accounts will not be saved. Add a Postgres DATABASE_URL in the Vercel environment variables.")
    if ON_VERCEL and not os.environ.get("SECRET_KEY"): w.append("Add SECRET_KEY in the Vercel environment variables, otherwise logins will drop.")
    return " ".join(w)

def pdir(p): return PROJ / p
def src(p): return PROJ / p / "app"
def logf(p): return PROJ / p / "console.log"
def port_for(p): return 20000 + int(p, 16) % 20000
def alive(p): return p in procs and procs[p].poll() is None
def log(p, m):
    with open(logf(p), "ab") as f: f.write(("[voidx] " + m + "\n").encode())
def set_want(p, v):
    with db() as c: c.execute("update projects set want=? where id=?", (v, p))
def row(p):
    with db() as c: return c.execute("select * from projects where id=?", (p,)).fetchone()


def detect_cmd(p):
    s = src(p)
    ent = next((n for n in ("main.py", "app.py", "bot.py", "run.py", "index.py", "server.py", "start.py", "wsgi.py") if (s / n).exists()), None)
    if not ent:
        fs = sorted(s.glob("*.py"))
        ent = fs[0].name if fs else "main.py"
    t = (s / ent).read_text(errors="ignore") if (s / ent).exists() else ""
    mod = ent[:-3]
    v = re.search(r"^(\w+)\s*=\s*FastAPI\(", t, re.M)
    if v and "uvicorn.run" not in t: return f"python -m uvicorn {mod}:{v.group(1)} --host 0.0.0.0 --port $PORT"
    v = re.search(r"^(\w+)\s*=\s*Flask\(", t, re.M)
    if v and ".run(" not in t: return f"python -m gunicorn -b 0.0.0.0:$PORT {mod}:{v.group(1)}"
    return "python " + ent

def detect_pkgs(p, force_scan=False):
    s = src(p)
    rq = s / "requirements.txt"
    if not force_scan and rq.exists() and not rq.read_text(errors="ignore").startswith("# generated by VOIDX"):
        return [l.strip() for l in rq.read_text(errors="ignore").splitlines() if l.strip() and not l.strip().startswith(("#", "-"))]
    mods = set()
    for f in s.rglob("*.py"):
        for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", f.read_text(errors="ignore"), re.M): mods.add(m.group(1))
    local = {f.stem for f in s.rglob("*.py")} | {d.name for d in s.rglob("*") if d.is_dir()}
    return [ALIAS.get(m, m) for m in sorted(mods) if m not in sys.stdlib_module_names and m not in local]


def pkglist(p):
    f = pdir(p) / "packages.txt"
    return f.read_text().split("\n") if f.exists() and f.read_text().strip() else []


def pip_install(p, pk):
    libs = pdir(p) / "libs"
    libs.mkdir(exist_ok=True)
    for x in pk:
        log(p, "installing " + x)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "--disable-pip-version-check", "--target", str(libs)] + x.split(),
                           capture_output=True, text=True, timeout=900)
        if r.returncode: log(p, "failed: " + x + "\n" + r.stderr[-500:])


SECRET_ENV = ("ADMIN_PASS", "ADMIN_USER", "SECRET_KEY", "DATABASE_URL", "POSTGRES_URL", "DATA_DIR")
KINDS = [("Telegram bot", {"telegram", "pyrogram", "telethon", "aiogram", "telebot", "pytelegrambotapi", "python_telegram_bot"}),
         ("Discord bot", {"discord", "nextcord", "disnake", "py_cord"}), ("Slack bot", {"slack_bolt", "slack_sdk", "slack"}), ("Twitch bot", {"twitchio"}), ("WhatsApp bot", {"pywhatkit", "twilio", "neonize"}), ("FastAPI", {"fastapi"}), ("Flask", {"flask"}),
         ("Django", {"django"}), ("Web app", {"aiohttp", "sanic", "tornado", "bottle", "quart", "streamlit"})]


def penv(p):
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.update(load_env(p))
    libs = str(pdir(p) / "libs")
    env.update(PYTHONPATH=libs + os.pathsep + str(src(p)), PYTHONUNBUFFERED="1", PORT=str(port_for(p)), PIP_TARGET=libs,
               PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1", PATH=libs + "/bin" + os.pathsep + os.environ.get("PATH", ""))
    return env


def kind_of(p, pk):
    names = {re.split(r"[=<>~!\[ ;]", x)[0].lower().replace("-", "_") for x in pk}
    for k, ms in KINDS:
        if names & ms: return k
    return "Python"


pcache = {}
def listening(p):
    t = pcache.get(p)
    if t and time.time() - t[0] < 3: return t[1]
    port = None
    if psutil and alive(p):
        try:
            root = psutil.Process(procs[p].pid)
            ports = []
            for x in [root] + root.children(recursive=True):
                fn = getattr(x, "net_connections", None) or x.connections
                ports += [c.laddr.port for c in fn(kind="inet") if c.status == "LISTEN" and c.laddr]
            port = port_for(p) if port_for(p) in ports else (ports[0] if ports else None)
        except Exception:
            pass
    pcache[p] = (time.time(), port)
    return port


def start(p):
    with lock:
        if alive(p): return
        r = row(p)
        if not r: return
        env = penv(p)
        cmd = re.sub(r"^python3?\b", sys.executable, r["cmd"])
        lg = logf(p)
        if lg.exists() and lg.stat().st_size > 2_000_000: lg.write_bytes(lg.read_bytes()[-200_000:])
        log(p, "starting: " + r["cmd"])
        out = open(lg, "ab")
        procs[p] = subprocess.Popen(cmd, shell=True, cwd=src(p), env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        last[p] = time.time()


def stop(p):
    pr = procs.get(p)
    if pr and pr.poll() is None:
        try:
            os.killpg(pr.pid, signal.SIGTERM)
            pr.wait(6)
        except Exception:
            try: os.killpg(pr.pid, signal.SIGKILL)
            except Exception: pass
        log(p, "stopped")


def write_reqs(p, pk):
    rq = src(p) / "requirements.txt"
    if rq.exists() and not rq.read_text(errors="ignore").startswith("# generated by VOIDX"): return
    lines = []
    for x in pk:
        lines += x.split() if not re.search(r"[=<>~!\[]", x) else [x]
    rq.write_text("# generated by VOIDX\n" + ("".join(l + "\n" for l in lines) if lines else "# no third-party packages detected\n"))


def rescan(p):
    installing.add(p)
    try:
        pk = list(dict.fromkeys(detect_pkgs(p, True) + [x for x in pkglist(p) if x]))
        (pdir(p) / "packages.txt").write_text("\n".join(pk))
        write_reqs(p, pk)
        pip_install(p, pk)
        log(p, "scan finished")
    except Exception as e:
        log(p, "scan error: " + str(e))
    finally:
        installing.discard(p)


def load_env(p):
    try: return json.load(open(pdir(p) / "env.json"))
    except Exception: return {}


def up(p): return int(time.time() - last.get(p, time.time())) if alive(p) else 0


def deploy(p):
    installing.add(p)
    try:
        stop(p)
        pk = list(dict.fromkeys(detect_pkgs(p) + [x for x in pkglist(p) if x]))
        cm = (row(p) or {"cmd": ""})["cmd"]
        for w in ("uvicorn", "gunicorn"):
            if w in cm and not any(x.lower().startswith(w) for x in pk): pk.append(w)
        (pdir(p) / "kind.txt").write_text(kind_of(p, pk))
        (pdir(p) / "packages.txt").write_text("\n".join(pk))
        write_reqs(p, pk)
        pip_install(p, pk)
        set_want(p, 1)
        start(p)
    except Exception as e:
        log(p, "deploy error: " + str(e))
    finally:
        installing.discard(p)


def sample(p):
    if not psutil: return
    try:
        root = psutil.Process(procs[p].pid)
        tree = [root] + root.children(recursive=True)
        cpu = sum(cache.setdefault(x.pid, x).cpu_percent(None) for x in tree) / (psutil.cpu_count() or 1)
        mem = sum(x.memory_info().rss for x in tree) / psutil.virtual_memory().total * 100
        hist.setdefault(p, deque(maxlen=60)).append([round(cpu, 1), round(mem, 1)])
    except Exception:
        pass


def watchdog():
    while True:
        time.sleep(5)
        try:
            with db() as c: rows = c.execute("select id,want from projects").fetchall()
            for r in rows:
                p = r["id"]
                if alive(p): sample(p)
                elif r["want"] and p not in installing and time.time() - last.get(p, 0) > 10: start(p)
        except Exception:
            pass


def unpack(f, p):
    d = src(p)
    d.mkdir(parents=True, exist_ok=True)
    tmp = pdir(p) / "up.zip"
    f.save(tmp)
    if tmp.stat().st_size > MAX_ZIP: raise ValueError("Zip exceeds 15 MB")
    with zipfile.ZipFile(tmp) as z:
        infos = [i for i in z.infolist() if not i.filename.startswith("__MACOSX")]
        if sum(i.file_size for i in infos) > 150 * 1024 * 1024: raise ValueError("Unzipped size too large")
        names = [i.filename for i in infos]
        strip = len({n.split("/")[0] for n in names}) == 1 and all("/" in n for n in names)
        for i in infos:
            n = i.filename.split("/", 1)[1] if strip else i.filename
            if not n or n.endswith("/"): continue
            t = (d / n).resolve()
            if d.resolve() not in t.parents: raise ValueError("Unsafe path in zip")
            t.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as s, open(t, "wb") as o: shutil.copyfileobj(s, o)
    tmp.unlink()


def save_files(files, p):
    d = src(p)
    d.mkdir(parents=True, exist_ok=True)
    got = False
    for f in files:
        name = os.path.basename((f.filename or "").replace("\\", "/"))
        if not name or name in (".", ".."): continue
        got = True
        if name.lower().endswith(".zip"):
            unpack(f, p)
        else:
            t = d / name
            f.save(t)
            if t.stat().st_size > MAX_ZIP:
                t.unlink()
                raise ValueError(name + " exceeds 15 MB")
    if not got: raise ValueError("No file selected")


def fix_cmd(p):
    r = row(p)
    m = re.search(r"[\w./-]+\.py", r["cmd"]) if r else None
    if r and m and not (src(p) / m.group(0)).exists():
        with db() as c: c.execute("update projects set cmd=? where id=?", (detect_cmd(p), p))

def kind(p):
    f = pdir(p) / "kind.txt"
    return f.read_text() if f.exists() else "Python"


def auth(fn):
    def w(*a, **k):
        if not session.get("uid"): return jsonify(error="Login required"), 401
        return fn(*a, **k)
    w.__name__ = fn.__name__
    return w


def owned(p):
    r = row(p)
    if not r or (r["uid"] != session.get("uid") and not session.get("admin")): abort(404)
    return r


def safe(p, rel):
    d = src(p).resolve()
    t = (d / rel.lstrip("/")).resolve()
    if t != d and d not in t.parents: abort(400)
    return t


@app.errorhandler(413)
def big(e): return jsonify(error="File exceeds 15 MB"), 413


@app.route("/")
def index(): return redirect("/dashboard" if session.get("uid") else "/login")


@app.route("/health")
def health(): return "ok"


@app.get("/api/stats")
def stats():
    u = pj = 0
    try:
        with db() as c:
            u = c.execute("select count(*) as n from users").fetchone()["n"]
            pj = c.execute("select count(*) as n from projects").fetchone()["n"]
    except Exception:
        pass
    return jsonify(users=u, projects=pj, running=sum(1 for k in list(procs) if alive(k)))


@app.route("/login", methods=["GET", "POST"])
def login():
    err = None
    if request.method == "POST":
        n = request.form.get("username", "").strip().lower()
        u = None
        try:
            with db() as c: u = c.execute("select * from users where name=?", (n,)).fetchone()
        except Exception:
            err = "Database error. Check DATABASE_URL."
        if u and check_password_hash(u["pw"], request.form.get("password", "")):
            session.clear(); session.permanent = True
            session.update(uid=u["id"], admin=u["admin"])
            return redirect("/dashboard")
        err = err or "Invalid username or password"
    return render_template("login.html", err=err, mode="login", reg=REG, warn=warnings())


@app.route("/register", methods=["GET", "POST"])
def register():
    if not REG: abort(404)
    err = None
    if request.method == "POST":
        n, pw, pw2 = request.form.get("username", "").strip().lower(), request.form.get("password", ""), request.form.get("confirm", "")
        if not re.fullmatch(r"[a-z0-9_]{3,24}", n): err = "Username: 3-24 letters, numbers or underscore"
        elif len(pw) < 6: err = "Password must be at least 6 characters"
        elif pw != pw2: err = "Passwords do not match"
        else:
            try:
                with db() as c:
                    if c.execute("select 1 from users where name=?", (n,)).fetchone(): err = "Username already taken"
                    else:
                        c.execute("insert into users(name,pw) values(?,?)", (n, generate_password_hash(pw)))
                        u = c.execute("select * from users where name=?", (n,)).fetchone()
                if not err:
                    session.clear(); session.permanent = True
                    session.update(uid=u["id"], admin=0)
                    return redirect("/dashboard")
            except Exception:
                err = "Database error. Check DATABASE_URL."
    return render_template("login.html", err=err, mode="register", reg=REG, warn=warnings())


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.route("/dashboard")
def dashboard():
    if not session.get("uid"): return redirect("/login")
    return render_template("dash.html")


@app.route("/project/<p>")
def project(p):
    if not session.get("uid"): return redirect("/login")
    owned(p)
    return render_template("project.html", pid=p)


@app.get("/api/projects")
@auth
def plist():
    with db() as c:
        rs = c.execute("select * from projects" if session.get("admin") else "select * from projects where uid=?", () if session.get("admin") else (session["uid"],)).fetchall()
    return jsonify([dict(id=r["id"], name=r["name"], running=alive(r["id"]), installing=r["id"] in installing, kind=kind(r["id"]), uptime=up(r["id"])) for r in rs])


@app.post("/api/projects")
@auth
def create():
    fs = [f for f in request.files.getlist("file") if f.filename]
    if not fs: return jsonify(error="Choose a .py or .zip file"), 400
    p = secrets.token_hex(4)
    try: save_files(fs, p)
    except Exception as e:
        shutil.rmtree(pdir(p), ignore_errors=True)
        return jsonify(error=str(e)), 400
    nm = (request.form.get("name") or "").strip() or os.path.splitext(os.path.basename(fs[0].filename))[0] or "Unnamed"
    with db() as c: c.execute("insert into projects values(?,?,?,?,1,?)", (p, session["uid"], nm[:40], detect_cmd(p), time.time()))
    threading.Thread(target=deploy, args=(p,), daemon=True).start()
    return jsonify(id=p)


@app.post("/api/p/<p>/<act>")
@auth
def action(p, act):
    owned(p)
    j = request.get_json(silent=True) or {}
    if act == "start": set_want(p, 1); start(p)
    elif act == "stop": set_want(p, 0); stop(p)
    elif act == "restart": stop(p); set_want(p, 1); start(p)
    elif act == "cmd":
        with db() as c: c.execute("update projects set cmd=? where id=?", (str(j.get("cmd", ""))[:300], p))
    elif act == "pkg":
        x = str(j.get("name", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-\[\]=<>~! ,]+", x): return jsonify(error="Invalid package"), 400
        pk = [y for y in pkglist(p) if y] + [x]
        (pdir(p) / "packages.txt").write_text("\n".join(dict.fromkeys(pk)))
        threading.Thread(target=pip_install, args=(p, [x]), daemon=True).start()
    elif act == "unpkg":
        (pdir(p) / "packages.txt").write_text("\n".join(y for y in pkglist(p) if y and y != j.get("name")))
    elif act == "rename":
        n = str(j.get("name", "")).strip()[:40]
        if not n: return jsonify(error="Name required"), 400
        with db() as c: c.execute("update projects set name=? where id=?", (n, p))
    elif act == "setenv":
        k, v = str(j.get("key", "")).strip(), str(j.get("value", ""))[:2000]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k) or k in ("PATH", "PYTHONPATH", "PORT", "HOME", "LD_PRELOAD"): return jsonify(error="Invalid variable name"), 400
        e = load_env(p); e[k] = v
        (pdir(p) / "env.json").write_text(json.dumps(e))
    elif act == "delenv":
        e = load_env(p); e.pop(str(j.get("key", "")), None)
        (pdir(p) / "env.json").write_text(json.dumps(e))
    elif act == "scan":
        threading.Thread(target=rescan, args=(p,), daemon=True).start()
    elif act == "exec":
        cmd = str(j.get("cmd", "")).strip()[:500]
        if not cmd: return jsonify(out="")
        cmd = re.sub(r"^python3?\b", sys.executable, cmd)
        try:
            r = subprocess.run(cmd, shell=True, cwd=src(p), env=penv(p), capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
            out = (r.stdout + r.stderr)[-20000:] + f"[exit {r.returncode}]"
        except subprocess.TimeoutExpired:
            out = "[timed out after 100 s]"
        return jsonify(out=out)
    elif act == "deploy":
        fs = [f for f in request.files.getlist("file") if f.filename]
        if not fs: return jsonify(error="No file"), 400
        stop(p)
        if any(f.filename.lower().endswith(".zip") for f in fs): shutil.rmtree(src(p), ignore_errors=True)
        try: save_files(fs, p)
        except Exception as e: return jsonify(error=str(e)), 400
        fix_cmd(p)
        threading.Thread(target=deploy, args=(p,), daemon=True).start()
    elif act == "delete":
        stop(p); set_want(p, 0)
        with db() as c: c.execute("delete from projects where id=?", (p,))
        shutil.rmtree(pdir(p), ignore_errors=True)
    else: abort(404)
    return jsonify(ok=True)


@app.get("/api/p/<p>/status")
@auth
def status(p):
    r = owned(p)
    lg = ""
    try:
        with open(logf(p), "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 30000)); lg = f.read().decode(errors="replace")
    except FileNotFoundError: pass
    return jsonify(name=r["name"], cmd=r["cmd"], running=alive(p), installing=p in installing, log=lg,
                   hist=list(hist.get(p, [])), packages=[x for x in pkglist(p) if x], port=port_for(p), kind=kind(p), web=bool(listening(p)), uptime=up(p), env=list(load_env(p).keys()))


@app.route("/api/p/<p>/files")
@auth
def files(p):
    owned(p)
    d = safe(p, request.args.get("path", ""))
    if not d.is_dir(): abort(404)
    es = sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    return jsonify([dict(name=e.name, dir=e.is_dir(), size=e.stat().st_size) for e in es])


@app.route("/api/p/<p>/file", methods=["GET", "PUT", "DELETE"])
@auth
def file(p):
    owned(p)
    if request.method == "PUT":
        j = request.get_json(force=True)
        t = safe(p, j["path"]); t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(j.get("content", ""))
        return jsonify(ok=True)
    t = safe(p, request.args.get("path", ""))
    if request.method == "DELETE":
        shutil.rmtree(t) if t.is_dir() else t.unlink()
        return jsonify(ok=True)
    if not t.is_file() or t.stat().st_size > 1_000_000: return jsonify(error="Cannot open this file"), 400
    return jsonify(content=t.read_text(errors="replace"))


@app.post("/api/p/<p>/upload")
@auth
def upload(p):
    owned(p)
    d = safe(p, request.form.get("path", ""))
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in request.files.getlist("file"):
        name = os.path.basename((f.filename or "").replace("\\", "/"))
        if name:
            f.save(d / name); n += 1
    return jsonify(ok=True, n=n)


METHODS = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]


@app.route("/run/<p>", defaults={"path": ""}, methods=METHODS)
@app.route("/run/<p>/", defaults={"path": ""}, methods=METHODS)
@app.route("/run/<p>/<path:path>", methods=METHODS)
def proxy(p, path):
    import urllib.request, urllib.error
    if not row(p) or not alive(p): return "Project is not running", 503
    pre = "/run/" + p
    port = listening(p) or port_for(p)
    qs = "?" + request.query_string.decode() if request.query_string else ""
    hd = {k: v for k, v in request.headers if k.lower() not in ("host", "content-length", "connection", "cookie", "accept-encoding")}
    ck = "; ".join(x for x in request.headers.get("Cookie", "").split("; ") if x and not x.startswith("voidx_session="))
    if ck: hd["Cookie"] = ck
    hd.update({"Accept-Encoding": "identity", "X-Forwarded-Prefix": pre, "X-Forwarded-Host": request.host, "X-Forwarded-Proto": request.headers.get("X-Forwarded-Proto", request.scheme)})

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k): return None
    rq = urllib.request.Request(f"http://127.0.0.1:{port}/{path}{qs}", data=request.get_data() or None, method=request.method, headers=hd)
    try: r = urllib.request.build_opener(NoRedirect).open(rq, timeout=60)
    except urllib.error.HTTPError as e: r = e
    except Exception: return "Cannot reach the app. Make sure it starts a web server (use the PORT environment variable).", 502
    body, out = r.read(), []
    for k, v in r.headers.items():
        lk = k.lower()
        if lk in ("transfer-encoding", "connection", "content-encoding", "content-length"): continue
        if lk == "location":
            v = re.sub(r"^https?://[^/]+", "", v)
            if v.startswith("/") and not v.startswith("//"): v = pre + v
        elif lk == "set-cookie": v = re.sub(r"(?i)path=/(?=;|$)", f"Path={pre}/", v)
        out.append((k, v))
    if "text/html" in (r.headers.get("Content-Type") or "").lower():
        t = body.decode("utf-8", "replace")
        t = re.sub(r"""((?:href|src|action)\s*=\s*["'])/(?!/)""", lambda m: m.group(1) + pre + "/", t)
        js = ('<script>(function(){var P="%s";function f(u){return typeof u=="string"&&u[0]=="/"&&u[1]!="/"&&u.indexOf(P+"/")!=0?P+u:u}'
              'var F=window.fetch;window.fetch=function(u,o){return F.call(this,f(u),o)};var O=XMLHttpRequest.prototype.open;'
              'XMLHttpRequest.prototype.open=function(){arguments[1]=f(arguments[1]);return O.apply(this,arguments)}})()</script>') % pre
        t = re.sub(r"(?i)<head[^>]*>", lambda m: m.group(0) + js, t, count=1) if re.search(r"(?i)<head", t) else js + t
        body = t.encode()
    return Response(body, r.status, out)

init()
if not ON_VERCEL:
    threading.Thread(target=watchdog, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), threaded=True)
