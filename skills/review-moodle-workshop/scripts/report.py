"""Compare peer assessments with the reference review and render the results file.

Everything here is offline: it reads the export written by `workshop.py
export` and the per-submission reference reviews the grading agents wrote
under `reference-reviews/`.

Two grades are computed per student:

- submission grade: Moodle's own, the weighted mean of the peer assessments
  that were filled in, with the reference review added as one more assessment with
  a heavier weight.
- review grade: how close each of the student's assessments is to the
  reference review's,
  criterion by criterion. Moodle's grading grade measures agreement with the
  other reviewers instead, and so rewards whoever sides with a generous
  majority.

For reference, the review grade is also computed with Moodle's own method
("comparison with the best assessment"), with the reference review added to every
submission as one more assessment with a heavier weight. That method squeezes
most reviewers into a narrow band, so a poor reviewer loses little.
"""
import datetime
import html
import json
import re
import statistics
import unicodedata
from pathlib import Path

from moodle import MoodleError, assessment_grade, strip_html, submission_is_empty

# Folder next to workshop.json holding the reference reviews, one
# <submissionid>.json each, written by the grading agents.
REVIEWS = "reference-reviews"

CONFIDENCE = ("high", "medium", "low")
# How the report names them; the files keep the English values.
CONFIDENCE_PT = {"high": "alta", "medium": "média", "low": "baixa"}


# ------------------------------------------------------------------ loading

def _read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise MoodleError(f"{Path(path).name}: JSON inválido ({error})")
    if not isinstance(value, dict):
        raise MoodleError(f"{Path(path).name}: esperava-se um objeto JSON")
    return value


def _id_matches(value, path, key):
    """The id inside a file must be the one in its name: a grader that wrote
    one submission's review under another's name would otherwise grade the
    wrong student silently."""
    try:
        same = int(value.get(key)) == int(Path(path).stem)
    except (TypeError, ValueError):
        same = False
    if not same:
        raise MoodleError(f"{Path(path).name}: {key} tem de ser {Path(path).stem}, "
                          f"não {value.get(key)!r}")


def read_reference_review(path, dims):
    """One review from reference-reviews/, checked: right id, one integer-or-number
    grade within range and one non-empty comment per criterion, a known
    confidence. Raises MoodleError naming the file and the problem."""
    review = _read_json(path)
    where = f"{Path(path).name}:"
    _id_matches(review, path, "submissionid")
    grades, comments = review.get("grades"), review.get("comments")
    if not isinstance(grades, list) or len(grades) != len(dims):
        raise MoodleError(f"{where} esperavam-se {len(dims)} notas (grades)")
    if not isinstance(comments, list) or len(comments) != len(dims):
        raise MoodleError(f"{where} esperavam-se {len(dims)} comentários (comments)")
    for g, c, d in zip(grades, comments, dims):
        if (isinstance(g, bool) or not isinstance(g, (int, float))
                or not 0 <= g <= d["max"]):
            raise MoodleError(f"{where} critério {d['idx'] + 1}: nota {g!r} "
                              f"fora de 0..{d['max']:g}")
        if not isinstance(c, str) or not c.strip():
            raise MoodleError(f"{where} critério {d['idx'] + 1}: comentário vazio")
    if review.get("confidence") not in CONFIDENCE:
        raise MoodleError(f"{where} confidence tem de ser um de {CONFIDENCE}")
    review["grade"] = assessment_grade(grades, dims)
    return review


def load_reference_reviews(folder, dims):
    """{submissionid: review} for every file in reference-reviews/. A malformed file is
    an error rather than a silent skip: it means the grading step went wrong
    and the report would quietly lose that submission.
    """
    return {int(path.stem): read_reference_review(path, dims)
            for path in sorted(Path(folder).glob("*.json"))}


# The comment bonus the skill proposes to the teacher: up to this many
# points out of 100 on a peer assessment's review score, for comments that
# are correct against the submission. The teacher decides the actual
# maximum, 0 for no bonus, and `workshop.py bonus` stores it in BONUS_FILE.
DEFAULT_BONUS_MAX = 10

# What an allocated assessment left undone costs the reviewer, as the
# teacher chooses: "final", the whole activity (submission and review
# grades 0), or "review", only that assessment (0 in the review grade).
MISSED_RULES = ("final", "review")
DEFAULT_MISSED = "final"

# The teacher's decisions, written by `workshop.py decide`, read by every
# command that computes grades, so the report and the plan always agree.
DECISIONS_FILE = "decisions.json"


