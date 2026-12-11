# Connecting to Moodle

The scripts talk to Moodle with a **personal web service token**: the same
kind of token the Moodle mobile app uses. It acts as the teacher, with exactly
the teacher's permissions, so it can read and grade only the workshops of the
courses they teach.

## What the teacher needs

- A teacher (editing teacher) role in the course of the workshop.
- Python 3.9 or later. On macOS `python3` comes with the Xcode command line
  tools (`xcode-select --install` if it is missing). On Windows, install it
  from python.org and use `py` instead of `python3`.

## Getting the token

You start the sign-in; the teacher types their password in their browser,
never in this conversation.

1. Run `W login` yourself, in the background if your tools allow it: it
   waits up to 10 minutes for the teacher. It serves a sign-in page on this
   computer only (127.0.0.1, at an address with a random secret in it) and
   opens it in the teacher's default browser.

2. Tell the teacher, in their language, that a "Ligar ao Moodle" page has
   opened in their browser, and to sign in there with the username and
   password they use on Moodle. If no page opened, give them the address
   `W login` printed. Never ask them to type the password or the token in
   the chat.

3. The page sends the username and password once to
   `https://moodle.ensinolusofona.pt/login/token.php` (service
   `moodle_mobile_app`), gets the token, checks it, and saves it to
   `~/.config/lusofona-moodle-reviewer/config.json`, readable only by the
   teacher. The password is never stored. A wrong password is shown on the
   page, which waits for another try. Nothing typed on the page reaches you:
   you only see what `W login` prints.

4. It prints "Entrou como <name>", the path of the file where the token is
   saved, and ends. Before running anything else, tell the teacher, with
   the message in step 0 of SKILL.md, who they signed in as, the path of
   that file, that only their account can read it, and that you never see
   the token: the scripts read it from there. Never open or print that
   file. Then run `W list` to confirm.

If they paste their password or the token into the chat anyway, tell them to
revoke that token (below) and sign in again.

### Without a browser on this computer

When the agent runs on a remote machine (over SSH, in a container) the
teacher's browser cannot reach the page. Then give them the exact command to
run **in their own terminal window** on that machine, with the absolute path
of the folder holding this skill's SKILL.md (it depends on the agent and how
the skill was installed, for example under `~/.claude/plugins/`,
`~/.codex/plugins/` or `~/.gemini/skills/`):

```
python3 "<folder of this skill>/scripts/workshop.py" login --terminal
```

It asks for the username and the password (hidden) in the terminal. Not
through you, and not through a shortcut that runs commands inside this
conversation (such as Claude Code's `!` prefix): that would put the password
in the conversation.

## If the login is refused

- **Wrong username or password**: the page says so; they try again.
- **The account signs in through an external login** (e.g. a Microsoft
  button) and has no Moodle password: `token.php` cannot work for it. The
  teacher can ask the Moodle administrators for a token for the "Moodle
  mobile web service", then paste it when running
  `workshop.py login --token` in their own terminal window. Give them the
  exact command, as in "Without a browser on this computer"; never let them
  paste the token in the chat.
- **"ninguém entrou no Moodle em 10 minutos"**: run `W login` again.
- **"Web services are not enabled"** or a similar error: the site
  configuration changed; the administrators have to re-enable the mobile
  web service.

## Revoking and renewing

The token stays valid until revoked. The teacher can see and revoke their
tokens at `https://moodle.ensinolusofona.pt/user/managetoken.php`. After
revoking, or when the scripts say the token is invalid, run `login` again.

## Another Moodle site or a temporary token

`login --url https://other.moodle` stores another address. The environment
variables `MOODLE_URL` and `MOODLE_TOKEN`, when set, take precedence over the
saved configuration.
