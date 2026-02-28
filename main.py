from __future__ import annotations

import html
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "social.db"
SESSIONS: dict[str, int] = {}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = db_conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            bio TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS follows (
            follower_id INTEGER NOT NULL,
            followed_id INTEGER NOT NULL,
            PRIMARY KEY(follower_id, followed_id)
        );

        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            caption TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            vanish_minutes INTEGER
        );
        """
    )
    conn.commit()
    conn.close()


def cleanup_expired(conn: sqlite3.Connection) -> None:
    now = now_utc().isoformat()
    conn.execute("DELETE FROM stories WHERE expires_at <= ?", (now,))
    rows = conn.execute("SELECT id, sent_at, vanish_minutes FROM messages WHERE vanish_minutes IS NOT NULL").fetchall()
    for row in rows:
        sent = datetime.fromisoformat(row["sent_at"])
        if sent + timedelta(minutes=row["vanish_minutes"]) <= now_utc():
            conn.execute("DELETE FROM messages WHERE id = ?", (row["id"],))
    conn.commit()


def render_page(title: str, content: str, user: sqlite3.Row | None, flash: str = "") -> str:
    auth_links = (
        f'<a href="/u/{quote(user["username"])}">@{html.escape(user["username"])}</a> <a href="/logout">Déconnexion</a>'
        if user
        else '<a href="/login">Connexion</a> <a href="/register">Créer un compte</a>'
    )
    flash_html = f'<p class="flash">{html.escape(flash)}</p>' if flash else ""
    return f"""<!doctype html>