def maxima(data):
    """The workshop's "Nota máxima do trabalho" and "Nota máxima da avaliação"
    (Maximum grade for submission and for assessment). Moodle's gradebook
    adds the two, so they set the split."""
    settings = data["settings"]
    return float(settings["grade"]), float(settings["gradinggrade"])


def split(data):
    """The share of the final grade, in percent, of the submission and of
    the reviews, as the workshop's maxima make it."""
    maxsub, maxrev = maxima(data)
    total = maxsub + maxrev
    if total <= 0:
        raise MoodleError("as notas máximas do workshop são ambas 0: defina "
                          "a 'Nota máxima do trabalho' e a 'Nota máxima da "
                          "avaliação' em Configurações > Configurações de "
                          "avaliação e exporte de novo")
    return 100 * maxsub / total, 100 * maxrev / total


def formula(data, strictness, reference_weight, comparison, bonus_max, missed_rule):
    """How the final grade will be computed, in plain words, from the
    workshop's settings and the teacher's decisions: what the teacher is
    asked to confirm before any grading."""
    maxsub, maxrev = maxima(data)
    wsub, wrev = split(data)
    if comparison is None:
        level = infer_comparison(data)[0]
        comparison_text = (f"nível {level}, deduzido das notas que o Moodle "
                           f"guardou" if level is not None else
                           f"nível {DEFAULT_COMPARISON}, o valor por omissão do "
                           f"Moodle, até o Moodle calcular as notas")
    else:
        comparison_text = f"nível {comparison:g}"
    bonus = ("ainda por decidir (a skill propõe até 10)" if bonus_max is None
             else f"até {bonus_max} pontos" if bonus_max else "nenhum")
    missed = ("a atividade inteira: 0 na nota final"
              if missed_rule == "final" else
              "só essa avaliação: 0 nela, que conta para a nota da avaliação")
    return "\n".join([
        f"Definições do workshop (Moodle, Configurações > Configurações de "
        f"avaliação): 'Nota máxima do trabalho' {maxsub:g}, 'Nota máxima da "
        f"avaliação' {maxrev:g}, estratégia de avaliação "
        f"{data['settings'].get('strategy', '?')}.",
        f"Nota final na pauta do Moodle: submissão + avaliação, em "
        f"{maxsub + maxrev:g}, ou seja {wsub:g}% submissão e {wrev:g}% avaliações.",
        f"- Nota da submissão (em {maxsub:g}): a média ponderada das "
        f"avaliações dos colegas preenchidas, como o Moodle a calcula, com a "
        f"correção de referência a contar {reference_weight:g} vezes a de um aluno.",
        f"- Nota da avaliação (em {maxrev:g}): a média, sobre as avaliações "
        f"que o aluno fez, de uma pontuação em percentagem: 100 menos "
        f"{strictness:g} x o erro médio ponderado por critério face à correção "
        f"de referência, no mínimo 0, mais o bónus dos comentários, no máximo "
        f"100. O método do próprio Moodle compara cada avaliação com a melhor "
        f"({comparison_text}).",
        f"- Bónus dos comentários: {bonus}.",
        f"- Uma avaliação atribuída e não feita custa {missed} (o Moodle "
        f"ignora-a).",
        "- Um aluno que não submeteu nada está ausente: fica sem nota da "
        "submissão, não com 0.",
        "- As notas são escritas no Moodle como substituições (overrides), em "
        "pontos inteiros.",
    ])


def read_bonus(path, maximum):
    """One judgement from bonus/, checked like read_reference_review()."""
    judgement = _read_json(path)
    where = f"{Path(path).name}:"
    _id_matches(judgement, path, "assessmentid")
    value = judgement.get("bonus")
    if (not isinstance(value, int) or isinstance(value, bool)
            or not 0 <= value <= maximum):
        raise MoodleError(f"{where} o bónus (bonus) tem de ser um número inteiro "
                          f"de 0 a {maximum}")
    if not str(judgement.get("reason") or "").strip():
        raise MoodleError(f"{where} falta a justificação (reason)")
    return judgement


def load_bonus(folder, maximum):
    """{assessmentid: judgement} for every file in bonus/, each one an agent's
    judgement of one peer assessment's comments. Malformed files are errors,
    as in load_reference_reviews().
    """
    return {int(path.stem): read_bonus(path, maximum)
            for path in sorted(Path(folder).glob("*.json"))}


# -------------------------------------------------------------- computation

