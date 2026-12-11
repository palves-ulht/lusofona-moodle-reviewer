#!/usr/bin/env python3
"""Review a peer-assessed Moodle workshop with an AI agent, from the command line.

    workshop.py login                  once: sign in from a page in your browser
    workshop.py list
    workshop.py export 61
    workshop.py prepare exports/ws61/workshop.json
    workshop.py confirm exports/ws61/workshop.json a22508126
    workshop.py formula exports/ws61/workshop.json
    workshop.py decide exports/ws61/workshop.json --formula-ok --missed final --bonus 10
    workshop.py report exports/ws61/workshop.json
    workshop.py plan exports/ws61/workshop.json
    workshop.py publish exports/ws61/publish.json --dry-run
    workshop.py publish exports/ws61/publish.json --only a22508126
    workshop.py publish exports/ws61/publish.json
    workshop.py verify exports/ws61/publish.json
    workshop.py csv exports/ws61/publish.json

Only `publish` without --dry-run writes to Moodle. Everything else reads from
Moodle or works offline on the files under exports/.
"""
import argparse
import csv
import getpass
import importlib.util
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import zipfile
from pathlib import Path, PurePosixPath

# The sibling modules, found however the script is started (python -I leaves
# the script's own folder off the path).
sys.path.insert(0, str(Path(__file__).resolve().parent))

import report as results  # noqa: E402
from login import browser_login  # noqa: E402
from moodle import (CONFIG, DEFAULT_URL, PHASES, PHASE_EVALUATION, Moodle,  # noqa: E402
                    IMG_SRC, MoodleError, current_grades, fetch_token,
                    has_online_text, load_config, rubric, save_config,
                    strip_html)


# What the sign-in page tells the teacher when Moodle says no, by errorcode.
LOGIN_ERRORS = {
    "invalidlogin": "Utilizador ou palavra-passe errados. Tente de novo.",
    "invalidtoken": "O Moodle não aceitou esse token. Confirme que o copiou "
                    "inteiro, ou peça outro.",
    "enablewsdescription": "O Moodle tem os serviços web desligados: só os "
                           "administradores do Moodle o podem resolver.",
    "servicenotavailable": "O Moodle não permite o acesso pela aplicação "
                           "móvel: só os administradores do Moodle o podem "
                           "resolver.",
}


def _connect(base, username, password, token):
    """Get and check a token, save it, and return the user's site info.
    Errors come back in Portuguese, for the sign-in page."""
    try:
        if not token:
            token = fetch_token(base, username, password)
        info = Moodle(base, token).ws("core_webservice_get_site_info")
    except MoodleError as error:
        raise MoodleError(LOGIN_ERRORS.get(error.code) or
                          f"O Moodle recusou a ligação: {error}", error.code)
    except OSError as error:
        raise MoodleError(f"Não foi possível contactar o Moodle em {base}. "
                          f"Confirme a ligação à internet. ({error})")
    save_config({**load_config(), "url": base, "token": token})
    return info


def cmd_login(args):
    """Get a personal web service token and store it in CONFIG. By default
    the teacher signs in on a page this command opens in their browser, so
    the password is never typed where the agent can see it. --terminal asks
    in the terminal instead, for a computer without a browser."""
    base = (args.url or load_config().get("url") or DEFAULT_URL).rstrip("/")
    if args.terminal or args.token:
        print(f"Moodle: {base}")
        token = username = password = ""
        if args.token:
            token = getpass.getpass("Moodle token (hidden): ").strip()
        else:
            username = input("Username (the one you sign in to Moodle with): ").strip()
            password = getpass.getpass("Password (hidden, not stored): ")
        info = _connect(base, username, password, token)
    else:
        info = browser_login(
            base, lambda username, password, token:
            _connect(base, username, password, token),
            open_browser=not args.no_browser)
    print(f"Signed in as {info['fullname']} on {info['sitename']}. "
          f"Token saved to {CONFIG}, readable only by you.")
    print(f"To revoke it later: {base}/user/managetoken.php")


def _workshops(m):
    """Every workshop in every course the token's user is enrolled in."""
    courses = m.ws("core_enrol_get_users_courses", userid=m.userid)
    names = {c["id"]: c["shortname"] for c in courses}
    found = m.ws("mod_workshop_get_workshops_by_courses",
                 courseids=[c["id"] for c in courses])["workshops"]
    return found, names


def _find(m, workshopid):
    found, names = _workshops(m)
    for w in found:
        if w["id"] == workshopid:
            return w, names.get(w["course"], str(w["course"]))
    raise MoodleError(f"workshop {workshopid} not found among your courses")


def cmd_list(m, args):
    found, names = _workshops(m)
    print(f"{'wid':>5} {'cmid':>7} {'phase':<11} {'subs':>5}  name")
    for w in sorted(found, key=lambda x: x["id"]):
        count = m.ws("mod_workshop_get_submissions",
                     workshopid=w["id"], perpage=1)["totalcount"]
        print(f"{w['id']:>5} {w['coursemodule']:>7} "
              f"{PHASES.get(w['phase'], w['phase']):<11} {count:>5}  "
              f"{w['name'][:44]}")
        print(f"{'':>31}{names.get(w['course'], '')[:70]}")


def cmd_export(m, args):
    workshop, course = _find(m, args.workshopid)
    if workshop["strategy"] != "accumulative":
        raise MoodleError(f"grading strategy is {workshop['strategy']!r}; only "
                          f"'accumulative' is supported")
    out = Path(args.out or f"exports/ws{args.workshopid}")
    (out / "files").mkdir(parents=True, exist_ok=True)

    access = m.ws("mod_workshop_get_workshop_access_information",
                  workshopid=args.workshopid)
    if not access.get("canviewallsubmissions"):
        print("warning: your account cannot see every submission here",
              file=sys.stderr)

    submissions = m.ws("mod_workshop_get_submissions",
                       workshopid=args.workshopid, perpage=1000)["submissions"]
    people = set()
    dims = None
    for sub in submissions:
        sub["assessments"] = m.ws("mod_workshop_get_submission_assessments",
                                  submissionid=sub["id"])["assessments"]
        people.add(sub["authorid"])
        people.update(a["reviewerid"] for a in sub["assessments"])
        for a in sub["assessments"]:
            # The summary above only has the total; the per-dimension grades
            # need one form definition call per assessment.
            form = m.ws("mod_workshop_get_assessment_form_definition",
                        assessmentid=a["id"], mode="assessment")
            dims = dims or rubric(form)
            a["dimensiongrades"], a["dimensioncomments"] = current_grades(form)
        if not args.no_files:
            for f in sub.get("attachmentfiles") or []:
                dest = out / "files" / f"{sub['id']}_{f['filename']}"
                m.download(f["fileurl"], dest)
                f["localpath"] = str(dest.relative_to(out))
            # Images pasted into the online text editor are separate files,
            # referenced from the HTML by URL: without them a grader sees
            # a link it cannot open where the student's diagram was.
            for f in sub.get("contentfiles") or []:
                dest = out / "files" / f"{sub['id']}_{CONTENT_PREFIX}{f['filename']}"
                m.download(f["fileurl"], dest)
                f["localpath"] = str(dest.relative_to(out))

    if people:
        users = {u["id"]: u for u in m.ws("core_user_get_users_by_field",
                                          field="id", values=sorted(people))}
        for sub in submissions:
            sub["author"] = users.get(sub["authorid"])
            for a in sub["assessments"]:
                a["reviewer"] = users.get(a["reviewerid"])

    if dims is None:
        raise MoodleError("no assessment exists in this workshop, so there is "
                          "no rubric to read and nothing to check")
    report = m.ws("mod_workshop_get_grades_report",
                  workshopid=args.workshopid, perpage=1000)["report"]
    payload = {"workshopid": args.workshopid, "cmid": workshop["coursemodule"],
               "name": workshop["name"], "course": course,
               "phase": workshop["phase"], "me": m.userid,
               "settings": {
                   "grade": workshop["grade"],
                   "gradinggrade": workshop["gradinggrade"],
                   "strategy": workshop["strategy"],
                   "instructauthors": strip_html(workshop["instructauthors"]),
                   "instructreviewers": strip_html(workshop["instructreviewers"]),
               },
               "dimensions": dims,
               "submissions": submissions,
               "report": report}
    (out / "workshop.json").write_text(
        json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(submissions)} submissions, "
          f"{sum(len(s['assessments']) for s in submissions)} peer assessments "
          f"-> {out}/workshop.json")
    _readiness(payload)


