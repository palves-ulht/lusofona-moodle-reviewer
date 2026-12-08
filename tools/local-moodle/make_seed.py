"""Turn a workshop export (workshop.py export) into an anonymous seed for a
local Moodle: made-up students in a random order, every submission with its
files and online text, every allocation, and every peer assessment with its
grades and comments per criterion.

    python3 make_seed.py <export folder> <seed folder>

Writes <seed folder>/seed.json, <seed folder>/files/ (photos re-encoded
without metadata, under neutral names) and <seed folder>/mapping.json, which
links each made-up student to the real one: it holds personal data, keep it
next to the export and never share it. seed.php loads the seed into Moodle.

Anonymity: titles become "TPC", real names and student numbers are
replaced in every text, file names are dropped, photo metadata (GPS, phone,
date) is removed. Needs Pillow for photos; other files are copied as they are.
"""
import json
import random
import re
import shutil
import sys
from pathlib import Path


def _clean_image(src, dest):
    """Copy an image upright, without metadata, in its own format."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        sys.exit("make_seed.py needs Pillow to remove photo metadata: pip install pillow")
    with Image.open(src) as img:
        fmt = img.format
        img = ImageOps.exif_transpose(img)
        clean = Image.new(img.mode, img.size)
        clean.paste(img)
        if fmt == "JPEG":
            clean.convert("RGB").save(dest, "JPEG", quality=95)
        else:
            clean.save(dest, fmt)


def build(export_dir, seed_dir):
    export_dir, seed_dir = Path(export_dir), Path(seed_dir)
    data = json.loads((export_dir / "workshop.json").read_text())
    (seed_dir / "files").mkdir(parents=True, exist_ok=True)

    users = {}
    for sub in data["submissions"]:
        for u in [sub["author"]] + [a["reviewer"] for a in sub["assessments"]]:
            users[u["id"]] = u
    order = list(users)
    random.Random(data["workshopid"]).shuffle(order)
    fake = {uid: {"key": f"u{n}", "username": f"aluno{n:02d}", "firstname": "Aluno",
                  "lastname": f"{n:02d}", "idnumber": f"a2299{n:04d}",
                  "email": f"aluno{n:02d}@example.com"}
            for n, uid in enumerate(order, 1)}

    # Every real name (whole and each word of 3+ letters) and student number,
    # longest first, to be replaced by the made-up student's.
    swaps = []
    for uid, u in users.items():
        alias = f"Aluno {fake[uid]['lastname']}"
        swaps.append((u["fullname"], alias))
        swaps += [(w, alias) for w in u["fullname"].split() if len(w) >= 3
                  and w.lower() not in ("dos", "das", "de", "da", "do")]
        if u.get("idnumber"):
            swaps.append((u["idnumber"].lstrip("a"), fake[uid]["idnumber"].lstrip("a")))
    swaps.sort(key=lambda s: -len(s[0]))

    def scrub(text):
        for real, alias in swaps:
            text = re.sub(rf"\b{re.escape(real)}\b", alias, text or "", flags=re.I)
        return re.sub(r"\ba?2\d{7}\b", "a22990000", text)

    submissions = []
    for n, sub in enumerate(sorted(data["submissions"], key=lambda s: order.index(s["authorid"])), 1):
        files = []
        for f in sub.get("attachmentfiles") or []:
            src = export_dir / f["localpath"]
            ext = Path(f["filename"]).suffix.lower() or ".bin"
            dest = seed_dir / "files" / f"s{n:02d}-{len(files) + 1}{ext}"
            if f.get("mimetype", "").startswith("image/"):
                _clean_image(src, dest)
            else:
                shutil.copyfile(src, dest)
            files.append({"path": f"files/{dest.name}",
                          "filename": f"diagrama{ext}" if len(sub["attachmentfiles"]) == 1
                          else f"ficheiro{len(files) + 1}{ext}"})
        submissions.append({
            "author": fake[sub["authorid"]]["key"],
            "title": "TPC", "content": scrub(sub.get("content")),
            "contentformat": sub.get("contentformat", 1),
            "timecreated": sub.get("timecreated"), "late": sub.get("late", 0),
            "files": files,
            "assessments": [{
                "reviewer": fake[a["reviewerid"]]["key"], "weight": a.get("weight", 1),
                "grades": None if a["grade"] is None else a["dimensiongrades"],
                "comments": [scrub(c) for c in a["dimensioncomments"]],
                "feedbackauthor": scrub(a.get("feedbackauthor")),
                "timecreated": a.get("timecreated"),
            } for a in sub["assessments"]],
            "original_grade": sub.get("grade"),
        })

    seed = {"workshop": data["name"], "students": [fake[uid] for uid in order],
            "submissions": submissions}
    (seed_dir / "seed.json").write_text(json.dumps(seed, indent=1, ensure_ascii=False))
    (seed_dir / "mapping.json").write_text(json.dumps(
        {fake[uid]["username"]: {"name": users[uid]["fullname"], "number": users[uid].get("idnumber")}
         for uid in order}, indent=1, ensure_ascii=False))
    return seed_dir / "seed.json"


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print(build(sys.argv[1], sys.argv[2]))
