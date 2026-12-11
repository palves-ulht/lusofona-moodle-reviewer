#!/usr/bin/env python3
"""Rever um workshop do Moodle com avaliação por pares, com um agente de IA, na linha de comandos.

    workshop.py login                  uma vez: entrar numa página no browser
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

Só o `publish` sem --dry-run escreve no Moodle. Todos os outros comandos leem
do Moodle ou trabalham offline sobre os ficheiros em exports/.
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
import time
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
            token = getpass.getpass("Token do Moodle (escondido): ").strip()
        else:
            username = input("Utilizador (o que usa para entrar no Moodle): ").strip()
            password = getpass.getpass("Palavra-passe (escondida, não fica guardada): ")
        info = _connect(base, username, password, token)
    else:
        info = browser_login(
            base, lambda username, password:
            _connect(base, username, password, ""),
            open_browser=not args.no_browser)
    print(f"Entrou como {info['fullname']} em {info['sitename']}. "
          f"Token guardado em {CONFIG}, legível só por si. O agente não vê "
          "o token: só os scripts o leem desse ficheiro.")
    print(f"Para o revogar mais tarde: {base}/user/managetoken.php")


def school_year(course):
    """The school year a course belongs to, as the year it starts in (2026
    for 2026/27), or None. The Lusófona Moodle starts every course's
    idnumber with it, as in "26_260_7337". The course dates cannot tell:
    next year's courses open in July, before this year is over."""
    match = re.match(r"(\d{2})_", course.get("idnumber") or "")
    return 2000 + int(match.group(1)) if match else None


def current_year(courses, now):
    """The latest school year of the courses that have started by `now`, or
    None when no course says which year it is."""
    started = [school_year(c) for c in courses if c.get("startdate", 0) <= now]
    return max((y for y in started if y), default=None)


def _workshops(m, this_year_only=False):
    """Every workshop in every course the token's user is enrolled in, or
    with this_year_only, in the courses of the current school year (and in
    any course whose year is unknown). Also returns the course names and
    the current year."""
    courses = m.ws("core_enrol_get_users_courses", userid=m.userid)
    year = current_year(courses, time.time())
    if this_year_only and year:
        courses = [c for c in courses if school_year(c) in (year, None)]
    names = {c["id"]: c["shortname"] for c in courses}
    found = m.ws("mod_workshop_get_workshops_by_courses",
                 courseids=[c["id"] for c in courses])["workshops"]
    return found, names, year


def _find(m, workshopid):
    found, names, _ = _workshops(m)
    for w in found:
        if w["id"] == workshopid:
            return w, names.get(w["course"], str(w["course"]))
    raise MoodleError(f"o workshop {workshopid} não existe nas suas unidades curriculares")


def cmd_list(m, args):
    found, names, year = _workshops(m, this_year_only=not args.all)
    if year and not args.all:
        print(f"Workshops do ano letivo {year}/{(year + 1) % 100:02d} "
              f"(os dos anos anteriores: list --all)")
    print(f"{'wid':>5} {'cmid':>7} {'fase':<15} {'subm.':>5}  nome")
    for w in sorted(found, key=lambda x: x["id"]):
        count = m.ws("mod_workshop_get_submissions",
                     workshopid=w["id"], perpage=1)["totalcount"]
        print(f"{w['id']:>5} {w['coursemodule']:>7} "
              f"{PHASES.get(w['phase'], w['phase']):<15} {count:>5}  "
              f"{w['name'][:44]}")
        print(f"{'':>35}{names.get(w['course'], '')[:70]}")