def _readiness(payload):
    """Warns when the peer assessments or Moodle's grades are not final yet."""
    phase = payload["phase"]
    print(f"phase: {PHASES.get(phase, phase)}")
    if phase < PHASE_EVALUATION:
        print("warning: the assessment phase is still open, so peer "
              "assessments may be missing or change", file=sys.stderr)
    done = [a for s in payload["submissions"] for a in s["assessments"]
            if a["grade"] is not None]
    # Moodle leaves the submission grade out entirely until it is calculated.
    ungraded = [s for s in payload["submissions"]
                if s.get("grade") is None and _graded(s)]
    unweighed = [a for a in done if a["gradinggrade"] is None]
    if ungraded or unweighed:
        print(f"warning: Moodle has not calculated the grades yet "
              f"({len(ungraded)} submission grade(s) and {len(unweighed)} "
              f"assessment grade(s) missing). Run 'Calculate submission "
              f"grades' and 'Calculate assessment grades' in the workshop, "
              f"then export again", file=sys.stderr)


def _graded(sub):
    return [a for a in sub["assessments"] if a["grade"] is not None
            and None not in (a.get("dimensiongrades") or [None])]


# ------------------------------------------------------------------- prepare

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif",
                  ".tif", ".tiff", ".bmp"}
# Image formats an agent's file reader generally opens as they are. Anything
# else in IMAGE_SUFFIXES has to be converted first.
READABLE_IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
# Limits on what a submitted zip may expand to, against zip bombs.
ZIP_MAX_BYTES = 200 * 1024 * 1024
ZIP_MAX_FILES = 5000
# Prefix of the images pasted into a submission's online text, in files/ and
# under review/files/<id>/, next to texto-online.html.
CONTENT_PREFIX = "texto-online-"
ONLINE_TEXT = "texto-online.html"
REVIEWS = results.REVIEWS


# An unconverted image this big may be refused by the agent: some cap an
# image at about 5 MB once base64-encoded, which is 4/3 of the file size.
LARGE_IMAGE_BYTES = 3_500_000


def _imagemagick():
    """The ImageMagick command, if installed: `magick` (version 7), or
    `convert` (version 6) except on Windows, where `convert` is a system
    tool that converts disks, not images."""
    if shutil.which("magick"):
        return ["magick"]
    if os.name != "nt" and shutil.which("convert"):
        return ["convert"]
    return None


def _converters():
    """The image converters available here, in the order they are tried."""
    found = []
    if shutil.which("sips"):
        found.append("sips")
    if importlib.util.find_spec("PIL") is not None:
        found.append("Pillow")
    if _imagemagick():
        found.append("ImageMagick")
    return found


def _install_hint():
    """The exact command that installs a converter for the Python running
    this script, so the teacher can copy it as it is."""
    python = "py" if os.name == "nt" else f'"{sys.executable}"'
    return (f"{python} -m pip install pillow pillow-heif   "
            f"(or install ImageMagick), then run prepare again")


def _jpeg_segments(data):
    """(marker, start, end) of each header segment of a JPEG, up to the start
    of scan, or None when the data is not a well-formed JPEG header."""
    if data[:2] != b"\xff\xd8":
        return None
    segments, i = [], 2
    while True:
        if i + 4 > len(data) or data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0xDA:
            segments.append((marker, i, len(data)))
            return segments
        end = i + 2 + int.from_bytes(data[i + 2:i + 4], "big")
        if end > len(data):
            return None
        segments.append((marker, i, end))
        i = end


def _jpeg_orientation(path):
    """The EXIF orientation of a JPEG (1 to 8), 1 when it has none."""
    data = path.read_bytes()
    for marker, start, end in _jpeg_segments(data) or []:
        payload = data[start + 4:end]
        if marker != 0xE1 or not payload.startswith(b"Exif\0\0"):
            continue
        tiff = payload[6:]
        order = {b"II": "little", b"MM": "big"}.get(tiff[:2])
        if not order or len(tiff) < 8:
            return 1
        ifd = int.from_bytes(tiff[4:8], order)
        count = int.from_bytes(tiff[ifd:ifd + 2], order)
        for k in range(count):
            entry = tiff[ifd + 2 + 12 * k:ifd + 14 + 12 * k]
            if len(entry) == 12 and int.from_bytes(entry[:2], order) == 0x0112:
                value = int.from_bytes(entry[8:10], order)
                return value if 1 <= value <= 8 else 1
        return 1
    return 1


def _strip_jpeg_metadata(path):
    """Remove from a staged JPEG everything but the image: EXIF (GPS position,
    phone, date), XMP, ICC and Photoshop blocks and comments (APP1 to APP15,
    COM). Graders need none of it, and a photo's GPS position can say where
    a student lives. Rotate the pixels first: the EXIF orientation goes too.
    A file that is not a well-formed JPEG is left as it is."""
    data = path.read_bytes()
    segments = _jpeg_segments(data)
    if segments is None:
        return
    kept = b"".join(data[start:end] for marker, start, end in segments
                    if not (0xE1 <= marker <= 0xEF or marker == 0xFE))
    if len(kept) + 2 < len(data):
        path.write_bytes(b"\xff\xd8" + kept)