def review_quality(given, reference, dims, strictness):
    """0-100 score of one assessment against the reference review.

    The error is the weighted mean, over the criteria, of the absolute
    difference as a fraction of that criterion's maximum, weighted like the
    grade itself. strictness scales it: at 2, an assessment that is off by
    half the scale on every criterion scores 0.
    """
    total = sum(d["weight"] for d in dims)
    error = sum(d["weight"] * abs(g - r) / d["max"]
                for g, r, d in zip(given, reference, dims)) / total
    return max(0.0, 100 * (1 - strictness * error)), error


COMPARISON_LEVELS = (1, 3, 5, 7, 9)
DEFAULT_COMPARISON = 5   # Moodle's default for workshopeval_best


def best_grading_grades(assessments, dims, comparison):
    """Grading grades, 0-100, of the assessments of one submission, as
    workshopeval_best::process_assessments() computes them in Moodle 4.5.

    assessments: {key: (weight, [raw grade per criterion])}. Every grade is
    normalised to 0-100, the weighted mean assessment is found, the
    assessment closest to it is "the best", and each assessment scores 100
    minus its distance to the best. comparison is the workshop's "comparison
    of assessments" level, 1 (very strict) to 9 (very lax).
    """
    norm = {k: (w, [100 * g / d["max"] for g, d in zip(grades, dims)])
            for k, (w, grades) in assessments.items()}
    total = sum(w for w, _ in norm.values())
    if not norm or total == 0:
        return {}
    average = [sum(w * g[i] for w, g in norm.values()) / total
               for i in range(len(dims))]

    # Weighted incremental variance per criterion, as in weighted_variance().
    variance = []
    for i in range(len(dims)):
        n = s = sumweight = mean = 0
        for w, g in norm.values():
            if w == 0:
                continue
            if n == 0:
                n, mean, s, sumweight = 1, g[i], 0, w
            else:
                n += 1
                temp = w + sumweight
                q = g[i] - mean
                r = q * w / temp
                s += sumweight * q * r
                mean += r
                sumweight = temp
        variance.append(s / sumweight if sumweight > 0 and n > 1 else 0)

    def distance(a, ref):
        dist = n = 0
        for x, y, var, d in zip(a, ref, variance, dims):
            n += d["weight"]
            if x != y:
                dist += (abs(x - y) * (x - y) ** 2
                         / (comparison * max(var, 0.01)) * d["weight"])
        return round(dist / n, 4) if n else None

    first = {k: distance(g, average) for k, (_, g) in norm.items()}
    best = [k for k, v in first.items() if v == min(first.values())]
    distances = {}
    for b in best:
        for k, (_, g) in norm.items():
            dist = distance(g, norm[b][1])
            if dist is not None and (k not in distances or dist < distances[k]):
                distances[k] = dist
    return {k: min(100.0, max(0.0, 100 - dist)) for k, dist in distances.items()}


def _peer_batch(sub):
    return {a["id"]: (float(a["weight"]), a["dimensiongrades"])
            for a in sub["assessments"]
            if a["grade"] is not None
            and None not in (a.get("dimensiongrades") or [None])}


def infer_comparison(data):
    """The workshop's comparison level, found by replaying Moodle's
    calculation at every level and keeping the one that reproduces the
    grading grades Moodle stored. The web services do not expose it.
    Returns (level, matched, total); level is None when nothing is stored.
    """
    dims = data["dimensions"]
    stored = {a["id"]: float(a["gradinggrade"])
              for s in data["submissions"] for a in s["assessments"]
              if a.get("gradinggrade") is not None}
    if not stored:
        return None, 0, 0
    best = None
    for level in COMPARISON_LEVELS:
        matched = 0
        for sub in data["submissions"]:
            for k, g in best_grading_grades(_peer_batch(sub), dims, level).items():
                if k in stored and abs(g - stored[k]) < 0.01:
                    matched += 1
        if best is None or matched > best[1]:
            best = (level, matched, len(stored))
    return best