def cmd_export(m, args):
    workshop, course = _find(m, args.workshopid)
    if workshop["strategy"] != "accumulative":
        raise MoodleError(f"a estratégia de avaliação é {workshop['strategy']!r}; só "
                          f"a 'accumulative' (avaliação acumulativa) é suportada")
    out = Path(args.out or f"exports/ws{args.workshopid}")
    (out / "files").mkdir(parents=True, exist_ok=True)

    access = m.ws("mod_workshop_get_workshop_access_information",
                  workshopid=args.workshopid)
    if not access.get("canviewallsubmissions"):
        print("aviso: a sua conta não consegue ver todas as submissões deste workshop",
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
        raise MoodleError("este workshop não tem nenhuma avaliação, por isso não "
                          "há rubrica para ler nem nada para verificar")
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
    print(f"{len(submissions)} submissões, "
          f"{sum(len(s['assessments']) for s in submissions)} avaliações dos colegas "
          f"-> {out}/workshop.json")
    _readiness(payload)


def _readiness(payload):
    """Warns when the peer assessments or Moodle's grades are not final yet."""
    phase = payload["phase"]
    print(f"fase: {PHASES.get(phase, phase)}")
    if phase < PHASE_EVALUATION:
        print("aviso: a fase de avaliação ainda está aberta, por isso podem "
              "faltar avaliações dos colegas ou estas podem mudar", file=sys.stderr)
    done = [a for s in payload["submissions"] for a in s["assessments"]
            if a["grade"] is not None]
    # Moodle leaves the submission grade out entirely until it is calculated.
    ungraded = [s for s in payload["submissions"]
                if s.get("grade") is None and _graded(s)]
    unweighed = [a for a in done if a["gradinggrade"] is None]
    if ungraded or unweighed:
        print(f"aviso: o Moodle ainda não calculou as notas (faltam "
              f"{len(ungraded)} nota(s) de submissão e {len(unweighed)} "
              f"nota(s) de avaliação). Calcule no workshop as notas das "
              f"submissões e as notas das avaliações e exporte de novo",
              file=sys.stderr)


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
            f"(ou instale o ImageMagick), e depois corra o prepare de novo")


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
            raise MoodleError(f"{src.name} descomprimido excede os limites "
                              f"({ZIP_MAX_FILES} ficheiros, {ZIP_MAX_BYTES >> 20} MB)")
        for info in members:
            parts = PurePosixPath(info.filename).parts
            if info.filename.startswith("/") or ".." in parts:
                raise MoodleError(f"{src.name}: caminho inseguro {info.filename!r}")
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
            raise MoodleError(f"submissão {sub['id']}: {f['filename']} não foi "
                              f"transferido; corra de novo o `export` sem --no-files")
        staged.append(str(_stage(src, dest_dir, f.get("mimetype", ""))))
    if has_online_text(sub):
        local = {}
        for f in sub.get("contentfiles") or []:
            src = base / f.get("localpath", "")
            if not f.get("localpath") or not src.exists():
                raise MoodleError(
                    f"submissão {sub['id']}: a imagem {f['filename']} do texto "
                    f"online não foi transferida; corra de novo o `export` sem "
                    f"--no-files (as exportações feitas antes desta versão não "
                    f"as transferiam)")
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
            why = "não há nenhum conversor de imagens instalado"
        elif p.suffix.lower() in (".heic", ".heif") and not reads_heic:
            why = "nada do que está instalado lê HEIC"
        else:
            why = "o ficheiro pode estar danificado ou não ser uma imagem"
        problems.append(f"{p.relative_to(dest_dir)}: não foi possível converter "
                        f"para JPEG ({why})")
    for p in _large(dest_dir):
        problems.append(f"{p.relative_to(dest_dir)}: {p.stat().st_size / 1e6:.1f} MB "
                        f"e não foi reduzida; o agente pode recusar-se a abrir "
                        f"uma imagem tão grande")
    text = dest_dir / ONLINE_TEXT
    if text.exists():
        for match in IMG_SRC.finditer(text.read_text(encoding="utf-8-sig")):
            src = match.group(2)
            if "/" in src or ":" in src or not (dest_dir / src).exists():
                problems.append(f"{ONLINE_TEXT}: a imagem {_image_name(src)!r} não "
                                f"foi transferida; exporte de novo, apague "
                                f"{dest_dir} e corra de novo o prepare")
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
        return f"{students[str(sid)]['name']} ({students[str(sid)]['number']}, submissão {sid})"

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
    print(f"{total} submissões: {len(reviews)} com correção de referência, "
          f"{len(queue)} por corrigir, {len(empty)} ausente(s) (nada submetido)")
    for sid in empty:
        print(f"  ausente (sem ficheiro nem texto): {who(sid)}")
    for sid, error in invalid.items():
        print(f"  correção inválida de {who(sid)}, de volta à fila: {error}")
    for sid, found in problems.items():
        for problem in found:
            print(f"  {who(sid)} pode estar ilegível: {problem}")
    if _converter_would_help([review / "files" / str(sid) for sid in problems]):
        print(f"  para converter as imagens acima, instale um conversor: {_install_hint()}")
    if strays:
        print(f"  ficheiros em {REVIEWS}/ que não são de nenhuma submissão deste workshop: {strays}")
    if bonus_max is None:
        print(f"  bónus dos comentários: ainda não escolhido. Proponha-o ao docente e depois "
              f"`workshop.py decide {path} --bonus <pontos>` (0 para nenhum)")
    elif not bonus_max:
        print("  bónus dos comentários: nenhum, por escolha do docente")
    else:
        print(f"  bónus dos comentários: até {bonus_max}; {len(bonus_queue)} "
              f"avaliação(ões) com comentários a apreciar -> {review / 'bonus-queue.json'}")
    for error in bonus_invalid:
        print(f"  apreciação inválida, de volta à fila do bónus: {error}")
    if reference:
        print(f"  material de referência: {len(reference)} ficheiro(s) em {base / 'reference'}")
    else:
        print(f"  material de referência: ainda nenhum. O enunciado, os slides "
              f"(em PDF), uma folha de consulta ou uma resolução modelo colocados em "
              f"{base / 'reference'} são lidos por todos os corretores")
    print(f"  notas de interpretação: {notes if notes.exists() else 'nenhuma (' + str(notes) + ')'}")
    print(f"  autores das submissões: {review / 'students.json'}")
    print(f"-> {review / 'queue.json'}")