<html lang='fr'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>
<title>{html.escape(title)}</title><link rel='stylesheet' href='/static/styles.css'></head>
<body><header><a class='logo' href='/'>SnapChatApp</a><nav>{auth_links}</nav></header>
<main>{flash_html}{content}</main></body></html>"""


class AppHandler(BaseHTTPRequestHandler):
    def current_user(self, conn: sqlite3.Connection):
        cookie = cookies.SimpleCookie(self.headers.get("Cookie"))
        sid = cookie.get("sid")
        if not sid:
            return None
        user_id = SESSIONS.get(sid.value)
        if not user_id:
            return None
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    def parse_post(self) -> dict[str, str]:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        return {k: v[0] for k, v in parse_qs(body).items()}

    def send_html(self, page: str, code: int = 200, set_cookie: str | None = None):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(page.encode("utf-8"))

    def redirect(self, location: str, set_cookie: str | None = None):
        self.send_response(302)
        self.send_header("Location", location)
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()

    def do_GET(self):
        conn = db_conn()
        cleanup_expired(conn)
        user = self.current_user(conn)
        parsed = urlparse(self.path)

        if parsed.path == "/static/styles.css":
            css = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/css")
            self.end_headers()
            self.wfile.write(css.encode("utf-8"))
            conn.close()
            return

        if parsed.path == "/":
            stories = conn.execute(
                """SELECT stories.*, users.username FROM stories
                   JOIN users ON users.id = stories.user_id
                   ORDER BY created_at DESC"""
            ).fetchall()
            users = conn.execute("SELECT username FROM users ORDER BY username").fetchall()
            story_cards = "".join(
                f"<article class='card'><p><b><a href='/u/{quote(s['username'])}'>@{html.escape(s['username'])}</a></b></p>"
                f"<p>{html.escape(s['caption'])}</p><small>Expire: {s['expires_at'][:16]} UTC</small></article>"
                for s in stories
            ) or "<p>Aucune story active.</p>"
            users_html = " ".join(
                f"<a class='chip' href='/u/{quote(u['username'])}'>@{html.escape(u['username'])}</a>" for u in users
            ) or "<p>Aucun utilisateur.</p>"
            content = (
                "<h1>Application hybride WhatsApp + Snapchat + Instagram</h1>"
                "<p>Stories publiques + abonnements + messages éphémères.</p>"
                f"<h2>Stories publiques</h2>{story_cards}<h2>Utilisateurs</h2><div>{users_html}</div>"
            )
            self.send_html(render_page("Accueil", content, user))

        elif parsed.path == "/register":
            form = """
            <h1>Créer un compte</h1><form method='post' class='card form'>
            <input name='username' placeholder='Nom utilisateur' required maxlength='30'>
            <input name='password' type='password' placeholder='Mot de passe' required>
            <textarea name='bio' placeholder='Bio'></textarea>
            <button>Créer</button></form>"""
            self.send_html(render_page("Créer un compte", form, user))

        elif parsed.path == "/login":
            form = """
            <h1>Connexion</h1><form method='post' class='card form'>
            <input name='username' placeholder='Nom utilisateur' required>
            <input name='password' type='password' placeholder='Mot de passe' required>
            <button>Se connecter</button></form>"""
            self.send_html(render_page("Connexion", form, user))

        elif parsed.path.startswith("/u/"):
            username = parsed.path.split("/u/", 1)[1].lower()
            profile = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not profile:
                self.send_html(render_page("Introuvable", "<h1>Profil introuvable</h1>", user), code=404)
            else:
                stories = conn.execute(
                    "SELECT * FROM stories WHERE user_id = ? ORDER BY created_at DESC", (profile["id"],)
                ).fetchall()
                followers = conn.execute("SELECT COUNT(*) c FROM follows WHERE followed_id = ?", (profile["id"],)).fetchone()["c"]
                following = conn.execute("SELECT COUNT(*) c FROM follows WHERE follower_id = ?", (profile["id"],)).fetchone()["c"]
                story_html = "".join(
                    f"<article class='card'><p>{html.escape(s['caption'])}</p><small>Expire: {s['expires_at'][:16]} UTC</small></article>"
                    for s in stories
                ) or "<p>Aucune story active.</p>"

                actions = ""
                if user and user["id"] != profile["id"]:
                    actions = (
                        f"<form method='post' action='/follow/{quote(profile['username'])}'><button>S'abonner</button></form>"
                        f"<p><a href='/chat/{quote(profile['username'])}'>Ouvrir le chat</a></p>"
                    )
                if user and user["id"] == profile["id"]:
                    actions += """
                    <section class='card'><h2>Publier une story</h2>
                    <form method='post' action='/story' class='form'>
                    <textarea name='caption' required maxlength='280' placeholder='Votre story'></textarea>
                    <input type='number' name='duration_hours' min='1' max='168' value='24'>
                    <button>Publier (max 1 semaine)</button></form></section>
                    """

                content = (
                    f"<h1>Profil @{html.escape(profile['username'])}</h1><p>{html.escape(profile['bio'] or '')}</p>"
                    f"<p>{followers} abonnés • {following} abonnements</p>{actions}<h2>Stories actives</h2>{story_html}"
                )
                self.send_html(render_page(f"@{profile['username']}", content, user))

        elif parsed.path.startswith("/chat/"):
            if not user:
                self.redirect("/login")
            else:
                username = parsed.path.split("/chat/", 1)[1].lower()
                target = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                if not target:
                    self.send_html(render_page("Chat", "<h1>Utilisateur introuvable</h1>", user), code=404)
                else:
                    messages = conn.execute(
                        """
                        SELECT m.*, su.username AS sender_name FROM messages m
                        JOIN users su ON su.id = m.sender_id
                        WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?)
                        ORDER BY sent_at ASC
                        """,
                        (user["id"], target["id"], target["id"], user["id"]),
                    ).fetchall()
                    mhtml = "".join(
                        f"<article class='card'><p><b>@{html.escape(m['sender_name'])}</b>: {html.escape(m['content'])}</p>"
                        f"<small>{m['sent_at'][:16]} UTC{' • disparaît en ' + str(m['vanish_minutes']) + ' min' if m['vanish_minutes'] else ''}</small></article>"
                        for m in messages
                    ) or "<p>Aucun message.</p>"
                    form = f"""
                    <h1>Chat avec @{html.escape(target['username'])}</h1>
                    <form method='post' class='card form'>
                    <textarea name='content' required maxlength='500' placeholder='Votre message'></textarea>
                    <input type='number' name='vanish_minutes' min='1' max='10080' placeholder='Disparition en minutes (optionnel)'>
                    <button>Envoyer</button></form>{mhtml}
                    """
                    self.send_html(render_page("Chat", form, user))

        elif parsed.path == "/logout":
            cookie = "sid=; HttpOnly; Path=/; Max-Age=0"
            self.redirect("/", set_cookie=cookie)

        else:
            self.send_html(render_page("404", "<h1>404</h1>", user), code=404)

        conn.close()

    def do_POST(self):
        conn = db_conn()
        cleanup_expired(conn)
        user = self.current_user(conn)
        parsed = urlparse(self.path)
        data = self.parse_post()

        if parsed.path == "/register":
            username = data.get("username", "").strip().lower()
            password = data.get("password", "").strip()
            bio = data.get("bio", "").strip()
            if not username or not password:
                self.send_html(render_page("Créer", "<p>Champs requis.</p>", user), code=400)
            else:
                try:
                    conn.execute("INSERT INTO users (username, password, bio) VALUES (?, ?, ?)", (username, password, bio))
                    conn.commit()
                    self.redirect("/login")
                except sqlite3.IntegrityError:
                    self.send_html(render_page("Créer", "<p>Nom déjà utilisé.</p>", user), code=400)

        elif parsed.path == "/login":
            username = data.get("username", "").strip().lower()
            password = data.get("password", "").strip()
            account = conn.execute(
                "SELECT * FROM users WHERE username = ? AND password = ?", (username, password)
            ).fetchone()
            if not account:
                self.send_html(render_page("Connexion", "<p>Identifiants invalides.</p>", user), code=401)
            else:
                sid = secrets.token_hex(16)
                SESSIONS[sid] = account["id"]
                cookie = f"sid={sid}; HttpOnly; Path=/; Max-Age=86400"
                self.redirect("/", set_cookie=cookie)

        elif parsed.path == "/story":
            if not user:
                self.redirect("/login")
            else:
                caption = data.get("caption", "").strip()
                duration = int(data.get("duration_hours", "24") or "24")
                duration = max(1, min(duration, 168))
                conn.execute(
                    "INSERT INTO stories (user_id, caption, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (
                        user["id"],
                        caption,
                        now_utc().isoformat(),
                        (now_utc() + timedelta(hours=duration)).isoformat(),
                    ),
                )
                conn.commit()
                self.redirect(f"/u/{quote(user['username'])}")

        elif parsed.path.startswith("/follow/"):
            if not user:
                self.redirect("/login")
            else:
                username = parsed.path.split("/follow/", 1)[1].lower()
                target = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                if target and target["id"] != user["id"]:
                    conn.execute(
                        "INSERT OR IGNORE INTO follows (follower_id, followed_id) VALUES (?, ?)",
                        (user["id"], target["id"]),
                    )
                    conn.commit()
                self.redirect(f"/u/{quote(username)}")

        elif parsed.path.startswith("/chat/"):
            if not user:
                self.redirect("/login")
            else:
                username = parsed.path.split("/chat/", 1)[1].lower()
                target = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
                if target:
                    vanish_raw = data.get("vanish_minutes", "").strip()
                    vanish = int(vanish_raw) if vanish_raw else None
                    if vanish is not None:
                        vanish = max(1, min(vanish, 10080))
                    conn.execute(
                        "INSERT INTO messages (sender_id, receiver_id, content, sent_at, vanish_minutes) VALUES (?, ?, ?, ?, ?)",
                        (user["id"], target["id"], data.get("content", "").strip(), now_utc().isoformat(), vanish),
                    )
                    conn.commit()
                self.redirect(f"/chat/{quote(username)}")

        else:
            self.send_html(render_page("404", "<h1>404</h1>", user), code=404)

        conn.close()


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer(("0.0.0.0", 5000), AppHandler)
    print("Serveur lancé sur http://localhost:5000")
    server.serve_forever()