# The sips operations that turn a photo the way its EXIF orientation says,
# as Pillow's ImageOps.exif_transpose does (checked against it).
SIPS_ORIENTATION = {2: ["-f", "horizontal"], 3: ["-r", "180"], 4: ["-f", "vertical"],
                    5: ["-r", "270", "-f", "horizontal"], 6: ["-r", "90"],
                    7: ["-r", "90", "-f", "horizontal"], 8: ["-r", "270"]}


def _sips_to_jpeg(src, dest):
    """Convert with macOS sips. sips keeps the EXIF orientation instead of
    turning the pixels, so turn them here, and only shrink: `-Z` alone also
    enlarges small images."""
    sizes = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(src)],
                           capture_output=True, encoding="utf-8").stdout
    side = max([int(n) for n in re.findall(r"pixel(?:Width|Height): (\d+)", sizes)] or [0])
    resize = ["-Z", "2000"] if side == 0 or side > 2000 else []
    done = subprocess.run(["sips", "-s", "format", "jpeg", *resize, str(src),
                           "--out", str(dest)], capture_output=True)
    if done.returncode != 0 or not dest.exists():
        return False
    turn = SIPS_ORIENTATION.get(_jpeg_orientation(dest))
    if turn:
        done = subprocess.run(["sips", *turn, str(dest), "--out", str(dest)],
                              capture_output=True)
        if done.returncode != 0:
            dest.unlink()
            return False
    return True


def _to_jpeg(src, dest):
    """Convert an image to a JPEG of at most 2000 px, upright and without
    metadata. Phone photos are often 4000 px, HEIC, sideways with an EXIF
    orientation, or saved without an extension. Tries macOS `sips`, then
    Pillow (with pillow-heif for HEIC), then ImageMagick; none is required.
    Returns whether dest was written."""
    if _convert_to_jpeg(src, dest):
        _strip_jpeg_metadata(dest)
        return True
    return False


def _convert_to_jpeg(src, dest):
    if shutil.which("sips") and _sips_to_jpeg(src, dest):
        return True
    if importlib.util.find_spec("PIL") is not None:
        try:
            from PIL import Image, ImageOps
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError:
                pass
            with Image.open(src) as img:
                img = ImageOps.exif_transpose(img)
                img.thumbnail((2000, 2000))
                img.convert("RGB").save(dest, "JPEG", quality=90)
            return True
        except Exception:  # any decoder failure: try the next converter
            if dest.exists():
                dest.unlink()
    command = _imagemagick()
    if command:
        done = subprocess.run(command + [str(src), "-auto-orient", "-strip", "-resize",
                                         "2000x2000>", "-quality", "90",
                                         f"jpeg:{dest}"], capture_output=True)
        if done.returncode == 0 and dest.exists():
            return True
        if dest.exists():
            dest.unlink()
    return False


def _stage(src, dest_dir, mimetype):
    """Put one submitted file under dest_dir in a form an agent can read, and
    return the path to give the grader.

    - Images become a JPEG of at most 2000 px when a converter is available
      (see _to_jpeg); otherwise they are copied, with an extension guessed
      from the mimetype if they have none. SVG is text and stays as it is.
    - Zip files are extracted into a folder of their own name.
    - Anything else (code, PDF, text) is copied unchanged.
    """
    name = src.name.split("_", 1)[1] if "_" in src.name else src.name
    suffix = Path(name).suffix.lower()
    svg = suffix == ".svg" or mimetype == "image/svg+xml"
    if not svg and (mimetype.startswith("image/") or suffix in IMAGE_SUFFIXES):
        dest = dest_dir / (Path(name).stem + ".jpg")
        if _to_jpeg(src, dest):
            return dest
        if not suffix:
            guessed = mimetypes.guess_extension(mimetype) or ""
            name += {".jpe": ".jpg"}.get(guessed, guessed)
    if suffix == ".zip" or mimetype in ("application/zip", "application/x-zip-compressed"):
        return _unzip(src, dest_dir / Path(name).stem)
    dest = dest_dir / name
    shutil.copyfile(src, dest)
    return dest


def _unzip(src, dest):
    """Extract a submitted zip without letting it write outside dest or
    expand without bound. macOS metadata folders are skipped."""
    with zipfile.ZipFile(src) as z:
        members = [i for i in z.infolist() if not i.is_dir()
                   and not i.filename.startswith("__MACOSX/")
                   and PurePosixPath(i.filename).name != ".DS_Store"]
        if len(members) > ZIP_MAX_FILES or sum(i.file_size for i in members) > ZIP_MAX_BYTES:
            raise MoodleError(f"{src.name} expands beyond the limits "
                              f"({ZIP_MAX_FILES} files, {ZIP_MAX_BYTES >> 20} MB)")
        for info in members:
            parts = PurePosixPath(info.filename).parts
            if info.filename.startswith("/") or ".." in parts:
                raise MoodleError(f"{src.name}: unsafe path {info.filename!r}")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as fin, open(target, "wb") as fout:
                shutil.copyfileobj(fin, fout)
    return dest


def _image_name(url):
    """The file name an <img src> points at, whether a full pluginfile URL
    or Moodle's @@PLUGINFILE@@/name placeholder."""
    return urllib.parse.unquote(PurePosixPath(urllib.parse.urlsplit(url).path).name)


def _localise_images(text, local):
    """Point every <img> of the online text whose file was downloaded at
    the staged copy next to texto-online.html, so a grader can open it."""
    def swap(match):
        name = _image_name(match.group(2))
        if name not in local:
            return match.group(0)
        return match.group(1) + local[name] + match.group(3)
    return IMG_SRC.sub(swap, text)


def _submission_files(sub, base, review, new_converter=False):
    """The files of one submission, staged under review/files/<id>/, plus
    its online text if any, with the images pasted into it next to it.
    Idempotent: an existing folder is reused, unless new_converter says a
    converter was installed since the last run and the folder holds images
    it may now convert. Only then is it staged again: a grader may be
    reading it, so it is never deleted for nothing."""
    dest_dir = review / "files" / str(sub["id"])
    if dest_dir.exists() and any(dest_dir.iterdir()):
        if not (new_converter and (_unconverted(dest_dir) or _large(dest_dir))):
            return sorted(str(p) for p in dest_dir.iterdir())
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    staged = []
    for f in sub.get("attachmentfiles") or []:
        src = base / f.get("localpath", "")
        if not f.get("localpath") or not src.exists():
            raise MoodleError(f"submission {sub['id']}: {f['filename']} was not "
                              f"downloaded; re-run `export` without --no-files")
        staged.append(str(_stage(src, dest_dir, f.get("mimetype", ""))))
    if has_online_text(sub):
        local = {}
        for f in sub.get("contentfiles") or []:
            src = base / f.get("localpath", "")
            if not f.get("localpath") or not src.exists():
                raise MoodleError(
                    f"submission {sub['id']}: the image {f['filename']} of the "
                    f"online text was not downloaded; re-run `export` without "
                    f"--no-files (exports made before this version did not "
                    f"download them)")
            path = _stage(src, dest_dir, f.get("mimetype", ""))
            local[f["filename"]] = path.name
            staged.append(str(path))
        text = dest_dir / ONLINE_TEXT
        text.write_text(_localise_images(sub["content"], local), encoding="utf-8")
        staged.append(str(text))
    return sorted(staged)