def _author(sub):
    """Name and student number of a submission's author: what the teacher
    knows a submission by. No grades, so the session can read it while the
    grading is still blind."""
    user = sub.get("author") or {}
    return {"name": user.get("fullname") or f"utilizador {sub['authorid']}",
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
        names = ", ".join(_author(s)["name"] for s in found) or "ninguém"
        raise MoodleError(f"{who!r} tem de corresponder a uma só submissão; corresponde a: {names}")
    return found[0]


def cmd_confirm(args):
    """Mark a low-confidence reference review of a submission as checked by the
    teacher, so it counts like any other. The grades are left as they are."""
    data = json.loads(Path(args.export).read_text(encoding="utf-8-sig"))
    sub = _submission_of(data, args.student)
    author = _author(sub)
    path = Path(args.export).parent / REVIEWS / f"{sub['id']}.json"
    if not path.exists():
        raise MoodleError(f"{author['name']} ({author['number']}): {path} não existe")
    review = json.loads(path.read_text(encoding="utf-8-sig"))
    if review.get("confidence") != "low":
        print(f"{author['name']} ({author['number']}): a confiança já é "
              f"{review.get('confidence')!r}")
        return
    review["confidence"] = "medium"
    review["confirmed_by_teacher"] = True
    path.write_text(json.dumps(review, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{author['name']} ({author['number']}): confirmada pelo docente, "
          f"conta agora como confiança média")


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
            print(f"aviso: --{name.replace('_', '-')} {flag:g} é diferente do "
                  f"{decided[name]:g} que o docente decidiu", file=sys.stderr)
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
        what = ("ainda não foi confirmada pelo docente" if confirmed is None else
                f"foi confirmada para os máximos {confirmed[0]:g}/{confirmed[1]:g}, "
                f"mas o workshop tem agora {results.maxima(data)[0]:g}/"
                f"{results.maxima(data)[1]:g}")
        print(f"aviso: a fórmula da nota final {what} "
              f"(`workshop.py formula`, depois `decide --formula-ok`)", file=sys.stderr)
    if decided.get("bonus") is None:
        print("aviso: o docente ainda não escolheu o bónus dos comentários, por "
              "isso não se aplica nenhum (`workshop.py decide --bonus`)", file=sys.stderr)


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
        print("(confirmada pelo docente)")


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
        print(f"fórmula confirmada para os máximos {decided['formula'][0]:g}/"
              f"{decided['formula'][1]:g} (se exportar de novo com outros "
              f"máximos, volta a ser pedida)")
    if args.missed:
        decided["missed"] = args.missed
        print("uma avaliação por fazer custa " + (
            "a atividade inteira (nota final 0)" if args.missed == "final"
            else "só o seu próprio 0 na nota da avaliação"))
    if args.bonus is not None:
        if not 0 <= args.bonus <= 100:
            raise MoodleError("--bonus tem de estar entre 0 e 100")
        decided["bonus"] = args.bonus
        if not args.bonus:
            print("bónus dos comentários: nenhum. As apreciações já feitas em bonus/ são ignoradas.")
        else:
            above = [p.name for p in sorted((base / "bonus").glob("*.json"))
                     if json.loads(p.read_text(encoding="utf-8-sig")).get("bonus", 0) > args.bonus]
            print(f"bónus dos comentários: até {args.bonus} pontos por avaliação.")
            if above:
                print(f"  {len(above)} apreciação(ões) já feita(s) acima de {args.bonus} "
                      f"volta(m) à fila do bónus no próximo prepare: {above}")
    for name in KNOBS:
        value = getattr(args, name)
        if value is not None:
            if value < 0:
                raise MoodleError(f"--{name.replace('_', '-')} não pode ser negativo")
            decided[name] = value
            print(f"{name.replace('_', ' ')}: {value:g}")
    if not (args.formula_ok or args.missed or args.bonus is not None
            or any(getattr(args, name) is not None for name in KNOBS)):
        raise MoodleError("nada a registar: indique --formula-ok, --missed, "
                          "--bonus, --strictness ou --reference-weight")
    record.write_text(json.dumps(decided, indent=1), encoding="utf-8")


def _migrate(base):
    """Exports made before version 1.1 kept the reference reviews in
    claude/. Move them to their current folder, once."""
    old, new = base / "claude", base / REVIEWS
    if old.is_dir() and not new.exists():
        old.rename(new)
        print(f"{old} movido para {new}")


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
    print(f"{len(references)} correções de referência, {pending} submissões sem correção -> {out}")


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
    print(f"{len(plan['submissions'])} notas de submissão e "
          f"{len(plan['assessments'])} notas de avaliação a substituir, "
          f"{len(plan['skipped'])} submissões ignoradas, "
          f"{len(plan['absent'])} alunos ausentes -> {out}")
    for s in plan["skipped"]:
        print(f"  ignorada: {s['author']} (submissão {s['submissionid']}): {s['reason']}")
    for s in plan["absent"]:
        print(f"  ausente, nada a substituir: {s['author']} ({s['number']})")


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
        problems.append(f"o workshop está na fase {PHASES.get(workshop['phase'])}; "
                        f"para substituir notas tem de estar na fase de avaliação final")
    maxima = plan["maxima"]
    if (workshop["grade"], workshop["gradinggrade"]) != (maxima["submission"],
                                                         maxima["assessment"]):
        problems.append(
            f"os máximos do workshop são {workshop['grade']:g}/"
            f"{workshop['gradinggrade']:g} e o plano precisa de "
            f"{maxima['submission']:g}/{maxima['assessment']:g}: as definições "
            f"mudaram desde a exportação; exporte de novo, confirme a fórmula "
            f"com o docente e refaça o relatório e o plano")

    live_subs = {s["id"]: s for s in m.ws("mod_workshop_get_submissions",
                                          workshopid=workshopid,
                                          perpage=1000)["submissions"]}
    live = _live_assessments(m, plan)
    for s in plan["submissions"]:
        if s["submissionid"] not in live_subs:
            problems.append(f"a submissão {s['submissionid']} já não existe")
    for a in plan["assessments"]:
        now = live.get(a["assessmentid"])
        if now is None:
            problems.append(f"a avaliação {a['assessmentid']} já não existe")
        elif now["grade"] != a["grade"] or int(now["weight"]) != a["weight"]:
            problems.append(f"a avaliação {a['assessmentid']} ({a['reviewer']}) "
                            f"mudou desde a exportação: exporte de novo")

    if problems:
        for p in problems:
            print(f"{'aviso' if args.dry_run else 'erro'}: {p}", file=sys.stderr)
        if not args.dry_run:
            raise MoodleError(f"{len(problems)} problema(s), nada foi escrito")

    for s in plan["submissions"]:
        print(f"  submissão {s['submissionid']:>6} {s['author']:<30} "
              f"gradeover {s['gradeover']:>3}/{maxima['submission']:g}")
    for a in plan["assessments"]:
        print(f"  avaliação {a['assessmentid']:>6} {a['reviewer']:<30} "
              f"gradinggradeover {a['gradinggradeover']:>3}/{maxima['assessment']:g}")
    if args.dry_run:
        print("simulação: nada foi escrito")
        return

    failed = 0
    for s in plan["submissions"]:
        result = m.ws("mod_workshop_evaluate_submission",
                      submissionid=s["submissionid"], feedbacktext=s["feedback"],
                      feedbackformat=1,
                      published=int(bool(live_subs[s["submissionid"]].get("published"))),
                      gradeover=str(s["gradeover"]))
        failed += _report_write(f"submissão {s['submissionid']}", result)
    for a in plan["assessments"]:
        # weight is always written, so the current one is passed back.
        result = m.ws("mod_workshop_evaluate_assessment",
                      assessmentid=a["assessmentid"], feedbacktext=a["feedback"],
                      feedbackformat=1, weight=a["weight"],
                      gradinggradeover=str(a["gradinggradeover"]))
        failed += _report_write(f"avaliação {a['assessmentid']}", result)
    print(f"{len(plan['submissions']) + len(plan['assessments']) - failed} escritas, "
          f"{failed} falhadas. Confirme-as com `verify` e depois calcule no "
          f"workshop as notas das submissões e as notas das avaliações: só "
          f"então o Moodle junta as notas substituídas.")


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
        names = ", ".join(people[u][0] for u in found) or "ninguém"
        raise MoodleError(f"--only {who!r} tem de corresponder a um só aluno; corresponde a: {names}")
    uid = found[0]
    print(f"só {people[uid][0]} ({people[uid][1]})")
    return {**plan,
            "submissions": [s for s in plan["submissions"] if s["authorid"] == uid],
            "assessments": [a for a in plan["assessments"] if a["reviewerid"] == uid]}


def _report_write(what, result):
    if result.get("status"):
        return 0
    print(f"erro: {what}: {result.get('warnings')}", file=sys.stderr)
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
            wrong.append(f"submissão {s['submissionid']} ({s['author']}): "
                         f"esperado {s['gradeover']}/{maxsub:g}, o Moodle tem "
                         f"{over if over is None else f'{over * maxsub / 100:g}'}")
    live = _live_assessments(m, plan)
    for a in plan["assessments"]:
        now = live.get(a["assessmentid"], {})
        over = now.get("gradinggradeover")
        if (over is None or abs(over - 100 * a["gradinggradeover"] / maxrev) > 0.01
                or not now.get("feedbackreviewer")):
            wrong.append(f"avaliação {a['assessmentid']} ({a['reviewer']}): "
                         f"esperado {a['gradinggradeover']}/{maxrev:g}, o Moodle tem "
                         f"{over if over is None else f'{over * maxrev / 100:g}'}")
    for w in wrong:
        print(f"diferença: {w}", file=sys.stderr)
    print(f"{len(plan['submissions'])} submissões e {len(plan['assessments'])} "
          f"avaliações verificadas, {len(wrong)} diferença(s)")
    if wrong:
        raise MoodleError("o Moodle não corresponde ao plano")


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
    print(f"{len(rows)} alunos -> {final}")
    for name, (column, grades) in tables.items():
        with open(path.parent / name, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["studentId", column])
            for number in sorted(grades):
                grade = grades[number]
                out.writerow([number, grade if grade == ABSENT else f"{grade:.2f}"])
        print(f"{len(grades)} alunos -> {path.parent / name}")
    if plan["skipped"]:
        print(f"aviso: {len(plan['skipped'])} submissão(ões) ignorada(s) sem "
              f"nota da submissão nem nota final nos CSV: "
              f"{', '.join(s['author'] for s in plan['skipped'])}", file=sys.stderr)


# ---------------------------------------------------------------------- main

def _knob_args(p, default_text):
    p.add_argument("--strictness", type=float,
                   help="nota da avaliação = 100 - strictness x média ponderada "
                        f"do erro por critério, no mínimo 0 ({default_text}2)")
    p.add_argument("--reference-weight", type=float,
                   help="peso da correção de referência na nota da submissão, "
                        f"sendo 1 o de um aluno ({default_text}4)")


def _grading_args(p):
    p.add_argument("export", help="caminho de um workshop.json escrito pelo export")
    _knob_args(p, "para experimentar um valor; por omissão: a decisão do docente, ou ")
    p.add_argument("--comparison", type=float, choices=results.COMPARISON_LEVELS,
                   help="nível de comparação das avaliações do Moodle, de 1 (muito "
                        "exigente) a 9 (muito tolerante) (por omissão: deduzido das "
                        "notas das avaliações guardadas no Moodle)")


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

    p = sub.add_parser("login", help="obter um token do Moodle e guardá-lo, "
                                     "entrando numa página no browser")
    p.add_argument("--url", help=f"endereço do Moodle (por omissão: {DEFAULT_URL})")
    p.add_argument("--no-browser", action="store_true",
                   help="mostrar o endereço da página de entrada em vez de a abrir")
    p.add_argument("--terminal", action="store_true",
                   help="pedir o utilizador e a palavra-passe neste terminal "
                        "(corra-o no seu próprio terminal)")
    p.add_argument("--token", action="store_true",
                   help="colar neste terminal um token que já tem, em vez de "
                        "entrar com a palavra-passe")

    p = sub.add_parser("list", help="mostrar os workshops das suas unidades "
                                    "curriculares do ano letivo atual")
    p.add_argument("--all", action="store_true",
                   help="mostrar também os dos anos letivos anteriores")

    p = sub.add_parser("export", help="transferir submissões, avaliações dos colegas e ficheiros")
    p.add_argument("workshopid", type=int, help="a coluna wid do `list`")
    p.add_argument("--out")
    p.add_argument("--no-files", action="store_true")

    p = sub.add_parser("prepare", help="preparar a rubrica, os ficheiros e as filas "
                                       "para os agentes que corrigem (offline)")
    p.add_argument("export", help="caminho de um workshop.json escrito pelo export")

    p = sub.add_parser("confirm", help="contar uma correção de referência de baixa "
                                       "confiança que o docente verificou (offline)")
    p.add_argument("export", help="caminho de um workshop.json escrito pelo export")
    p.add_argument("student", help="o número de aluno do autor, parte do nome, "
                                   "ou o id da submissão")

    formula = sub.add_parser("formula", help="explicar como a nota final vai ser "
                                             "calculada, para o docente confirmar "
                                             "(offline)")
    _grading_args(formula)

    p = sub.add_parser("decide", help="registar as decisões do docente (offline)")
    p.add_argument("export", help="caminho de um workshop.json escrito pelo export")
    p.add_argument("--formula-ok", action="store_true",
                   help="o docente concorda com a fórmula mostrada pelo `formula`, "
                        "para os máximos atuais do workshop")
    p.add_argument("--missed", choices=results.MISSED_RULES,
                   help="o que custa uma avaliação atribuída e por fazer: "
                        "'final', a atividade inteira (nota final 0), ou 'review', "
                        "só o seu próprio 0 na nota da avaliação (por omissão: final)")
    p.add_argument("--bonus", type=int, metavar="PONTOS",
                   help="máximo de pontos que uma avaliação pode ganhar na sua "
                        "nota pelos comentários; 0 para nenhum bónus")
    _knob_args(p, "por omissão: ")

    report = sub.add_parser("report", help="escrever results-workshop-<nome>.md "
                                           "(offline)")
    plan = sub.add_parser("plan", help="escrever publish.json, as notas substituídas "
                                       "e o feedback a enviar para o Moodle (offline)")
    for p in (report, plan):
        _grading_args(p)
    report.add_argument("--gap", type=float, default=15,
                        help="destacar as notas dos colegas que se afastam este número "
                             "de pontos ou mais da correção de referência (por omissão: 15)")
    report.add_argument("--out", help="por omissão: junto da exportação")
    plan.add_argument("--out", help="por omissão: publish.json junto da exportação")

    for name, text in (("publish", "escrever no Moodle as notas substituídas e o "
                                   "feedback de um publish.json"),
                       ("verify", "confirmar que o Moodle tem o que um publish.json "
                                  "planeou")):
        p = sub.add_parser(name, help=text)
        p.add_argument("plan", help="caminho de um publish.json escrito pelo plan")
        p.add_argument("--only", metavar="ALUNO",
                       help="só o que define a nota deste aluno (um número de "
                            "aluno ou parte do nome)")
        if name == "publish":
            p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("csv", help="escrever as notas das submissões e das avaliações "
                                   "em CSV (offline)")
    p.add_argument("plan", help="caminho de um publish.json escrito pelo plan")
    p.add_argument("--scale", type=float, default=20,
                   help="escala das notas nos CSV (por omissão: 20)")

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
        print(f"erro: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
