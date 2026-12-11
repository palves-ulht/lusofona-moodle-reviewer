"""Tests of the skill's scripts, offline, on the synthetic export in
fixture.py. Standard library only:

    python3 -m unittest discover tests
"""
import argparse
import contextlib
import csv
import io
import json
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import unittest
import zipfile
from unittest import mock
from pathlib import Path

import fixture  # also puts the scripts folder on sys.path
import login
import report
import workshop
from moodle import MoodleError, assessment_grade

DIMS = fixture.DIMENSIONS
SCRIPTS_DIR = fixture.SCRIPTS


def run(func, **kwargs):
    """Run a workshop.py command and return what it printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        func(argparse.Namespace(**kwargs))
    return out.getvalue()


def write_review(base, sid, grades, confidence="high", **extra):
    review = {"submissionid": sid, "grades": grades,
              "comments": [f"comentário {i + 1}" for i in range(len(grades))],
              "confidence": confidence, "summary": "...", **extra}
    path = base / report.REVIEWS / f"{sid}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    return path


class GradeMaths(unittest.TestCase):
    """The numbers students will dispute."""

    def test_accumulative_grade_normalises_each_criterion_first(self):
        self.assertAlmostEqual(assessment_grade([4, 2, 10], DIMS), 100)
        self.assertAlmostEqual(assessment_grade([0, 0, 0], DIMS), 0)
        # (3/4 x 1 + 1/2 x 3 + 4/10 x 2) / 6, not (3 + 3 + 8) / (4 + 6 + 20)
        self.assertAlmostEqual(assessment_grade([3, 1, 4], DIMS), 100 * 3.05 / 6)

    def test_review_quality(self):
        score, error = report.review_quality([3, 1, 4], [3, 1, 2], DIMS, 2)
        self.assertAlmostEqual(error, 0.4 / 6)
        self.assertAlmostEqual(score, 100 * (1 - 2 * 0.4 / 6))
        self.assertEqual(report.review_quality([4, 2, 10], [4, 2, 10], DIMS, 2)[0], 100)
        # Off by half the scale everywhere, at strictness 2: 0.
        self.assertEqual(report.review_quality([2, 1, 5], [4, 2, 10], DIMS, 2)[0], 0)
        # Floored at 0.
        self.assertEqual(report.review_quality([0, 0, 0], [4, 2, 10], DIMS, 2)[0], 0)

    def test_identical_assessments_all_score_100_with_moodle_best(self):
        batch = {1: (1.0, [3, 1, 4]), 2: (1.0, [3, 1, 4])}
        self.assertEqual(report.best_grading_grades(batch, DIMS, 5), {1: 100.0, 2: 100.0})

    def test_comparison_level_is_inferred_from_what_moodle_stored(self):
        data = json.loads(fixture.build(tempfile.mkdtemp()).read_text(encoding="utf-8"))
        for sub in data["submissions"]:
            stored = report.best_grading_grades(report._peer_batch(sub), DIMS, 3)
            for a in sub["assessments"]:
                if a["id"] in stored:
                    a["gradinggrade"] = stored[a["id"]]
        level, matched, total = report.infer_comparison(data)
        self.assertEqual(level, 3)
        self.assertEqual(matched, total)

    def test_points_are_whole(self):
        self.assertEqual(report._pts(83.4, 60), 50)
        self.assertIsInstance(report._pts(83.4, 60), int)


class ReviewFiles(unittest.TestCase):

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)

    def test_valid_review(self):
        path = write_review(self.base, 1001, [3, 1, 2])
        self.assertAlmostEqual(report.read_reference_review(path, DIMS)["grade"],
                               assessment_grade([3, 1, 2], DIMS))

    def test_invalid_reviews_name_the_problem(self):
        cases = {
            "submissionid tem de ser 1001": dict(sid=1001, grades=[3, 1, 2], submissionid=1002),
            "esperavam-se 3 notas": dict(sid=1001, grades=[3, 1]),
            "critério 2: nota 5 fora de 0..2": dict(sid=1001, grades=[3, 5, 2]),
            "critério 1: nota True": dict(sid=1001, grades=[True, 1, 2]),
            "confidence tem de ser": dict(sid=1001, grades=[3, 1, 2], confidence="sure"),
        }
        for message, kwargs in cases.items():
            with self.subTest(message):
                path = write_review(self.base, **kwargs)
                with self.assertRaisesRegex(MoodleError, message):
                    report.read_reference_review(path, DIMS)

    def test_empty_comment_and_broken_json(self):
        path = write_review(self.base, 1001, [3, 1, 2])
        review = json.loads(path.read_text(encoding="utf-8"))
        review["comments"][2] = " "
        path.write_text(json.dumps(review), encoding="utf-8")
        with self.assertRaisesRegex(MoodleError, "critério 3: comentário vazio"):
            report.read_reference_review(path, DIMS)
        path.write_text('{"submissionid": 1001, "grades": [3, 1', encoding="utf-8")
        with self.assertRaisesRegex(MoodleError, "JSON inválido"):
            report.read_reference_review(path, DIMS)

    def test_bonus_must_be_whole_and_in_range(self):
        folder = self.base / "bonus"
        folder.mkdir()
        (folder / "3002.json").write_text(json.dumps(
            {"assessmentid": 3002, "bonus": 11, "reason": "x", "best": ""}), encoding="utf-8")
        with self.assertRaisesRegex(MoodleError, "número inteiro de 0 a 10"):
            report.load_bonus(folder, 10)


class Prepare(unittest.TestCase):

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build(self.base)
        self.out = run(workshop.cmd_prepare, export=str(self.export))
        self.queue = json.loads((self.base / "review" / "queue.json").read_text(encoding="utf-8"))

    def staged(self, sid):
        return sorted(p.name for p in (self.base / "review" / "files" / str(sid)).iterdir())

    def test_rubric_numbers_criteria_from_1(self):
        rubric = (self.base / "review" / "rubric.md").read_text(encoding="utf-8")
        self.assertIn("### Criterion 1 - max 4", rubric)
        self.assertIn("### Criterion 3 - max 10", rubric)
        self.assertNotIn("index", rubric)

    def test_students_json_names_authors_without_grades(self):
        students = json.loads((self.base / "review" / "students.json").read_text(encoding="utf-8"))
        self.assertEqual(students["1001"], {"name": "Ana Silva", "number": "a22501234"})
        self.assertNotIn("grade", json.dumps(students))

    def test_queue_has_no_names(self):
        text = json.dumps(self.queue, ensure_ascii=False)
        for name, _ in fixture.STUDENTS.values():
            self.assertNotIn(name, text)

    def test_online_text_with_only_an_image_is_not_absent(self):
        self.assertEqual([e["submissionid"] for e in self.queue["pending"]], [1001, 1002, 1003])
        self.assertIn("ausente (sem ficheiro nem texto): Diogo Lopes (a22502468, submissão 1004)", self.out)

    def test_online_text_image_is_staged_and_linked(self):
        files = self.staged(1003)
        self.assertIn("texto-online.html", files)
        image = next(f for f in files if f.startswith("texto-online-image"))
        html = (self.base / "review" / "files" / "1003" / "texto-online.html").read_text(encoding="utf-8")
        self.assertIn(f'src="{image}"', html)
        self.assertNotIn("1003", [str(e["submissionid"]) for e in self.queue["pending"]
                                  if e.get("reading_problems")])

    def test_unconverted_heic_is_reported_by_student_name(self):
        entry = next(e for e in self.queue["pending"] if e["submissionid"] == 1002)
        self.assertTrue(any("IMG_0042" in p for p in entry["reading_problems"]))
        self.assertIn("Bruno Costa (a22504567, submissão 1002) pode estar ilegível", self.out)

    def test_zip_is_extracted(self):
        self.assertTrue((self.base / "review" / "files" / "1001" / "projeto" / "src"
                         / "Funcionario.java").exists())

    def test_valid_review_leaves_queue_invalid_comes_back(self):
        write_review(self.base, 1001, [3, 1, 2])
        write_review(self.base, 1002, [9, 1, 2])
        out = run(workshop.cmd_prepare, export=str(self.export))
        queue = json.loads((self.base / "review" / "queue.json").read_text(encoding="utf-8"))
        pending = {e["submissionid"]: e for e in queue["pending"]}
        self.assertNotIn(1001, pending)
        self.assertIn("fora de 0..4", pending[1002]["invalid"])
        self.assertIn("correção inválida de Bruno Costa", out)

    def test_bonus_queue_skips_low_confidence_and_comment_less(self):
        run(workshop.cmd_decide, export=str(self.export), bonus=10, formula_ok=False, missed=None, strictness=None, reference_weight=None)
        write_review(self.base, 1001, [3, 1, 2])
        write_review(self.base, 1003, [2, 2, 5], confidence="low")
        run(workshop.cmd_prepare, export=str(self.export))
        bonus = json.loads((self.base / "review" / "bonus-queue.json").read_text(encoding="utf-8"))
        # 3001 and 3002 have comments; 3003 is the teacher's; 1003's review is low.
        self.assertEqual([e["assessmentid"] for e in bonus["pending"]], [3001, 3002])
        self.assertEqual(bonus["pending"][1]["comments"][0]["criterion"], 1)

    def test_confirm_by_student_number(self):
        path = write_review(self.base, 1003, [2, 2, 5], confidence="low")
        out = run(workshop.cmd_confirm, export=str(self.export), student="a22507890")
        self.assertIn("Carla Mendes", out)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["confidence"], "medium")
        with self.assertRaisesRegex(MoodleError, "tem de corresponder a uma só submissão"):
            run(workshop.cmd_confirm, export=str(self.export), student="a")


def _jpeg_segments(path):
    """The marker bytes of a JPEG's header segments, up to the image data."""
    data = path.read_bytes()
    assert data[:2] == b"\xff\xd8", f"{path.name} is not a JPEG"
    markers, i = [], 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker == 0xDA:  # start of scan: the image data follows
            break
        markers.append(marker)
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return markers