def analyse(data, references, strictness, reference_weight, comparison, bonus=None):
    bonus = bonus or {}
    dims = data["dimensions"]
    me = data["me"]
    students = {}   # userid -> row of the final table

    def student(user, userid):
        user = user or {}
        return students.setdefault(userid, {
            "userid": userid,
            "name": user.get("fullname") or f"utilizador {userid}",
            "number": user.get("idnumber") or "",
            "submission": None, "combined_submission": None, "reviews": [],
            # Until a submission with content turns up: someone who only
            # appears as a reviewer submitted nothing.
            "absent": True})

    submissions = []
    for sub in data["submissions"]:
        author = student(sub.get("author"), sub["authorid"])
        author["submission"] = sub
        absent = submission_is_empty(sub)
        author["absent"] = absent
        # An empty submission is never graded, whatever the peers gave it.
        ref = None if absent else references.get(sub["id"])
        usable = ref is not None and ref["confidence"] != "low"
        batch = _peer_batch(sub)
        if usable:
            batch["reference"] = (float(reference_weight), ref["grades"])
        combined = best_grading_grades(batch, dims, comparison)
        # Moodle's submission grade is the weighted mean of the assessment
        # grades; the reference review joins it with its own weight.
        weighted = [(float(a["weight"]), a["grade"]) for a in sub["assessments"]
                    if a["id"] in batch]
        if usable:
            weighted.append((float(reference_weight), ref["grade"]))
        total = sum(w for w, _ in weighted)
        author["combined_submission"] = (
            sum(w * g for w, g in weighted) / total if total and not absent else None)
        rows = []
        for a in sub["assessments"]:
            filled = (a["grade"] is not None
                      and None not in (a.get("dimensiongrades") or [None]))
            row = {"assessment": a, "filled": filled, "quality": None,
                   "error": None, "gap": None, "teacher": a["reviewerid"] == me,
                   "combined": combined.get(a["id"]), "bonus": None,
                   "score": None}
            if filled and ref is not None:
                row["gap"] = a["grade"] - ref["grade"]
                row["quality"], row["error"] = review_quality(
                    a["dimensiongrades"], ref["grades"], dims, strictness)
            if filled and usable:
                # The score is the agreement with the reference plus the bonus for
                # comments, capped at 100.
                row["bonus"] = bonus.get(a["id"])
                extra = row["bonus"]["bonus"] if row["bonus"] else 0
                row["score"] = min(100.0, row["quality"] + extra)
            rows.append(row)
            if row["teacher"]:
                continue
            # An allocated assessment never filled in counts as 0: it was
            # part of the student's work in this activity.
            reviewer = student(a.get("reviewer"), a["reviewerid"])
            if absent and not filled:
                # There was nothing to assess: not doing it costs nothing.
                continue
            if not filled:
                score, combined_score = 0.0, 0.0
            else:
                score = row["score"]
                combined_score = row["combined"]
            reviewer["reviews"].append({"row": row, "sub": sub, "score": score,
                                        "combined": combined_score})
        submissions.append({"sub": sub, "author": author, "reference": ref,
                            "rows": rows, "absent": absent})

    for s in students.values():
        scored = [r["score"] for r in s["reviews"] if r["score"] is not None]
        s["review_grade"] = statistics.mean(scored) if scored else None
        combined = [r["combined"] for r in s["reviews"] if r["combined"] is not None]
        s["combined_grade"] = statistics.mean(combined) if combined else None
        gaps = [abs(r["row"]["gap"]) for r in s["reviews"]
                if r["row"]["gap"] is not None]
        s["mean_gap"] = statistics.mean(gaps) if gaps else None
    return submissions, students


def moodle_final(data):
    """{userid: (submission grade, grading grade)} as Moodle currently has
    them, both already scaled to the workshop's maxima (e.g. 80 and 20)."""
    out = {}
    for row in data["report"]["grades"]:
        sub = row.get("submissiongradeover")
        if sub is None:
            sub = row.get("submissiongrade")
        out[row["userid"]] = (sub, row.get("gradinggrade"))
    return out


# ---------------------------------------------------------------- rendering

def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _num(value, digits=0):
    return "-" if value is None else f"{value:.{digits}f}"


