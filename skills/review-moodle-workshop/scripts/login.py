"""Sign in to Moodle from a page in the teacher's own browser.

`workshop.py login` serves a one-page form on this computer only
(127.0.0.1), at an address with a random secret in it, and opens the
teacher's browser there. The teacher types their Moodle username and
password into that page; this process sends them once to Moodle, keeps the
token and forgets the password. Nothing typed in the page reaches the agent
that started the command: it only sees what is printed here.

Standard library only, like the rest of the scripts.
"""
import html
import http.server
import secrets
import threading
import urllib.parse
import webbrowser

from moodle import MoodleError

TIMEOUT = 600  # seconds the page waits for the teacher
_MAX_BODY = 64 * 1024

_STYLE = """
body { font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
       margin: 0; background: #f4f5f7; color: #1d2125; }
main { max-width: 26rem; margin: 3rem auto; padding: 2rem; background: #fff;
       border-radius: 12px; box-shadow: 0 1px 4px rgba(0,0,0,.12); }
h1 { font-size: 1.35rem; margin: 0 0 .5rem; }
p { margin: .5rem 0 1rem; }
label { display: block; font-weight: 600; margin: 1rem 0 .25rem; }
input { box-sizing: border-box; width: 100%; padding: .6rem; font: inherit;
        border: 1px solid #8a8d90; border-radius: 6px; }
button { margin-top: 1.5rem; width: 100%; padding: .7rem; font: inherit;
         font-weight: 600; color: #fff; background: #0f6cbf; border: 0;
         border-radius: 6px; cursor: pointer; }
button:hover { background: #0a5196; }
details { margin-top: 1.5rem; }
summary { cursor: pointer; color: #0f6cbf; }
.note { font-size: .9rem; color: #5c6166; }
.error { padding: .75rem; background: #fbe9e9; color: #8c1c1c;
         border-radius: 6px; }
.done { padding: .75rem; background: #e6f4ea; color: #1e5631;
        border-radius: 6px; }
"""


def _page(title, body):
    return (f'<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{_STYLE}</style></head>'
            f'<body><main>{body}</main></body></html>').encode()


def _form(site, action, error="", username=""):
    host = html.escape(urllib.parse.urlsplit(site).netloc or site)
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    return _page("Ligar ao Moodle", f"""
<h1>Ligar ao Moodle</h1>
<p>Entre com o utilizador e a palavra-passe que usa no Moodle
(<strong>{host}</strong>).</p>
{error_html}
<form method="post" action="{html.escape(action)}">
  <label for="username">Utilizador</label>
  <input id="username" name="username" autocomplete="username"
         value="{html.escape(username)}"{"" if username else " autofocus"}>
  <label for="password">Palavra-passe</label>
  <input id="password" name="password" type="password"
         autocomplete="current-password"{" autofocus" if username else ""}>
  <details>
    <summary>Entra no Moodle só com a conta Microsoft?</summary>
    <p class="note">Nesse caso não tem palavra-passe do Moodle. Peça aos
    administradores do Moodle um token para o serviço "Moodle mobile web
    service" e cole-o aqui, deixando os campos acima vazios.</p>
    <label for="token">Token</label>
    <input id="token" name="token" type="password" autocomplete="off">
  </details>
  <button type="submit">Entrar</button>
</form>
<p class="note">A palavra-passe segue deste computador diretamente para o
Moodle, uma única vez, e não fica guardada. O agente não a vê. Fica guardado
apenas um token pessoal, que pode revogar em
<a href="{html.escape(site)}/user/managetoken.php">{host}/user/managetoken.php</a>.</p>
""")


def _done(info):
    name = html.escape(info.get("fullname", ""))
    return _page("Ligado ao Moodle", f"""
<h1>Ligado ao Moodle</h1>
<p class="done">Entrou como <strong>{name}</strong>.</p>
<p>Pode fechar esta janela e voltar ao agente.</p>
""")


def browser_login(site, connect, timeout=TIMEOUT, open_browser=True, announce=print):
    """Serve the sign-in page until `connect` accepts what the teacher typed,
    and return what it returned. `connect(username, password, token)` either
    returns a dict with the user's "fullname" or raises MoodleError with a
    message for the teacher, in Portuguese, shown above the form."""
    secret = "/" + secrets.token_urlsafe(24)
    result = {}
    signed_in = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        # Browsers open spare connections they may never use: each one gets
        # its own thread, and is dropped when idle.
        timeout = 30

        def log_message(self, *args):
            pass  # never print requests: their bodies hold the password

        def _send(self, status, body=b""):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            # Not no-referrer: with it, browsers post the form with
            # "Origin: null", which the origin check below refuses.
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _ours(self):
            # The secret in the path keeps other pages and programs out; the
            # origin check refuses a form posted from any other web page.
            origin = self.headers.get("Origin")
            if self.path != secret or (origin and origin != server.origin):
                self._send(404)
                return False
            return True

        def do_GET(self):
            if self._ours():
                self._send(200, _form(site, secret))

        def do_POST(self):
            if not self._ours():
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > _MAX_BODY:
                self._send(413)
                return
            fields = urllib.parse.parse_qs(self.rfile.read(length).decode(),
                                           keep_blank_values=True)
            field = lambda name: (fields.get(name) or [""])[0]
            username, password, token = field("username").strip(), field("password"), field("token").strip()
            if not token and not (username and password):
                self._send(200, _form(site, secret, "Escreva o utilizador e a "
                                      "palavra-passe.", username))
                return
            try:
                info = connect(username, password, token)
            except MoodleError as error:
                self._send(200, _form(site, secret, str(error), username))
                return
            result["info"] = info
            self._send(200, _done(info))
            signed_in.set()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.origin = f"http://127.0.0.1:{server.server_address[1]}"
    url = server.origin + secret
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        opened = open_browser and webbrowser.open(url)
        announce(("Abri no browser a página de entrada no Moodle. Se não a "
                  "vir, abra este endereço:" if opened else
                  "Abra este endereço no browser para entrar no Moodle:")
                 + f"\n  {url}\nÀ espera, no máximo {timeout // 60} minutos...",
                 flush=True)
        if not signed_in.wait(timeout):
            raise MoodleError(f"ninguém entrou no Moodle em {timeout // 60} "
                              "minutos: corra de novo `workshop.py login`")
    finally:
        server.shutdown()
        server.server_close()
    return result["info"]