def _jpeg_size(path):
    """(width, height) of a JPEG, from its frame header."""
    data = path.read_bytes()
    for marker, start, _ in workshop._jpeg_segments(data):
        if marker in (0xC0, 0xC1, 0xC2):
            return (int.from_bytes(data[start + 7:start + 9], "big"),
                    int.from_bytes(data[start + 5:start + 7], "big"))


class PhotoMetadata(unittest.TestCase):
    """Staged photos carry no metadata (a phone photo's GPS position can say
    where a student lives) and stay upright when it goes."""

    # 300 x 150, EXIF orientation 6 (turn 90 degrees clockwise), a GPS
    # position and a phone model. Made with Pillow; nothing real in it.
    PHOTO = fixture.ASSETS / "foto-gps-orientacao-6.jpg"

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)

    def test_orientation_is_read_from_exif(self):
        self.assertEqual(workshop._jpeg_orientation(self.PHOTO), 6)
        self.assertIn(0xE1, _jpeg_segments(self.PHOTO))
        self.assertEqual(workshop._jpeg_orientation(fixture.ASSETS / "diagrama-bruno.jpg"), 1)

    def test_strip_keeps_the_image_and_drops_the_rest(self):
        copy = self.base / "foto.jpg"
        shutil.copyfile(self.PHOTO, copy)
        workshop._strip_jpeg_metadata(copy)
        self.assertNotIn(0xE1, _jpeg_segments(copy))
        self.assertEqual(_jpeg_size(copy), (300, 150))
        original = self.PHOTO.read_bytes()
        stripped = copy.read_bytes()
        scan = original.index(b"\xff\xda")
        self.assertTrue(stripped.endswith(original[scan:]))
        self.assertNotIn(b"Telemovel", stripped)

    def test_strip_leaves_anything_else_alone(self):
        other = self.base / "nao-e.jpg"
        other.write_bytes(b"not a jpeg at all")
        workshop._strip_jpeg_metadata(other)
        self.assertEqual(other.read_bytes(), b"not a jpeg at all")

    @unittest.skipUnless(workshop._converters(), "no image converter installed")
    def test_staged_photo_is_upright_small_and_clean(self):
        src = self.base / "1001_IMG_0001.jpg"
        shutil.copyfile(self.PHOTO, src)
        dest_dir = self.base / "staged"
        dest_dir.mkdir()
        staged = workshop._stage(src, dest_dir, "image/jpeg")
        self.assertEqual(staged.name, "IMG_0001.jpg")
        # Turned as the orientation says, and not enlarged to 2000 px.
        self.assertEqual(_jpeg_size(staged), (150, 300))
        self.assertFalse({0xE1, 0xE2, 0xED, 0xFE} & set(_jpeg_segments(staged)))
        self.assertEqual(workshop._jpeg_orientation(staged), 1)