def render(data, references, strictness, gap, reference_weight, comparison=None,
           bonus=None, bonus_max=0, missed_rule=DEFAULT_MISSED):
    level, matched, stored = infer_comparison(data)
    bonus_text = (f"mais um bónus de até {bonus_max} por avaliação para "
                  f"comentários considerados específicos, úteis e corretos face "
                  f"à submissão, no máximo 100" if bonus_max else
                  "sem bónus pelos comentários (o docente não quis bónus)")
    if comparison is not None:
        comparison_note = f"nível de comparação {comparison:g}, indicado"
    elif level is not None:
        comparison = level
        comparison_note = (f"nível de comparação {level}, deduzido: reproduz "
                           f"{matched} das {stored} notas das avaliações que o "
                           f"Moodle guardou")
    else:
        comparison = DEFAULT_COMPARISON
        comparison_note = (f"nível de comparação {comparison}, o valor por "
                           f"omissão do Moodle: o Moodle ainda não tem notas das "
                           f"avaliações de onde o deduzir")
    submissions, students = analyse(data, references, strictness, reference_weight,
                                    comparison, bonus)
    dims = data["dimensions"]
    settings = data["settings"]
    current = moodle_final(data)
    wsub, wrev = split(data)
    maxsub, maxrev = maxima(data)
    today = datetime.date.today().isoformat()
    graded = sum(1 for s in submissions if s["reference"])
    low = [s for s in submissions if s["reference"] and s["reference"]["confidence"] == "low"]
    absent = [s for s in students.values() if s["absent"] and s["userid"] != data["me"]]

    out = [f"# {data['name']}", "",
           f"{data['course']} · workshop {data['workshopid']} · {today}", "",
           "Avaliações dos colegas comparadas com uma correção de referência "
           "independente, feita por um agente de IA que corrigiu cada submissão "
           "segundo a rubrica sem ver as avaliações dos colegas.", "",
           f"- {len(submissions)} submissões, {graded} com correção de referência"
           + (f", {len(low)} com confiança baixa (fora das notas das avaliações)" if low else "")
           + (f"; {len(absent)} aluno(s) ausente(s) (não submeteram nada)" if absent else ""),
           f"- Nota dos colegas a **negrito**: a {gap:g} ou mais pontos da referência.",
           f"- Nota da submissão (Moodle + referência): a média ponderada das "
           f"avaliações dos colegas preenchidas, como o Moodle a calcula, com a "
           f"correção de referência a contar {reference_weight:g} vezes a de um aluno.",
           f"- Nota da avaliação (referência): 100 menos {strictness:g} x o erro "
           f"médio ponderado por critério face à referência, no mínimo 0, "
           f"{bonus_text}. Quando a correção de referência de todas as submissões "
           f"que o aluno avaliou tem confiança baixa, usa-se a nota Moodle + "
           f"referência (`*`).",
           f"- Nota da avaliação (Moodle + referência), para comparação: o método "
           f"do próprio Moodle, comparação com a melhor avaliação, recalculado "
           f"com a correção de referência acrescentada a cada submissão como mais "
           f"uma avaliação, a contar {reference_weight:g} vezes a de um aluno "
           f"({comparison_note}). As correções de referência com confiança baixa "
           f"ficam de fora.",
           "- Em ambas, uma avaliação atribuída e nunca preenchida conta 0, "
           "exceto se a submissão estava vazia. O Moodle, pelo contrário, ignora-a.",
           "- Ausente: o aluno não submeteu nada (nenhum ficheiro, nenhum texto). "
           "Uma ausência não é um 0: as notas da submissão e final ficam para o "
           "docente decidir.",
           f"- Nota final atual: o Moodle tal como está, em {maxsub + maxrev:g}: "
           f"até {maxsub:g} pela submissão e {maxrev:g} pela avaliação (a nota "
           f"da avaliação do próprio Moodle), a 'Nota máxima do trabalho' e a "
           f"'Nota máxima da avaliação' do workshop. `-`: o aluno não está no "
           f"relatório de notas do Moodle (por exemplo, inscrição suspensa).",
           f"- Nota final proposta, em 100: {wsub:g}% nota da submissão (Moodle "
           f"+ referência) + {wrev:g}% nota da avaliação (referência). "
           + ("Um aluno que deixou por fazer alguma das avaliações que lhe foram "
              "atribuídas fica com 0" if missed_rule == "final" else
              "Uma avaliação por fazer custa apenas o seu próprio 0 na nota da avaliação")
           + "; um aluno ausente fica sem nota.", ""]

    # Submissions
    out += ["## Submissões", "",
            "| Aluno | Número | Avaliações dos colegas | Média dos colegas | Referência | Dif. "
            "| Moodle + referência |",
            "|---|---|---|---:|---:|---:|---:|"]
    for s in sorted(submissions, key=lambda s: s["author"]["name"]):
        parts = []
        for row in s["rows"]:
            a = row["assessment"]
            name = (a.get("reviewer") or {}).get("fullname") or f"utilizador {a['reviewerid']}"
            if row["teacher"]:
                name += " (docente)"
            if not row["filled"]:
                parts.append(f"{name}: por fazer")
                continue
            grade = f"{a['grade']:.0f}"
            if row["gap"] is not None and abs(row["gap"]) >= gap:
                grade = f"**{grade}**"
            parts.append(f"{name}: {grade}")
        peer = s["sub"].get("grade")
        ref = s["reference"]
        if s["absent"]:
            out.append(f"| {_cell(s['author']['name'])} | {_cell(s['author']['number'])} "
                       f"| {_cell(' · '.join(parts) or 'nenhuma')} | {_num(peer)} "
                       f"| ausente | - | ausente |")
            continue
        reference_cell = "-" if ref is None else f"{ref['grade']:.0f}"
        if ref is not None and ref["confidence"] != "high":
            reference_cell += f" ({CONFIDENCE_PT[ref['confidence']]})"
        diff = None if ref is None or peer is None else peer - ref["grade"]
        out.append(f"| {_cell(s['author']['name'])} | {_cell(s['author']['number'])} "
                   f"| {_cell(' · '.join(parts) or 'nenhuma')} | {_num(peer)} "
                   f"| {reference_cell} | {_num(diff) if diff is None else f'{diff:+.0f}'} "
                   f"| {_num(s['author']['combined_submission'])} |")

    # Reviewers
    out += ["", "## Avaliadores", "",
            "Desvio médio: a distância média, em pontos de 100, entre as "
            "avaliações do aluno e a referência. Bónus: o bónus pelos comentários "
            "de cada uma das suas avaliações, já incluído na nota da avaliação "
            "(referência).", "",
            "| Aluno | Número | Feitas | Desvio médio | Nota da avaliação (Moodle) "
            "| Nota da avaliação (Moodle + referência) | Bónus | Nota da avaliação (referência) |",
            "|---|---|---:|---:|---:|---:|---|---:|"]
    reviewers = [s for s in students.values() if s["reviews"]]
    for s in sorted(reviewers, key=lambda s: (s["review_grade"] is None,
                                              s["review_grade"] or 0)):
        done = sum(1 for r in s["reviews"] if r["row"]["filled"])
        moodle = current.get(s["userid"], (None, None))[1]
        moodle_pct = None if moodle is None or not maxrev else 100 * moodle / maxrev
        given = [r["row"]["bonus"]["bonus"] for r in s["reviews"]
                 if r["row"]["bonus"]]
        bonus_cell = " · ".join(f"+{b}" for b in given) if any(given) else "-"
        out.append(f"| {_cell(s['name'])} | {_cell(s['number'])} "
                   f"| {done}/{len(s['reviews'])} | {_num(s['mean_gap'])} "
                   f"| {_num(moodle_pct)} | {_num(s['combined_grade'])} "
                   f"| {bonus_cell} | {_num(s['review_grade'])} |")

    # Final grades
    out += ["", "## Notas finais", "",
            f"| Aluno | Número | Submissão (Moodle) | Submissão (Moodle + referência) "
            f"| Avaliação (Moodle) | Avaliação (referência) "
            f"| Nota final atual ({maxsub:g}/{maxrev:g}) | Nota final proposta ({wsub:g}/{wrev:g}) "
            f"| Diferença |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for s in sorted(students.values(), key=lambda s: s["name"]):
        if s["userid"] == data["me"]:
            continue
        sub_pct = (s["submission"] or {}).get("grade")
        listed = s["userid"] in current
        msub, mrev = current.get(s["userid"], (None, None))
        # Moodle's grades report leaves out users it does not list as active
        # participants, e.g. a suspended enrolment: there is no current final.
        now = (msub or 0) + (mrev or 0) if listed else None
        mrev_pct = None if mrev is None or not maxrev else 100 * mrev / maxrev
        review = s["review_grade"]
        review_cell = _num(review)
        if review is None and s["reviews"]:
            # No submission they assessed could be read reliably.
            review = s["combined_grade"]
            review_cell = f"{_num(review)}*"
        sub_combined = s["combined_submission"]
        proposed = (wsub * (sub_combined or 0) + wrev * (review or 0)) / 100
        proposed_cell = f"{proposed:.0f}"
        missed = sum(1 for r in s["reviews"] if not r["row"]["filled"])
        if s["absent"]:
            # Nothing submitted: an absence, which the teacher decides on.
            out.append(f"| {_cell(s['name'])} | {_cell(s['number'])} | {_num(sub_pct)} "
                       f"| ausente | {_num(mrev_pct)} | {review_cell} | {_num(now)} "
                       f"| ausente | - |")
            continue
        if missed and missed_rule == "final":
            # Reviewing every allocated submission is part of the activity:
            # leaving any of them undone forfeits the whole grade.
            proposed = 0.0
            proposed_cell = f"0 (não fez {missed}/{len(s['reviews'])})"
        out.append(f"| {_cell(s['name'])} | {_cell(s['number'])} | {_num(sub_pct)} "
                   f"| {_num(sub_combined)} "
                   f"| {_num(mrev_pct)} | {review_cell} | {_num(now)} "
                   f"| {proposed_cell} | {'-' if now is None else f'{proposed - now:+.0f}'} |")

    # Details
    out += ["", "## Detalhe por submissão", "",
            "Notas por critério. O comentário da correção de referência explica "
            "cada desconto.", ""]
    for s in sorted(submissions, key=lambda s: s["author"]["name"]):
        sub, ref = s["sub"], s["reference"]
        out += [f"### {s['author']['name']} ({s['author']['number']}) - submissão {sub['id']}", ""]
        files = ", ".join(f["filename"] for f in sub.get("attachmentfiles") or []) or "sem anexo"
        out.append(f"Ficheiro: {files}")
        if s["absent"]:
            out += ["", "Ausente: não foi submetido nada.", ""]
            continue
        if ref is None:
            out += ["", "Sem correção de referência.", ""]
            continue
        out += [f"Correção de referência: {ref['grade']:.0f} (confiança "
                f"{CONFIDENCE_PT[ref['confidence']]}). "
                f"{ref.get('summary', '')}".rstrip(), ""]
        filled = [r for r in s["rows"] if r["filled"]]
        heads = [(r["assessment"].get("reviewer") or {}).get("fullname")
                 or f"utilizador {r['assessment']['reviewerid']}" for r in filled]
        out.append("| Critério | Máx. | Referência | " + " | ".join(map(_cell, heads))
                   + " | Justificação da referência |")
        out.append("|---|---:|---:|" + "---:|" * len(heads) + "---|")
        for d in dims:
            i = d["idx"]
            cells = []
            for r in filled:
                g = r["assessment"]["dimensiongrades"][i]
                cell = f"{g:g}"
                if abs(g - ref["grades"][i]) > d["max"] / 2:
                    cell = f"**{cell}**"
                cells.append(cell)
            out.append(f"| {i + 1}. {_cell(d['description'][:50])}... | {d['max']:g} "
                       f"| {ref['grades'][i]:g} | " + " | ".join(cells)
                       + f" | {_cell(ref['comments'][i])} |")
        totals = " | ".join(f"{r['assessment']['grade']:.0f}" for r in filled)
        out += [f"| **Total** | 100 | **{ref['grade']:.0f}** | {totals} | |", ""]
        rewarded = [(name, r["bonus"]) for name, r in zip(heads, filled)
                    if r["bonus"] and r["bonus"]["bonus"]]
        if rewarded:
            out += ["Bónus pelos comentários:", ""]
            out += [f"- {name}: +{b['bonus']}. {b['reason']}" for name, b in rewarded]
            out.append("")

    return "\n".join(out) + "\n"


# ------------------------------------------------------------- publishing

# How the feedback names the reference review. Students read this.
REFERENCE = "avaliação de referência"


def _pts(pct, maximum):
    """A 0-100 grade as whole points out of maximum: the override
    parameters are PARAM_ALPHANUMEXT, so Moodle rejects decimals."""
    return round(pct * maximum / 100)


def _criteria_list(items):
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def _reviewer_feedback(row, ref, dims, missed, forfeits=True):
    a = row["assessment"]
    if not row["filled"]:
        return ("<p>Não fizeste esta avaliação. Todas as avaliações atribuídas "
                "são obrigatórias: ficas com 0 nesta avaliação"
                + (" e 0 na nota final da atividade" if forfeits else "")
                + ".</p>")
    out = [f"<p>Comparámos a tua avaliação desta submissão com a {REFERENCE}.</p>",
           f"<p>Nota que deste: {a['grade']:.0f}/100. Nota da {REFERENCE}: "
           f"{ref['grade']:.0f}/100. Classificação da tua avaliação: "
           f"{row['score']:.0f}/100.</p>"]
    bonus = row["bonus"]
    if bonus and bonus["bonus"]:
        out.append(f"<p>Esta classificação inclui um bónus de {bonus['bonus']} "
                   f"pontos pela qualidade dos teus comentários (sem o bónus "
                   f"seria {row['quality']:.0f}/100): "
                   f"{html.escape(bonus['reason'], quote=False)}</p>")
    off = []
    for d in dims:
        i = d["idx"]
        given, expected = a["dimensiongrades"][i], ref["grades"][i]
        if given != expected:
            off.append(f"<b>Critério {i + 1}</b> (máx. {d['max']:g}): deste "
                       f"{given:g}, a {REFERENCE} dá {expected:g}. "
                       f"{html.escape(ref['comments'][i], quote=False)}")
    if off:
        out += [f"<p>Critérios em que te afastaste da {REFERENCE}:</p>",
                _criteria_list(off)]
    else:
        out.append(f"<p>As tuas notas coincidem com a {REFERENCE} em todos "
                   f"os critérios.</p>")
    if missed:
        out.append(f"<p><b>Nota final 0:</b> não fizeste {missed} das "
                   f"avaliações que te foram atribuídas, e todas são "
                   f"obrigatórias.</p>")
    return "".join(out)


def _author_feedback(ref, dims, grade, reference_weight, missed, allocated):
    out = []
    if missed:
        out.append(f"<p><b>Nota final 0:</b> não fizeste {missed} das "
                   f"{allocated} avaliações que te foram atribuídas, e todas "
                   f"são obrigatórias. Sem essa regra, a tua submissão teria "
                   f"{grade:.0f}/100.</p>")
    else:
        out.append(f"<p>Nota da submissão: {grade:.0f}/100, a média ponderada "
                   f"das avaliações dos colegas e da {REFERENCE}, que conta "
                   f"{reference_weight:g} vezes.</p>")
    out.append(f"<p>Comentários da {REFERENCE} ({ref['grade']:.0f}/100):</p>")
    out.append(_criteria_list(
        f"<b>Critério {d['idx'] + 1}</b> ({ref['grades'][d['idx']]:g}/{d['max']:g}): "
        f"{html.escape(ref['comments'][d['idx']], quote=False)}" for d in dims))
    return "".join(out)


def publish_plan(data, references, strictness, reference_weight, comparison=None,
                 bonus=None, missed_rule=DEFAULT_MISSED):
    """Every override and feedback text to write to Moodle, as one reviewable
    document. Grades are in whole points out of the workshop's maxima,
    which it must still have when the plan is published.
    """
    if comparison is None:
        comparison = infer_comparison(data)[0] or DEFAULT_COMPARISON
    submissions, students = analyse(data, references, strictness, reference_weight,
                                    comparison, bonus)
    dims = data["dimensions"]
    maxsub, maxrev = maxima(data)
    forfeits = missed_rule == "final"

    def missed(userid):
        """Undone assessments that zero the whole activity, and how many
        were allocated. Under the "review" rule none zero the activity."""
        s = students.get(userid)
        if not s:
            return 0, 0
        undone = sum(1 for r in s["reviews"] if not r["row"]["filled"])
        return (undone if forfeits else 0), len(s["reviews"])

    plan = {"workshopid": data["workshopid"], "cmid": data["cmid"],
            "name": data["name"], "maxima": {"submission": maxsub,
                                            "assessment": maxrev},
            "submissions": [], "assessments": [], "skipped": [], "absent": []}
    for s in submissions:
        sub, ref, author = s["sub"], s["reference"], s["author"]
        if s["absent"]:
            # Nothing submitted: no override, so Moodle keeps no grade from
            # this plan, and the teacher records the absence.
            plan["absent"].append({"submissionid": sub["id"],
                                   "author": author["name"],
                                   "authorid": author["userid"],
                                   "number": author["number"]})
            continue
        if ref is None or ref["confidence"] == "low":
            plan["skipped"].append({"submissionid": sub["id"],
                                    "author": author["name"],
                                    "authorid": author["userid"],
                                    "number": author["number"],
                                    "reason": "sem correção de referência utilizável"})
            continue
        n_missed, allocated = missed(author["userid"])
        grade = author["combined_submission"]
        plan["submissions"].append({
            "submissionid": sub["id"], "author": author["name"],
            "authorid": author["userid"], "number": author["number"],
            "grade": grade,
            "gradeover": 0 if n_missed else _pts(grade, maxsub),
            "feedback": _author_feedback(ref, dims, grade, reference_weight,
                                         n_missed, allocated)})
        for row in s["rows"]:
            if row["teacher"]:
                continue
            a = row["assessment"]
            reviewer = students[a["reviewerid"]]
            n_missed, _ = missed(a["reviewerid"])
            score = row["score"] if row["filled"] else 0.0
            plan["assessments"].append({
                "assessmentid": a["id"], "submissionid": sub["id"],
                "reviewer": reviewer["name"], "reviewerid": reviewer["userid"],
                "number": reviewer["number"], "weight": int(a["weight"]),
                "grade": a["grade"], "score": score,
                "bonus": row["bonus"]["bonus"] if row["bonus"] else 0,
                "gradinggradeover": 0 if n_missed else _pts(score, maxrev),
                "feedback": _reviewer_feedback(row, ref, dims, n_missed, forfeits)})
    # Students with no submission record at all, who only appear as
    # reviewers, are absent too.
    for s in students.values():
        if s["absent"] and s["submission"] is None and s["userid"] != data["me"]:
            plan["absent"].append({"submissionid": None, "author": s["name"],
                                   "authorid": s["userid"], "number": s["number"]})
    return plan