def _unconverted(dest_dir):
    """Images staged as they came, in a format agents do not open."""
    return [p for p in sorted(dest_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES - READABLE_IMAGES]


def _large(dest_dir):
    """Images staged as they came, in a readable format but big enough that
    an agent may refuse them."""
    return [p for p in sorted(dest_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in READABLE_IMAGES
            and p.stat().st_size > LARGE_IMAGE_BYTES]


def _converter_would_help(folders):
    """Whether installing Pillow and pillow-heif would let prepare convert
    something it could not: there is no converter at all, or there are HEIC
    photos and nothing here reads HEIC (sips does, Pillow only with
    pillow-heif)."""
    stuck = [p for d in folders for p in _unconverted(d) + _large(d)]
    if not stuck:
        return False
    converters = _converters()
    if not converters:
        return True
    heic = any(p.suffix.lower() in (".heic", ".heif") for p in stuck)
    return (heic and "sips" not in converters
            and importlib.util.find_spec("pillow_heif") is None)


def _reading_problems(dest_dir):
    """What a grader may be unable to read in a staged submission: images in
    a format agents do not open, images too big to be sure an agent takes
    them, and images of the online text that point at nothing staged.
    Computed from the folder, so it holds on re-runs."""
    problems = []
    converters = _converters()
    reads_heic = ("sips" in converters
                  or importlib.util.find_spec("pillow_heif") is not None)
    for p in _unconverted(dest_dir):
        if not converters:
            why = "no image converter is installed"
        elif p.suffix.lower() in (".heic", ".heif") and not reads_heic:
            why = "nothing installed here reads HEIC"
        else:
            why = "the file may be damaged or not an image"
        problems.append(f"{p.relative_to(dest_dir)}: could not be converted to "
                        f"JPEG ({why})")
    for p in _large(dest_dir):
        problems.append(f"{p.relative_to(dest_dir)}: {p.stat().st_size / 1e6:.1f} MB "
                        f"and not resized; the agent may refuse to open an "
                        f"image this big")
    text = dest_dir / ONLINE_TEXT
    if text.exists():
        for match in IMG_SRC.finditer(text.read_text(encoding="utf-8-sig")):
            src = match.group(2)
            if "/" in src or ":" in src or not (dest_dir / src).exists():
                problems.append(f"{ONLINE_TEXT}: image {_image_name(src)!r} was "
                                f"not downloaded; export again, delete "
                                f"{dest_dir} and re-run prepare")
    return problems


def cmd_prepare(args):
    """Lay out what the grading steps need, under review/ next to the export:
    the rubric as markdown, the submissions in a readable form, the queue of
    submissions without a reference review yet, and the queue of peer
    assessments whose comments have not been judged yet. Reviews and
    judgements already written are checked, and an invalid one goes back in
    its queue. Idempotent: re-run it to see what is still pending.
    """
    path = Path(args.export)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    dims = data["dimensions"]
    base = path.parent
    review = base / "review"
    (review / "files").mkdir(parents=True, exist_ok=True)
    _migrate(base)
    for folder in ("reference", REVIEWS, "bonus"):
        (base / folder).mkdir(exist_ok=True)

    lines = [f"# {data['name']}", "",
             "## Instructions to authors", "",
             data["settings"]["instructauthors"], "",
             "## Instructions to reviewers", "",
             data["settings"]["instructreviewers"], "",
             "## Rubric", "",
             "Accumulative: each criterion is graded from 0 to its maximum. "
             "The final grade normalises every criterion to its maximum, then "
             "takes the weighted mean.", "",
             "A review's `grades` and `comments` list the criteria in this "
             "order: their first element is criterion 1.", ""]
    for d in dims:
        lines += [f"### Criterion {d['idx'] + 1} - max {d['max']:g}, "
                  f"weight {d['weight']:g}", "", d["description"], ""]
    (review / "rubric.md").write_text("\n".join(lines), encoding="utf-8")

    # The converters available at the last run: a new one is a reason to
    # stage again the images that could not be converted then.
    record = review / "converters.json"
    converters = _converters()
    before = set(json.loads(record.read_text(encoding="utf-8-sig"))) if record.exists() else set()
    new_converter = bool(set(converters) - before)

    students = {str(s["id"]): _author(s) for s in data["submissions"]}
    (review / "students.json").write_text(json.dumps(
        students, indent=1, ensure_ascii=False), encoding="utf-8")

    def who(sid):
        return f"{students[str(sid)]['name']} ({students[str(sid)]['number']}, submission {sid})"

    queue, empty, invalid, problems = [], [], {}, {}
    files_of, reviews = {}, {}
    for sub in data["submissions"]:
        files = _submission_files(sub, base, review, new_converter)
        if not files:
            empty.append(sub["id"])
            continue
        files_of[sub["id"]] = files
        found = _reading_problems(review / "files" / str(sub["id"]))
        if found:
            problems[sub["id"]] = found
        out = base / REVIEWS / f"{sub['id']}.json"
        if out.exists():
            try:
                reviews[sub["id"]] = results.read_reference_review(out, dims)
            except MoodleError as error:
                invalid[sub["id"]] = str(error)
        if sub["id"] not in reviews:
            entry = {"submissionid": sub["id"], "files": files, "output": str(out)}
            if sub["id"] in invalid:
                entry["invalid"] = invalid[sub["id"]]
            if found:
                entry["reading_problems"] = found
            queue.append(entry)
    record.write_text(json.dumps(converters), encoding="utf-8")
    known = {str(s["id"]) for s in data["submissions"]}
    strays = sorted(p.name for p in (base / REVIEWS).glob("*.json")
                    if p.stem not in known)

    reference = sorted(str(p) for p in (base / "reference").iterdir()
                       if not p.name.startswith("."))
    notes = base / "notes.md"
    (review / "queue.json").write_text(json.dumps({
        "workshop": data["name"], "rubric": str(review / "rubric.md"),
        "reference": reference,
        "notes": str(notes) if notes.exists() else None,
        "dimensions": len(dims),
        "pending": queue}, indent=1, ensure_ascii=False), encoding="utf-8")
    bonus_max = _bonus_max(base)
    bonus_queue, bonus_invalid = ((_bonus_queue(data, base, files_of, reviews, bonus_max))
                                  if bonus_max else ([], []))
    (review / "bonus-queue.json").write_text(json.dumps({
        "workshop": data["name"], "rubric": str(review / "rubric.md"),
        "notes": str(notes) if notes.exists() else None,
        "max": bonus_max or 0,
        "pending": bonus_queue}, indent=1, ensure_ascii=False), encoding="utf-8")

    total = len(data["submissions"])
    print(f"{total} submissions: {len(reviews)} with a reference review, "
          f"{len(queue)} pending, {len(empty)} absent (nothing submitted)")
    for sid in empty:
        print(f"  absent (no file, no text): {who(sid)}")
    for sid, error in invalid.items():
        print(f"  invalid review of {who(sid)}, back in the queue: {error}")
    for sid, found in problems.items():
        for problem in found:
            print(f"  {who(sid)} may be unreadable: {problem}")
    if _converter_would_help([review / "files" / str(sid) for sid in problems]):
        print(f"  to convert the images above, install a converter: {_install_hint()}")
    if strays:
        print(f"  files in {REVIEWS}/ for no submission of this workshop: {strays}")
    if bonus_max is None:
        print(f"  comment bonus: not chosen yet. Propose it to the teacher, then "
              f"`workshop.py decide {path} --bonus <points>` (0 for none)")
    elif not bonus_max:
        print("  comment bonus: none, as the teacher chose")
    else:
        print(f"  comment bonus: up to {bonus_max}; {len(bonus_queue)} peer "
              f"assessment(s) with comments to judge -> {review / 'bonus-queue.json'}")
    for error in bonus_invalid:
        print(f"  invalid judgement, back in the bonus queue: {error}")
    if reference:
        print(f"  reference material: {len(reference)} file(s) in {base / 'reference'}")
    else:
        print(f"  reference material: none yet. The exercise statement, slides "
              f"(as PDF), a cheat sheet or a model solution put in "
              f"{base / 'reference'} are read by every grader")
    print(f"  interpretation notes: {notes if notes.exists() else 'none (' + str(notes) + ')'}")
    print(f"  authors of the submissions: {review / 'students.json'}")
    print(f"-> {review / 'queue.json'}")


def _author(sub):
    """Name and student number of a submission's author: what the teacher
    knows a submission by. No grades, so the session can read it while the
    grading is still blind."""
    user = sub.get("author") or {}
    return {"name": user.get("fullname") or f"user {sub['authorid']}",
            "number": user.get("idnumber") or ""}


def _bonus_queue(data, base, files_of, reviews, maximum):
    """The peer assessments whose comments are yet to be judged for the
    comment bonus: filled in, with at least one comment, on a submission with
    a valid reference review of enough confidence to check the comments
    against. Assessments without comments get no bonus and are not queued.
    An existing judgement that is invalid is queued again. Returns the queue
    and the errors of the invalid judgements.
    """
    queue, invalid = [], []
    for sub in data["submissions"]:
        ref = reviews.get(sub["id"])
        if sub["id"] not in files_of or ref is None or ref["confidence"] == "low":
            continue
        for a in sub["assessments"]:
            if a["reviewerid"] == data["me"] or not _graded({"assessments": [a]}):
                continue
            comments = [{"criterion": i + 1, "comment": strip_html(c)}
                        for i, c in enumerate(a.get("dimensioncomments") or [])
                        if strip_html(c)]
            overall = strip_html(a.get("feedbackauthor"))
            if not (comments or overall):
                continue
            out = base / "bonus" / f"{a['id']}.json"
            entry = {"assessmentid": a["id"], "submissionid": sub["id"],
                     "files": files_of[sub["id"]],
                     "reference_review": str(base / REVIEWS / f"{sub['id']}.json"),
                     "comments": comments, "overall": overall,
                     "output": str(out)}
            if out.exists():
                try:
                    results.read_bonus(out, maximum)
                    continue
                except MoodleError as error:
                    invalid.append(str(error))
                    entry["invalid"] = str(error)
            queue.append(entry)
    return queue, invalid


def _submission_of(data, who):
    """The submission a teacher means by a student number, part of a name,
    or a submission id. Must match exactly one submission."""
    needle = str(who).strip().casefold()
    found = [s for s in data["submissions"]
             if needle == str(s["id"])
             or needle == _author(s)["number"].casefold()
             or (not needle.isdigit() and needle in _author(s)["name"].casefold())]
    if len(found) != 1:
        names = ", ".join(_author(s)["name"] for s in found) or "nobody"
        raise MoodleError(f"{who!r} must match one submission, matched {names}")
    return found[0]


def cmd_confirm(args):
    """Mark a low-confidence reference review of a submission as checked by the
    teacher, so it counts like any other. The grades are left as they are."""
    data = json.loads(Path(args.export).read_text(encoding="utf-8-sig"))
    sub = _submission_of(data, args.student)
    author = _author(sub)
    path = Path(args.export).parent / REVIEWS / f"{sub['id']}.json"
    if not path.exists():
        raise MoodleError(f"{author['name']} ({author['number']}): {path} does not exist")
    review = json.loads(path.read_text(encoding="utf-8-sig"))
    if review.get("confidence") != "low":
        print(f"{author['name']} ({author['number']}): confidence is already "
              f"{review.get('confidence')!r}")
        return
    review["confidence"] = "medium"
    review["confirmed_by_teacher"] = True
    path.write_text(json.dumps(review, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{author['name']} ({author['number']}): confirmed by the teacher, "
          f"now counts as medium confidence")


# -------------------------------------------------------------------- report

def _decisions(base):
    """The teacher's decisions recorded by `decide`. Exports made before
    version 1.1 always had a bonus of up to 10: if they already hold
    judgements and nothing was decided, that is what they get."""
    path = base / results.DECISIONS_FILE
    decided = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if "bonus" not in decided and any((base / "bonus").glob("*.json")):
        decided["bonus"] = results.DEFAULT_BONUS_MAX
    return decided


def _bonus_max(base):
    """The comment bonus the teacher chose: its maximum, 0 for none, or
    None while undecided."""
    return _decisions(base).get("bonus")


def _missed_rule(base):
    return _decisions(base).get("missed", results.DEFAULT_MISSED)


KNOBS = {"strictness": 2.0, "reference_weight": 4.0}


def _knobs(args, base):
    """strictness and reference_weight: the flag when given (to try a value
    out), else the teacher's recorded decision, else the default."""
    decided = _decisions(base)
    values = []
    for name, default in KNOBS.items():
        flag = getattr(args, name)
        value = decided.get(name, default) if flag is None else flag
        if flag is not None and name in decided and flag != decided[name]:
            print(f"warning: --{name.replace('_', '-')} {flag:g} differs from "
                  f"the {decided[name]:g} the teacher decided", file=sys.stderr)
        values.append(float(value))
    return values


def _bonus(base):
    maximum = _bonus_max(base)
    folder = base / "bonus"
    if not maximum or not folder.exists():
        return {}
    return results.load_bonus(folder, maximum)


def _undecided(base, data):
    """Warn about what the teacher has not confirmed: the formula of the
    final grade for the workshop's current maxima, and the comment bonus."""
    decided = _decisions(base)
    confirmed = decided.get("formula")
    if confirmed != list(results.maxima(data)):
        what = ("not confirmed by the teacher yet" if confirmed is None else
                f"confirmed for maxima {confirmed[0]:g}/{confirmed[1]:g}, but "
                f"the workshop now has {results.maxima(data)[0]:g}/"
                f"{results.maxima(data)[1]:g}")
        print(f"warning: the formula of the final grade is {what} "
              f"(`workshop.py formula`, then `decide --formula-ok`)", file=sys.stderr)
    if decided.get("bonus") is None:
        print("warning: the teacher has not chosen the comment bonus yet, so "
              "none is applied (`workshop.py decide --bonus`)", file=sys.stderr)


def cmd_formula(args):
    """Print how the final grade will be computed, from the workshop's
    settings and the decisions recorded so far, for the teacher to confirm."""
    path = Path(args.export)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    decided = _decisions(path.parent)
    strictness, reference_weight = _knobs(args, path.parent)
    print(results.formula(data, strictness, reference_weight, args.comparison, decided.get("bonus"),
                          decided.get("missed", results.DEFAULT_MISSED)))
    if decided.get("formula") == list(results.maxima(data)):
        print("(confirmed by the teacher)")


def cmd_decide(args):
    """Record the teacher's decisions, all in one file that report, plan
    and prepare read: the formula confirmed for the workshop's current
    maxima, the comment bonus, and what an undone assessment costs."""
    path = Path(args.export)
    base = path.parent
    record = base / results.DECISIONS_FILE
    decided = json.loads(record.read_text(encoding="utf-8-sig")) if record.exists() else {}
    if args.formula_ok:
        decided["formula"] = list(results.maxima(json.loads(path.read_text(encoding="utf-8-sig"))))
        print(f"formula confirmed for maxima {decided['formula'][0]:g}/"
              f"{decided['formula'][1]:g} (exporting again with other maxima "
              f"asks for it again)")
    if args.missed:
        decided["missed"] = args.missed
        print("an undone assessment costs " + (
            "the whole activity (final 0)" if args.missed == "final"
            else "only its own 0 in the review grade"))
    if args.bonus is not None:
        if not 0 <= args.bonus <= 100:
            raise MoodleError("--bonus must be between 0 and 100")
        decided["bonus"] = args.bonus
        if not args.bonus:
            print("comment bonus: none. Existing judgements in bonus/ are ignored.")
        else:
            above = [p.name for p in sorted((base / "bonus").glob("*.json"))
                     if json.loads(p.read_text(encoding="utf-8-sig")).get("bonus", 0) > args.bonus]
            print(f"comment bonus: up to {args.bonus} points per peer assessment.")
            if above:
                print(f"  {len(above)} existing judgement(s) above {args.bonus} go "
                      f"back in the bonus queue at the next prepare: {above}")
    for name in KNOBS:
        value = getattr(args, name)
        if value is not None:
            if value < 0:
                raise MoodleError(f"--{name.replace('_', '-')} cannot be negative")
            decided[name] = value
            print(f"{name.replace('_', ' ')}: {value:g}")
    if not (args.formula_ok or args.missed or args.bonus is not None
            or any(getattr(args, name) is not None for name in KNOBS)):
        raise MoodleError("nothing to record: give --formula-ok, --missed, "
                          "--bonus, --strictness or --reference-weight")
    record.write_text(json.dumps(decided, indent=1), encoding="utf-8")


def _migrate(base):
    """Exports made before version 1.1 kept the reference reviews in
    claude/. Move them to their current folder, once."""
    old, new = base / "claude", base / REVIEWS
    if old.is_dir() and not new.exists():
        old.rename(new)
        print(f"moved {old} to {new}")


def _load(args):
    path = Path(args.export)
    _migrate(path.parent)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    references = results.load_reference_reviews(path.parent / REVIEWS, data["dimensions"])
    return path, data, references


def cmd_report(args):
    path, data, references = _load(args)
    _undecided(path.parent, data)
    strictness, reference_weight = _knobs(args, path.parent)
    text = results.render(data, references, strictness, args.gap,
                          reference_weight, args.comparison,
                          _bonus(path.parent), _bonus_max(path.parent) or 0,
                          _missed_rule(path.parent))
    out = Path(args.out or path.parent / f"results-workshop-{results.slug(data['name'])}.md")
    out.write_text(text, encoding="utf-8")
    pending = len(data["submissions"]) - len(references)
    print(f"{len(references)} reference reviews, {pending} submissions without one -> {out}")


def cmd_plan(args):
    path, data, references = _load(args)
    _readiness(data)
    _undecided(path.parent, data)
    strictness, reference_weight = _knobs(args, path.parent)
    plan = results.publish_plan(data, references, strictness,
                                reference_weight, args.comparison,
                                _bonus(path.parent), _missed_rule(path.parent))
    out = Path(args.out or path.parent / "publish.json")
    out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(plan['submissions'])} submission and "
          f"{len(plan['assessments'])} assessment overrides, "
          f"{len(plan['skipped'])} submissions skipped, "
          f"{len(plan['absent'])} students absent -> {out}")
    for s in plan["skipped"]:
        print(f"  skipped {s['author']} (submission {s['submissionid']}): {s['reason']}")
    for s in plan["absent"]:
        print(f"  absent, no override: {s['author']} ({s['number']})")


# ------------------------------------------------------------------- publish

def cmd_publish(m, args):
    """Write the overrides and feedback of a publish.json to Moodle.

    Everything is checked against the live workshop first, and any mismatch
    stops the run before a single write: the plan was computed from an
    export, and an export that no longer matches Moodle means stale grades.
    """
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    if args.only:
        plan = _only(plan, args.only)
    workshopid = plan["workshopid"]
    workshop, _ = _find(m, workshopid)

    problems = []
    if workshop["phase"] != PHASE_EVALUATION:
        problems.append(f"the workshop is in the {PHASES.get(workshop['phase'])} "
                        f"phase; overriding grades needs the evaluation phase")
    maxima = plan["maxima"]
    if (workshop["grade"], workshop["gradinggrade"]) != (maxima["submission"],
                                                         maxima["assessment"]):
        problems.append(
            f"the workshop's maxima are {workshop['grade']:g}/"
            f"{workshop['gradinggrade']:g}, the plan needs "
            f"{maxima['submission']:g}/{maxima['assessment']:g}: the settings "
            f"changed since the export; export again, confirm the formula "
            f"with the teacher, and redo the report and plan")

    live_subs = {s["id"]: s for s in m.ws("mod_workshop_get_submissions",
                                          workshopid=workshopid,
                                          perpage=1000)["submissions"]}
    live = _live_assessments(m, plan)
    for s in plan["submissions"]:
        if s["submissionid"] not in live_subs:
            problems.append(f"submission {s['submissionid']} no longer exists")
    for a in plan["assessments"]:
        now = live.get(a["assessmentid"])
        if now is None:
            problems.append(f"assessment {a['assessmentid']} no longer exists")
        elif now["grade"] != a["grade"] or int(now["weight"]) != a["weight"]:
            problems.append(f"assessment {a['assessmentid']} ({a['reviewer']}) "
                            f"changed since the export: export again")

    if problems:
        for p in problems:
            print(f"{'warning' if args.dry_run else 'error'}: {p}", file=sys.stderr)
        if not args.dry_run:
            raise MoodleError(f"{len(problems)} problem(s), nothing was written")

    for s in plan["submissions"]:
        print(f"  submission {s['submissionid']:>6} {s['author']:<30} "
              f"gradeover {s['gradeover']:>3}/{maxima['submission']:g}")
    for a in plan["assessments"]:
        print(f"  assessment {a['assessmentid']:>6} {a['reviewer']:<30} "
              f"gradinggradeover {a['gradinggradeover']:>3}/{maxima['assessment']:g}")
    if args.dry_run:
        print("dry run: nothing was written")
        return

    failed = 0
    for s in plan["submissions"]:
        result = m.ws("mod_workshop_evaluate_submission",
                      submissionid=s["submissionid"], feedbacktext=s["feedback"],
                      feedbackformat=1,
                      published=int(bool(live_subs[s["submissionid"]].get("published"))),
                      gradeover=str(s["gradeover"]))
        failed += _report_write(f"submission {s['submissionid']}", result)
    for a in plan["assessments"]:
        # weight is always written, so the current one is passed back.
        result = m.ws("mod_workshop_evaluate_assessment",
                      assessmentid=a["assessmentid"], feedbacktext=a["feedback"],
                      feedbackformat=1, weight=a["weight"],
                      gradinggradeover=str(a["gradinggradeover"]))
        failed += _report_write(f"assessment {a['assessmentid']}", result)
    print(f"{len(plan['submissions']) + len(plan['assessments']) - failed} written, "
          f"{failed} failed. Check them with `verify`, then run 'Calculate "
          f"submission grades' and 'Calculate assessment grades' in the "
          f"workshop: Moodle only aggregates the overrides then.")


def _live_assessments(m, plan):
    live = {}
    for sid in {a["submissionid"] for a in plan["assessments"]}:
        for a in m.ws("mod_workshop_get_submission_assessments",
                      submissionid=sid)["assessments"]:
            live[a["id"]] = a
    return live


def _only(plan, who):
    """The part of a plan that sets one student's grade: their submission and
    the assessments they made. who is a student number or part of a name,
    and must match exactly one student."""
    people = {}
    for s in plan["submissions"]:
        people[s["authorid"]] = (s["author"], s["number"])
    for a in plan["assessments"]:
        people[a["reviewerid"]] = (a["reviewer"], a["number"])
    needle = who.casefold()
    found = [uid for uid, (name, number) in people.items()
             if needle == (number or "").casefold() or needle in name.casefold()]
    if len(found) != 1:
        names = ", ".join(people[u][0] for u in found) or "nobody"
        raise MoodleError(f"--only {who!r} must match one student, matched {names}")
    uid = found[0]
    print(f"only {people[uid][0]} ({people[uid][1]})")
    return {**plan,
            "submissions": [s for s in plan["submissions"] if s["authorid"] == uid],
            "assessments": [a for a in plan["assessments"] if a["reviewerid"] == uid]}


def _report_write(what, result):
    if result.get("status"):
        return 0
    print(f"error: {what}: {result.get('warnings')}", file=sys.stderr)
    return 1


def cmd_verify(m, args):
    """Read every override of a publish.json back from Moodle and compare it
    with the plan. Moodle stores overrides as percentages of the maxima."""
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    if args.only:
        plan = _only(plan, args.only)
    maxsub, maxrev = plan["maxima"]["submission"], plan["maxima"]["assessment"]
    wrong = []
    for s in plan["submissions"]:
        got = m.ws("mod_workshop_get_submission",
                   submissionid=s["submissionid"])["submission"]
        over = got.get("gradeover")
        if (over is None or abs(over - 100 * s["gradeover"] / maxsub) > 0.01
                or not got.get("feedbackauthor")):
            wrong.append(f"submission {s['submissionid']} ({s['author']}): "
                         f"expected {s['gradeover']}/{maxsub:g}, Moodle has "
                         f"{over if over is None else f'{over * maxsub / 100:g}'}")
    live = _live_assessments(m, plan)
    for a in plan["assessments"]:
        now = live.get(a["assessmentid"], {})
        over = now.get("gradinggradeover")
        if (over is None or abs(over - 100 * a["gradinggradeover"] / maxrev) > 0.01
                or not now.get("feedbackreviewer")):
            wrong.append(f"assessment {a['assessmentid']} ({a['reviewer']}): "
                         f"expected {a['gradinggradeover']}/{maxrev:g}, Moodle has "
                         f"{over if over is None else f'{over * maxrev / 100:g}'}")
    for w in wrong:
        print(f"mismatch: {w}", file=sys.stderr)
    print(f"{len(plan['submissions'])} submissions and {len(plan['assessments'])} "
          f"assessments checked, {len(wrong)} mismatch(es)")
    if wrong:
        raise MoodleError("Moodle does not match the plan")


# What the submission CSV says for a student who submitted nothing.
ABSENT = "absent"
# The final-grades CSV is for the teacher, in Portuguese.
ABSENT_PT = "ausente"
FINAL_CSV = "notas-finais.csv"
FINAL_HEADER = ["número", "nome", "nota submissão", "nota avaliação", "nota final"]


def _final_rows(plan, scale):
    """One row per student, from exactly what the plan publishes, on a
    0..scale scale: number, name, submission grade, assessment grade (the
    mean of the student's assessment grades, as Moodle aggregates them) and
    final grade (both together over the two maxima, as Moodle's gradebook
    adds them). An absent student has no submission or final grade; a
    student whose submission was skipped has none either, since nothing
    about it is published; a student with no assessment to do has a blank
    assessment grade, counted as 0 in the final."""
    maxsub, maxrev = plan["maxima"]["submission"], plan["maxima"]["assessment"]
    people = {}
    for s in plan["submissions"] + plan["skipped"] + plan.get("absent", []):
        people[s["number"]] = s["author"]
    reviews = {}
    for a in plan["assessments"]:
        people.setdefault(a["number"], a["reviewer"])
        reviews.setdefault(a["number"], []).append(a["gradinggradeover"])
    submitted = {s["number"]: s["gradeover"] for s in plan["submissions"]}
    absent = {s["number"] for s in plan.get("absent", [])}
    skipped = {s["number"] for s in plan["skipped"]}

    def fmt(points, maximum):
        return f"{scale * points / maximum:.2f}" if maximum else ""

    rows = []
    for number, name in sorted(people.items(), key=lambda p: p[1]):
        mine = reviews.get(number)
        review_pts = sum(mine) / len(mine) if mine else None
        review = "" if review_pts is None else fmt(review_pts, maxrev)
        if number in absent:
            sub = final = ABSENT_PT
        elif number in skipped or number not in submitted:
            sub = final = ""
        else:
            sub = fmt(submitted[number], maxsub)
            final = fmt(submitted[number] + (review_pts or 0), maxsub + maxrev)
        rows.append([number, name, sub, review, final])
    return rows


def cmd_csv(args):
    """CSVs next to the plan, on a 0..scale scale, from exactly what it
    publishes: notas-finais.csv for the teacher (number, name, submission,
    assessment and final grade), and submission-grades.csv and
    review-grades.csv (studentId and one grade) for importing elsewhere. A
    student who submitted nothing is absent, not 0."""
    path = Path(args.plan)
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    maxsub, maxrev = plan["maxima"]["submission"], plan["maxima"]["assessment"]
    reviews = {}
    for a in plan["assessments"]:
        reviews.setdefault(a["number"], []).append(a["gradinggradeover"])
    submitted = {s["number"]: args.scale * s["gradeover"] / maxsub
                 for s in plan["submissions"]}
    submitted.update({s["number"]: ABSENT for s in plan.get("absent", [])})
    tables = {
        "submission-grades.csv": ("submissionGrade", submitted),
        "review-grades.csv": ("reviewGrade", {
            n: args.scale * sum(g) / len(g) / maxrev for n, g in reviews.items()}),
    }
    # With a byte order mark, so that Excel reads the accents as UTF-8.
    final = path.parent / FINAL_CSV
    rows = _final_rows(plan, args.scale)
    with open(final, "w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(FINAL_HEADER)
        out.writerows(rows)
    print(f"{len(rows)} students -> {final}")
    for name, (column, grades) in tables.items():
        with open(path.parent / name, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["studentId", column])
            for number in sorted(grades):
                grade = grades[number]
                out.writerow([number, grade if grade == ABSENT else f"{grade:.2f}"])
        print(f"{len(grades)} students -> {path.parent / name}")
    if plan["skipped"]:
        print(f"warning: {len(plan['skipped'])} skipped submission(s) have no "
              f"submission or final grade in the CSVs: "
              f"{', '.join(s['author'] for s in plan['skipped'])}", file=sys.stderr)


# ---------------------------------------------------------------------- main

def _knob_args(p, default_text):
    p.add_argument("--strictness", type=float,
                   help="review grade = 100 - strictness x weighted mean "
                        f"per-criterion error, floored at 0 ({default_text}2)")
    p.add_argument("--reference-weight", type=float,
                   help="weight of the reference review in the submission grade, "
                        f"a student's being 1 ({default_text}4)")


def _grading_args(p):
    p.add_argument("export", help="path to a workshop.json written by export")
    _knob_args(p, "to try a value; default: the teacher's decision, else ")
    p.add_argument("--comparison", type=float, choices=results.COMPARISON_LEVELS,
                   help="Moodle's comparison of assessments level, 1 (very "
                        "strict) to 9 (very lax) (default: inferred from the "
                        "grading grades Moodle stored)")


def main():
    # Names and comments go to the agent through stdout. On Windows a pipe
    # defaults to the ANSI code page, which fails on any character outside
    # it: always UTF-8, as everywhere else.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login", help="get a Moodle token and save it, signing "
                                     "in from a page in your browser")
    p.add_argument("--url", help=f"Moodle address (default: {DEFAULT_URL})")
    p.add_argument("--no-browser", action="store_true",
                   help="print the sign-in page's address instead of opening it")
    p.add_argument("--terminal", action="store_true",
                   help="ask for username and password in this terminal "
                        "instead (run it in your own terminal)")
    p.add_argument("--token", action="store_true",
                   help="paste an existing token in this terminal instead of "
                        "signing in")

    sub.add_parser("list", help="show every workshop in your courses")

    p = sub.add_parser("export", help="download submissions, peer assessments and files")
    p.add_argument("workshopid", type=int, help="the wid column of `list`")
    p.add_argument("--out")
    p.add_argument("--no-files", action="store_true")

    p = sub.add_parser("prepare", help="lay out rubric, files and queues for "
                                       "the grading agents (offline)")
    p.add_argument("export", help="path to a workshop.json written by export")

    p = sub.add_parser("confirm", help="count a low-confidence reference review the "
                                       "teacher has checked (offline)")
    p.add_argument("export", help="path to a workshop.json written by export")
    p.add_argument("student", help="the author's student number, part of their "
                                   "name, or the submission id")

    formula = sub.add_parser("formula", help="explain how the final grade will "
                                             "be computed, for the teacher to "
                                             "confirm (offline)")
    _grading_args(formula)

    p = sub.add_parser("decide", help="record the teacher's decisions (offline)")
    p.add_argument("export", help="path to a workshop.json written by export")
    p.add_argument("--formula-ok", action="store_true",
                   help="the teacher agrees with the formula `formula` printed, "
                        "for the workshop's current maxima")
    p.add_argument("--missed", choices=results.MISSED_RULES,
                   help="what an allocated assessment left undone costs: "
                        "'final', the whole activity (final 0), or 'review', "
                        "only its own 0 in the review grade (default: final)")
    p.add_argument("--bonus", type=int, metavar="POINTS",
                   help="most points a peer assessment's review score can gain "
                        "for its comments; 0 for no bonus")
    _knob_args(p, "default: ")

    report = sub.add_parser("report", help="write results-workshop-<name>.md "
                                           "(offline)")
    plan = sub.add_parser("plan", help="write publish.json, the overrides and "
                                       "feedback to send to Moodle (offline)")
    for p in (report, plan):
        _grading_args(p)
    report.add_argument("--gap", type=float, default=15,
                        help="highlight peer grades this many points or more "
                             "away from the reference review's (default: 15)")
    report.add_argument("--out", help="default: next to the export")
    plan.add_argument("--out", help="default: publish.json next to the export")

    for name, text in (("publish", "write a publish.json's overrides and "
                                   "feedback to Moodle"),
                       ("verify", "check that Moodle holds what a publish.json "
                                  "planned")):
        p = sub.add_parser(name, help=text)
        p.add_argument("plan", help="path to a publish.json written by plan")
        p.add_argument("--only", metavar="STUDENT",
                       help="only what sets this student's grade (a student "
                            "number or part of a name)")
        if name == "publish":
            p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("csv", help="write submission and review grades as CSV "
                                   "(offline)")
    p.add_argument("plan", help="path to a publish.json written by plan")
    p.add_argument("--scale", type=float, default=20,
                   help="grade scale of the CSVs (default: 20)")

    args = parser.parse_args()
    try:
        standalone = {"login": cmd_login, "prepare": cmd_prepare,
                   "confirm": cmd_confirm, "formula": cmd_formula,
                   "decide": cmd_decide, "report": cmd_report,
                   "plan": cmd_plan, "csv": cmd_csv}
        if args.cmd in standalone:
            standalone[args.cmd](args)
            return 0
        m = Moodle()
        {"list": cmd_list, "export": cmd_export, "publish": cmd_publish,
         "verify": cmd_verify}[args.cmd](m, args)
    except MoodleError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