class AparelhagemWorkshop(unittest.TestCase):
    """The TPC 3 workshop: the real rubric of 12 weighted criteria and four
    real photos of hand-drawn diagrams, graded as the teacher settled them."""

    DIMS = fixture.APARELHAGEM_DIMENSIONS
    SETTLED = {sid: grades for sid, (_, _, grades) in fixture.APARELHAGEM.items()}

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build_aparelhagem(self.base)
        self.out = run(workshop.cmd_prepare, export=str(self.export))
        self.queue = json.loads((self.base / "review" / "queue.json").read_text(encoding="utf-8"))

    def staged(self, sid):
        return sorted(p.name for p in (self.base / "review" / "files" / str(sid)).iterdir())

    def test_real_photos_carry_no_metadata(self):
        # EXIF (APP1) can hold GPS coordinates, the phone and the date;
        # APP13 (Photoshop) and APP2 (ICC) are not needed either.
        for photo, _, _ in fixture.APARELHAGEM.values():
            with self.subTest(photo):
                markers = _jpeg_segments(fixture.ASSETS / photo)
                self.assertFalse({0xE1, 0xE2, 0xED} & set(markers), markers)

    def test_rubric_lists_the_twelve_criteria_with_maxima_and_weights(self):
        rubric = (self.base / "review" / "rubric.md").read_text(encoding="utf-8")
        for n, d in enumerate(self.DIMS, 1):
            self.assertIn(f"### Criterion {n} - max {int(d['max'])}, weight {int(d['weight'])}",
                          rubric)
        self.assertIn("ligarTodos()", rubric)
        self.assertIn("cábula", rubric)

    def test_photo_and_online_code_are_staged_together(self):
        self.assertEqual([e["submissionid"] for e in self.queue["pending"]],
                         [2001, 2002, 2003, 2004])
        self.assertTrue(all(not e.get("reading_problems") for e in self.queue["pending"]))
        for sid in (2001, 2002):
            self.assertEqual(self.staged(sid), ["diagrama.jpg", "texto-online.html"])
            code = (self.base / "review" / "files" / str(sid) / "texto-online.html").read_text(encoding="utf-8")
            self.assertIn("ligar();", code)

    def test_photo_without_online_text_is_not_absent(self):
        # 2003 wrote ligarTodos() on paper, in the photo; 2004 never wrote it.
        for sid in (2003, 2004):
            self.assertEqual(self.staged(sid), ["diagrama.jpg"])
        self.assertNotIn("ausente (sem ficheiro", self.out)

    def test_settled_grades_with_the_criterion_weights(self):
        # 17.75 of 18 weighted points: only the rasura of criterion 1 is missing.
        self.assertAlmostEqual(assessment_grade(self.SETTLED[2001], self.DIMS), 100 * 17.75 / 18)
        # No constructors, no visibility, no ligarTodos() and no implementation,
        # yet above 50: criteria 7, 8 and 12 weigh 1 each, against 18 in all.
        self.assertAlmostEqual(assessment_grade(self.SETTLED[2004], self.DIMS),
                               100 * (1 + 2 + 0.5 + 1.2 + 1 + 2 + 1 / 3 + 2) / 18)
        self.assertAlmostEqual(assessment_grade(fixture.APARELHAGEM_MAX, self.DIMS), 100)

    def test_review_must_respect_each_criterion_maximum(self):
        cases = {
            "esperavam-se 12 notas": self.SETTLED[2001][:11],
            "critério 6: nota 2 fora de 0..1": self.SETTLED[2001][:5] + [2] + self.SETTLED[2001][6:],
            "critério 10: nota 3 fora de 0..1": self.SETTLED[2001][:9] + [3] + self.SETTLED[2001][10:],
        }
        for message, grades in cases.items():
            with self.subTest(message):
                path = write_review(self.base, 2001, grades)
                with self.assertRaisesRegex(MoodleError, message):
                    report.read_reference_review(path, self.DIMS)

    def test_settled_reviews_empty_the_queue(self):
        for sid, grades in self.SETTLED.items():
            write_review(self.base, sid, grades, confidence="medium" if sid >= 2003 else "high")
        run(workshop.cmd_prepare, export=str(self.export))
        queue = json.loads((self.base / "review" / "queue.json").read_text(encoding="utf-8"))
        self.assertEqual(queue["pending"], [])

    def test_generous_peer_scores_worse_than_the_careful_one(self):
        # On the incomplete diagram: full marks with "bom" against grades
        # that match the settled review criterion by criterion.
        settled = self.SETTLED[2004]
        careful = report.review_quality([4, 10, 2, 3, 5, 1, 0, 0, 1, 0, 2, 0], settled, self.DIMS, 2)[0]
        generous = report.review_quality(fixture.APARELHAGEM_MAX, settled, self.DIMS, 2)[0]
        self.assertEqual(careful, 100)
        self.assertLess(generous, 60)
        # Missing only the multi-level inheritance of 2002 costs little: 1 of 18.
        one_level = report.review_quality(fixture.APARELHAGEM_MAX[:8] + [3] + fixture.APARELHAGEM_MAX[9:],
                                          self.SETTLED[2002], self.DIMS, 2)[0]
        self.assertGreater(one_level, generous)

    def test_eval_export_is_this_fixture(self):
        # The eval grades-real-diagrams-aparelhagem ships a copy of this
        # export; regenerate it with `python3 tests/fixture.py <its folder>
        # aparelhagem` when the fixture changes.
        shipped = (SCRIPTS_DIR.parent / "evals" / "grades-real-diagrams-aparelhagem"
                   / "files" / "exports" / "ws901")
        self.assertEqual(json.loads((shipped / "workshop.json").read_text(encoding="utf-8")),
                         json.loads(self.export.read_text(encoding="utf-8")))
        for sid in self.SETTLED:
            name = f"{sid}_diagrama.jpg"
            self.assertEqual((shipped / "files" / name).read_bytes(),
                             (self.base / "files" / name).read_bytes(), name)

    def test_plan_gives_every_author_a_grade_and_feedback_per_criterion(self):
        for sid, grades in self.SETTLED.items():
            write_review(self.base, sid, grades)
        data = json.loads(self.export.read_text(encoding="utf-8"))
        references = report.load_reference_reviews(self.base / report.REVIEWS, self.DIMS)
        plan = report.publish_plan(data, references, 2, 4)
        numbers = {s["number"] for s in plan["submissions"]}
        self.assertEqual(numbers, {n for _, n in fixture.APARELHAGEM_STUDENTS.values()})
        for sub in plan["submissions"]:
            self.assertIsInstance(sub["gradeover"], int)
            self.assertIn("Critério 12", sub["feedback"])


class UnsafeZip(unittest.TestCase):

    def test_path_outside_the_folder_is_refused(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        src = base / "1_evil.zip"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("../../escape.txt", "x")
        with self.assertRaisesRegex(MoodleError, "caminho inseguro"):
            workshop._unzip(src, base / "out")


class Plan(unittest.TestCase):

    def test_undone_assessment_zeroes_the_final_and_feedback_is_portuguese(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        export = fixture.build(base)
        data = json.loads(export.read_text(encoding="utf-8"))
        for sid, grades in ((1001, [3, 1, 2]), (1002, [4, 2, 8]), (1003, [2, 2, 5])):
            write_review(base, sid, grades)
        references = report.load_reference_reviews(base / report.REVIEWS, DIMS)
        plan = report.publish_plan(data, references, 2, 4)
        diogo = [a for a in plan["assessments"] if a["number"] == "a22502468"]
        self.assertTrue(diogo)
        self.assertTrue(all(a["gradinggradeover"] == 0 for a in diogo))
        ana = next(s for s in plan["submissions"] if s["number"] == "a22501234")
        self.assertIsInstance(ana["gradeover"], int)
        self.assertIn("Critério 1", ana["feedback"])
        # Teacher's own assessment is never overridden.
        self.assertNotIn(3003, [a["assessmentid"] for a in plan["assessments"]])


class Absent(unittest.TestCase):
    """A student who submitted nothing is absent, never graded 0."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build(self.base)
        self.data = json.loads(self.export.read_text(encoding="utf-8"))
        for sid, grades in ((1001, [3, 1, 2]), (1002, [4, 2, 8]), (1003, [2, 2, 5])):
            write_review(self.base, sid, grades)
        self.references = report.load_reference_reviews(self.base / report.REVIEWS, DIMS)

    def test_report_says_absent_not_zero(self):
        text = report.render(self.data, self.references, 2, 15, 4)
        row = next(line for line in text.splitlines()
                   if line.startswith("| Diogo Lopes") and "proposta" not in line
                   and line.count("|") == 10)
        cells = [c.strip() for c in row.strip("|").split("|")]
        # Submission (Moodle + reference) and proposed final; the current
        # final is Moodle's own and may well be 0.
        self.assertEqual(cells[3], "ausente")
        self.assertEqual(cells[7], "ausente")
        self.assertNotIn("Claude", text)

    def test_plan_lists_absent_and_overrides_nothing(self):
        plan = report.publish_plan(self.data, self.references, 2, 4)
        self.assertEqual([s["number"] for s in plan["absent"]], ["a22502468"])
        self.assertNotIn(1004, [s["submissionid"] for s in plan["submissions"]])
        self.assertEqual(plan["skipped"], [])

    def test_csv_writes_absent(self):
        plan = report.publish_plan(self.data, self.references, 2, 4)
        path = self.base / "publish.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        run(workshop.cmd_csv, plan=str(path), scale=20)
        rows = (self.base / "submission-grades.csv").read_text(encoding="utf-8").splitlines()
        self.assertIn("a22502468,absent", rows)

    def test_final_grades_csv_has_five_columns_on_0_to_20(self):
        plan = report.publish_plan(self.data, self.references, 2, 4)
        path = self.base / "publish.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        run(workshop.cmd_csv, plan=str(path), scale=20)
        with open(self.base / "notas-finais.csv", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ["número", "nome", "nota submissão",
                                   "nota avaliação", "nota final"])
        by_number = {r[0]: r for r in rows[1:]}
        self.assertEqual(by_number["a22502468"][1:3], ["Diogo Lopes", "ausente"])
        self.assertEqual(by_number["a22502468"][4], "ausente")
        ana = by_number["a22501234"]
        sub = next(s for s in plan["submissions"] if s["number"] == "a22501234")
        mine = [a["gradinggradeover"] for a in plan["assessments"]
                if a["number"] == "a22501234"]
        self.assertEqual(float(ana[2]), round(20 * sub["gradeover"] / 60, 2))
        self.assertEqual(float(ana[3]), round(20 * sum(mine) / len(mine) / 40, 2))
        self.assertEqual(float(ana[4]),
                         round(20 * (sub["gradeover"] + sum(mine) / len(mine)) / 100, 2))
        for r in rows[1:]:
            for cell in r[2:]:
                if cell not in ("", "ausente"):
                    self.assertTrue(0 <= float(cell) <= 20)

    def test_undone_assessment_of_an_empty_submission_costs_nothing(self):
        sub = next(s for s in self.data["submissions"] if s["id"] == 1004)
        sub["assessments"] = [fixture._assessment(3008, 103, None, None)]
        sub["assessments"][0]["reviewer"] = fixture._user(103)
        plan = report.publish_plan(self.data, self.references, 2, 4)
        carla = next(s for s in plan["submissions"] if s["number"] == "a22507890")
        self.assertGreater(carla["gradeover"], 0)


class BrowserLogin(unittest.TestCase):
    """The sign-in page `login` serves, with Moodle replaced by `connect`."""

    def setUp(self):
        self.tries = []
        self.result = {}
        announced = threading.Event()

        def connect(username, password):
            self.tries.append((username, password))
            if password != "certa":
                raise MoodleError("Utilizador ou palavra-passe errados.")
            return {"fullname": "Ana <Silva>"}

        def announce(text, **_):
            self.url = re.search(r"http://\S+", text).group()
            announced.set()

        def serve():
            try:
                self.result["info"] = login.browser_login(
                    "https://moodle.example", connect, timeout=20,
                    open_browser=False, announce=announce)
            except MoodleError as error:
                self.result["error"] = error

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        self.assertTrue(announced.wait(5))

    def tearDown(self):
        if self.thread.is_alive():  # end it: sign in
            self.post(username="ana", password="certa")
        self.thread.join(5)

    def request(self, url, data=None, headers=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, ""

    def post(self, headers=None, **fields):
        return self.request(self.url, fields, headers)

    def test_serves_the_form_on_this_computer_only(self):
        self.assertTrue(self.url.startswith("http://127.0.0.1:"))
        status, page = self.request(self.url)
        self.assertEqual(status, 200)
        self.assertIn('type="password"', page)
        self.assertIn("moodle.example", page)

    def test_wrong_address_and_other_sites_are_refused(self):
        origin = self.url.rsplit("/", 1)[0]
        self.assertEqual(self.request(origin + "/")[0], 404)
        for origin in ("https://evil.example", "null"):
            self.assertEqual(self.post({"Origin": origin},
                                       username="a", password="certa")[0], 404)
        self.assertEqual(self.tries, [])

    def test_wrong_password_shows_the_error_and_keeps_waiting(self):
        status, page = self.post(username="ana", password="errada")
        self.assertIn("palavra-passe errados", page)
        self.assertIn('value="ana"', page)
        self.assertNotIn("errada", page)
        self.assertTrue(self.thread.is_alive())

    def test_empty_form_does_not_reach_moodle(self):
        status, page = self.post(username="ana", password="")
        self.assertIn("Escreva o utilizador", page)
        self.assertEqual(self.tries, [])

    def test_sign_in_ends_the_command(self):
        origin = self.url.rsplit("/", 1)[0]
        status, page = self.post({"Origin": origin}, username="ana", password="certa")
        self.thread.join(5)
        self.assertEqual(self.result["info"]["fullname"], "Ana <Silva>")
        self.assertIn("Ana &lt;Silva&gt;", page)
        self.assertIn("Pode fechar esta janela", page)
        self.assertIn("O agente nunca vê o token", page)


class SchoolYear(unittest.TestCase):
    """`list` shows only the current school year, read from the "26_" that
    starts every course's idnumber on the Lusófona Moodle."""

    def course(self, idnumber, start):
        return {"idnumber": idnumber, "startdate": start}

    def test_year_comes_from_the_idnumber(self):
        self.assertEqual(workshop.school_year(self.course("26_260_7337", 0)), 2026)
        self.assertEqual(workshop.school_year(self.course("25_260_0", 0)), 2025)
        for idnumber in ("", None, "260_7337", "abc"):
            self.assertIsNone(workshop.school_year(self.course(idnumber, 0)))

    def test_current_year_is_the_latest_one_started(self):
        # Next year's courses open months before it begins.
        courses = [self.course("25_260_7337", 100), self.course("26_260_7337", 200),
                   self.course("x", 300)]
        self.assertEqual(workshop.current_year(courses, 150), 2025)
        self.assertEqual(workshop.current_year(courses, 250), 2026)
        self.assertIsNone(workshop.current_year([self.course("x", 0)], 250))

class LoginErrors(unittest.TestCase):

    def test_moodle_refusals_are_explained_in_portuguese(self):
        refusal = MoodleError("Moodle refused the login: Invalid login", "invalidlogin")
        with mock.patch.object(workshop, "fetch_token", side_effect=refusal), \
                mock.patch.object(workshop, "save_config") as save:
            with self.assertRaisesRegex(MoodleError, "palavra-passe errados"):
                workshop._connect("https://moodle.example", "ana", "x", "")
        with mock.patch.object(workshop, "fetch_token", side_effect=OSError("offline")):
            with self.assertRaisesRegex(MoodleError, "Não foi possível contactar"):
                workshop._connect("https://moodle.example", "ana", "x", "")
        save.assert_not_called()


class TextEncoding(unittest.TestCase):
    """Every text file is UTF-8 on every system. Without an explicit
    encoding Python uses the system's: on Windows before Python 3.15 that is
    cp1252, which garbles the accents in files the agents write and fails on
    names outside it."""

    def test_every_text_file_call_names_its_encoding(self):
        import ast
        missing = []
        for path in sorted(Path(SCRIPTS_DIR).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                owner = getattr(getattr(func, "value", None), "id", "")
                keywords = {k.arg for k in call.keywords}
                if name in ("read_text", "write_text"):
                    text = True
                elif name == "open" and owner == "" or name == "fdopen":
                    mode = call.args[1] if len(call.args) > 1 else None
                    text = not (isinstance(mode, ast.Constant) and "b" in mode.value)
                elif name == "run":
                    text = bool(keywords & {"text", "universal_newlines"})
                else:
                    continue
                if text and "encoding" not in keywords:
                    missing.append(f"{path.name}:{call.lineno} {name}()")
        self.assertEqual(missing, [])


class Migration(unittest.TestCase):

    def test_old_claude_folder_is_moved(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base)
        export = fixture.build(base)
        (base / "claude").mkdir()
        (base / "claude" / "1001.json").write_text("{}", encoding="utf-8")
        run(workshop.cmd_prepare, export=str(export))
        self.assertFalse((base / "claude").exists())
        self.assertTrue((base / report.REVIEWS / "1001.json").exists())


class ImageConversion(unittest.TestCase):
    """What happens to photos on a machine without sips (Windows, Linux)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build(self.base)
        # A 4 MB phone photo next to Bruno Costa's diagram.
        (self.base / "files" / "1002_IMG_big.jpg").write_bytes(b"\xff" * 4_000_000)
        data = json.loads(self.export.read_text(encoding="utf-8"))
        sub = next(s for s in data["submissions"] if s["id"] == 1002)
        sub["attachmentfiles"].append({"filename": "IMG_big.jpg", "mimetype": "image/jpeg",
                                       "fileurl": "x", "localpath": "files/1002_IMG_big.jpg"})
        self.export.write_text(json.dumps(data), encoding="utf-8")
        self.calls = 0

    def prepare(self, converters):
        def fake_jpeg(src, dest):
            if not converters:
                return False
            self.calls += 1
            dest.write_bytes(b"small jpeg")
            return True
        with mock.patch.object(workshop, "_converters", return_value=converters), \
                mock.patch.object(workshop, "_to_jpeg", side_effect=fake_jpeg):
            return run(workshop.cmd_prepare, export=str(self.export))

    def test_without_converter_the_teacher_gets_the_exact_command(self):
        out = self.prepare([])
        self.assertIn("IMG_0042.HEIC: não foi possível converter para JPEG "
                      "(não há nenhum conversor de imagens instalado)", out)
        self.assertIn("IMG_big.jpg: 4.0 MB e não foi reduzida", out)
        self.assertIn("-m pip install pillow pillow-heif", out)
        self.assertIn("corra o prepare de novo", out)

    def test_a_new_converter_restages_once(self):
        self.prepare([])
        folder = self.base / "review" / "files" / "1002"
        self.assertTrue((folder / "IMG_big.jpg").exists())
        out = self.prepare(["Pillow"])
        # Converted, under the same name, and small now.
        self.assertEqual((folder / "IMG_big.jpg").read_bytes(), b"small jpeg")
        self.assertNotIn("4.0 MB", out)
        calls = self.calls
        # Nothing new since: no folder is touched, even with an image that
        # no converter can read (the fake HEIC) still there.
        self.prepare(["Pillow"])
        self.assertEqual(self.calls, calls)

    def test_windows_convert_is_not_imagemagick(self):
        which = {"convert": "C:/Windows/System32/convert.exe"}.get
        with mock.patch.object(workshop.os, "name", "nt"), \
                mock.patch.object(workshop.shutil, "which", side_effect=which):
            self.assertIsNone(workshop._imagemagick())
            self.assertTrue(workshop._install_hint().startswith("py -m pip"))


class CommentBonus(unittest.TestCase):
    """The comment bonus is the teacher's choice: undecided, none, or up to N."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build(self.base)
        write_review(self.base, 1001, [3, 1, 2])

    def queue(self):
        out = run(workshop.cmd_prepare, export=str(self.export))
        pending = json.loads((self.base / "review" / "bonus-queue.json").read_text(encoding="utf-8"))["pending"]
        return out, [e["assessmentid"] for e in pending]

    def test_undecided_queues_nothing_and_says_so(self):
        out, pending = self.queue()
        self.assertEqual(pending, [])
        self.assertIn("bónus dos comentários: ainda não escolhido", out)

    def test_none_queues_nothing_and_report_says_no_bonus(self):
        run(workshop.cmd_decide, export=str(self.export), bonus=0, formula_ok=False, missed=None, strictness=None, reference_weight=None)
        out, pending = self.queue()
        self.assertEqual(pending, [])
        self.assertIn("bónus dos comentários: nenhum", out)
        data = json.loads(self.export.read_text(encoding="utf-8"))
        refs = report.load_reference_reviews(self.base / report.REVIEWS, DIMS)
        text = report.render(data, refs, 2, 15, 4, bonus_max=0)
        self.assertIn("sem bónus pelos comentários", text)

    def test_lower_maximum_sends_judgements_above_it_back(self):
        run(workshop.cmd_decide, export=str(self.export), bonus=10, formula_ok=False, missed=None, strictness=None, reference_weight=None)
        (self.base / "bonus").mkdir(exist_ok=True)
        (self.base / "bonus" / "3002.json").write_text(json.dumps(
            {"assessmentid": 3002, "bonus": 7, "reason": "x", "best": "y"}), encoding="utf-8")
        self.assertEqual(self.queue()[1], [3001])
        out = run(workshop.cmd_decide, export=str(self.export), bonus=5, formula_ok=False, missed=None, strictness=None, reference_weight=None)
        self.assertIn("3002.json", out)
        self.assertEqual(self.queue()[1], [3001, 3002])

    def test_old_exports_with_judgements_keep_a_bonus_of_10(self):
        (self.base / "bonus").mkdir(exist_ok=True)
        (self.base / "bonus" / "3002.json").write_text(json.dumps(
            {"assessmentid": 3002, "bonus": 7, "reason": "x", "best": "y"}), encoding="utf-8")
        self.assertEqual(workshop._bonus_max(self.base), 10)


class FinalGradeFormula(unittest.TestCase):
    """The split comes from the workshop's maxima; the teacher confirms it."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.export = fixture.build(self.base)
        for sid, grades in ((1001, [3, 1, 2]), (1002, [3, 2, 10]), (1003, [4, 1, 5])):
            write_review(self.base, sid, grades)

    def decide(self, **kwargs):
        args = {"export": str(self.export), "formula_ok": False, "missed": None,
                "bonus": None, "strictness": None, "reference_weight": None, **kwargs}
        return run(workshop.cmd_decide, **args)

    def stderr_of(self, func, **kwargs):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            run(func, export=str(self.export), strictness=None, reference_weight=None,
                comparison=None, gap=15, out=None, **kwargs)
        return err.getvalue()

    def test_formula_follows_the_workshop_maxima(self):
        out = run(workshop.cmd_formula, export=str(self.export), strictness=None,
                  reference_weight=None, comparison=None)
        self.assertIn("em 100, ou seja 60% submissão e 40% avaliações", out)
        data = json.loads(self.export.read_text(encoding="utf-8"))
        data["settings"].update(grade=80, gradinggrade=20)
        self.export.write_text(json.dumps(data), encoding="utf-8")
        out = run(workshop.cmd_formula, export=str(self.export), strictness=None,
                  reference_weight=None, comparison=None)
        self.assertIn("80% submissão e 20% avaliações", out)
        plan = report.publish_plan(data, report.load_reference_reviews(
            self.base / report.REVIEWS, DIMS), 2, 4)
        self.assertEqual(plan["maxima"], {"submission": 80, "assessment": 20})

    def test_confirmation_goes_stale_when_the_maxima_change(self):
        self.assertIn("ainda não foi confirmada", self.stderr_of(workshop.cmd_report))
        self.decide(formula_ok=True, bonus=0)
        self.assertEqual(self.stderr_of(workshop.cmd_report), "")
        data = json.loads(self.export.read_text(encoding="utf-8"))
        data["settings"].update(grade=50, gradinggrade=50)
        self.export.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("tem agora 50/50", self.stderr_of(workshop.cmd_report))

    def test_knobs_come_from_the_decision_unless_a_flag_tries_another(self):
        self.decide(strictness=1.5)
        args = argparse.Namespace(strictness=None, reference_weight=None)
        self.assertEqual(workshop._knobs(args, self.base), [1.5, 4.0])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            args = argparse.Namespace(strictness=3.0, reference_weight=None)
            self.assertEqual(workshop._knobs(args, self.base), [3.0, 4.0])
        self.assertIn("é diferente do 1.5 que o docente decidiu", err.getvalue())

    def test_review_rule_keeps_the_final_of_who_missed_an_assessment(self):
        data = json.loads(self.export.read_text(encoding="utf-8"))
        refs = report.load_reference_reviews(self.base / report.REVIEWS, DIMS)
        # Diogo Lopes left assessment 3005 undone.
        for rule, zeroed in (("final", True), ("review", False)):
            plan = report.publish_plan(data, refs, 2, 4, missed_rule=rule)
            undone = next(a for a in plan["assessments"] if a["assessmentid"] == 3005)
            self.assertEqual(undone["gradinggradeover"], 0)
            self.assertEqual("nota final" in undone["feedback"], zeroed)


class ConfigRename(unittest.TestCase):
    """The token saved under the old name, deisi-moodle-reviewer, is kept."""

    def test_old_config_is_moved_with_owner_only_permissions(self):
        import moodle
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        old = home / "deisi-moodle-reviewer" / "config.json"
        new = home / "lusofona-moodle-reviewer" / "config.json"
        old.parent.mkdir()
        old.write_text(json.dumps({"token": "abc"}), encoding="utf-8")
        with mock.patch.object(moodle, "CONFIG", new), \
                mock.patch.object(moodle, "OLD_CONFIG", old):
            self.assertEqual(moodle.load_config(), {"token": "abc"})
        self.assertFalse(old.parent.exists())
        self.assertEqual(new.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
