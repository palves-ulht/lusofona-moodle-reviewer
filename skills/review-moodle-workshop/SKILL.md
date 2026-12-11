---
name: review-moodle-workshop
description: Review a peer-assessed Moodle workshop ("Workshop" activity, "avaliação por pares") on the Lusófona Moodle. The agent grades every submission (photos of diagrams or handwritten work, code, PDFs, online text) against the workshop's rubric without seeing the peers' grades, judges the quality of the peers' comments, compares every peer assessment with its own, proposes submission and review grades, and, only when the teacher asks, publishes grades and feedback in Portuguese to Moodle and exports them as CSV. Also guides the first-time Moodle connection (getting a personal token). Use when a teacher asks to review, check, audit, grade or publish a Moodle workshop or its peer assessments ("corrigir o workshop", "rever as avaliações dos alunos", "lançar as notas do workshop no Moodle"), or to connect to Moodle for that ("liga-me ao Moodle", "entrar no Moodle").
---

# Review a Moodle workshop

The teacher names a workshop; you take it from export to published grades,
stopping for the teacher's decisions. Argument, optional: the workshop's
name or part of it, e.g. `TPC teórico 3`. The submission/review split is the workshop's own setting in
Moodle, which the teacher confirms in step 1.

## Ground rules

- **Scripts.** Everything goes through `workshop.py` in the `scripts/` folder
  next to this SKILL.md. Below, `W` stands for
  `python3 "<folder of this SKILL.md>/scripts/workshop.py"` with the real
  absolute path. Python 3.9+, standard library only. On Windows the command
  is `py` instead of `python3`.
- **Working folder.** Data goes to `exports/ws<wid>/` under the current
  directory. It holds student names, numbers and work: personal data. If the
  current directory is a git repository, make sure `exports/` is in its
  `.gitignore` before exporting. Never copy anything from `exports/` elsewhere.
- **You must be able to see images.** Most submissions are photos. If your
  model or tools cannot open an image file, say so and stop: grading a
  diagram you cannot see is guessing.
- **Blind grading.** The submissions are graded without knowing how the
  peers graded them, so that the reference review is independent. The peer
  grades are in `workshop.json`, `publish.json` and `results-*.md`. Every
  grader, regrader and comment judge works from a **fresh context**, never a
  fork or continuation of this conversation, with the prompts in
  `references/prompts.md`, which forbid opening those files. Never write or
  edit files in `reference-reviews/` or `bonus/` yourself; the scripts and the agents
  given those prompts do.
- **Subagents or not.** If you can start subagents with a fresh context, do
  steps 3 to 5 with them, in parallel. If you cannot, see "Without
  subagents" at the end.
- **Writes to Moodle.** Only `W publish` without `--dry-run` writes. Run it
  only when the teacher explicitly asks, one student first.
- **Never ask for the password or the token in the chat.** See step 0.
- Talk to the teacher in the language they use. Everything students read
  (comments, bonus reasons, feedback) is in European Portuguese.
- **Name workshops, not ids.** To the teacher, a workshop is its name: say
  the workshop "TPC teórico 3 - Diagrama da aparelhagem", not "workshop 61",
  even when the teacher gave you the id. Add the course when two workshops
  could be confused. Ids are only for commands and folder names; when you
  give a path such as `exports/ws61/reference/`, it is a path, not a name.
- **Name students, not submissions.** Submission ids mean nothing to the
  teacher and are hard to find in Moodle. Whenever you mention a submission
  to the teacher, use its author's name and student number, from
  `review/students.json` (written by `prepare`, no grades in it). Ids are
  only for the files and for the agents' prompts. Never give
  `students.json` to a grader: graders do not need to know whose work it is.
- **Absent is not 0.** A student who submitted nothing (no file, no text)
  is absent: the report says "ausente", the plan lists them under `absent`
  and the CSVs mark them as absent, nothing is
  published for that submission, and the teacher decides what an absence
  means. An undone assessment of an empty submission costs the reviewer
  nothing.

## 0. Connect to Moodle (once per teacher)

Run `W list`. If it says there is no token or the token is invalid, run
`W login` yourself, following `references/setup.md`: it opens a sign-in page
in the teacher's browser and waits up to 10 minutes, so run it in the
background if you can. Tell the teacher to sign in on that page, never in
the chat.

When `W login` prints "Entrou como ...", your next message to the teacher,
before you run anything else, must say all three of these, not a summary
of them. In Portuguese, with the name and the path `W login` printed
(translate it if the teacher writes in another language):

> Entrou no Moodle como <nome>. O token ficou guardado em `<caminho>`, um
> ficheiro que só a sua conta consegue ler. Eu nunca vejo o token: só os
> scripts o leem desse ficheiro.

Then run `W list` again. Never open, print or copy the config file, and
never put the token in a command.

If the teacher only asked to connect, stop here: tell them who they are
signed in as and how many workshops `W list` found, and that they can now
ask to review one by its name.

## 1. Pick the workshop and check it is ready

`W list` shows the workshops in the teacher's courses of the current school
year; `W list --all` adds those of past years. Use `--all` only when the
teacher asks for a past year's workshop, or names one that `W list` does not
show; when you then find it, say which school year it is from. Show the
teacher only the current year's workshops otherwise. The id to use is the
`wid` column (the instance id), not the `id=` in the Moodle URL (that is the
`cmid`). Find the workshop the teacher named by matching its name (case
and accents ignored). If the teacher gave no name, or it matches none or
more than one, show the workshops by name and course (not by id) and ask
which one. Then:

```bash
W export <wid>
```

It downloads submissions, files (including images pasted into online text),
every peer assessment with its per-criterion grades and comments, and the
students' names and numbers. Do not open `workshop.json` (see "Blind
grading"); the command's output says all you need. Stop and tell the teacher
if it warns that:

- **the assessment phase is still open**: peer assessments may be missing or
  change. Ask them to switch the workshop to the evaluation phase;
- **Moodle has not calculated the grades**: ask them to run "Calculate
  submission grades" and "Calculate assessment grades" in the workshop.

Then export again. Go on regardless only if the teacher explicitly says so.
Only the accumulative grading strategy is supported; `export` says so if the
workshop uses another.

**Confirm how the final grade is computed**, before any grading, because a
change to the workshop's settings means exporting again:

```bash
W formula exports/ws<wid>/workshop.json
```

It explains, from the workshop's settings in Moodle and the decisions
recorded so far, how each grade will be computed: the split (Moodle's
gradebook adds the "Nota máxima do trabalho" and the "Nota máxima da
avaliação", so 60 and 40 make 60%/40%), the submission grade, the
assessment grade, what an undone assessment costs, absences, and the bonus
(decided in step 5). Present it to the teacher in their language as one
question of its own, step 4's format, ending with "Concorda com esta forma de
calcular a nota final?". Then:

- **They agree**: `W decide exports/ws<wid>/workshop.json --formula-ok`.
- **They want another split**: it lives in Moodle, so it is changed there,
  not in the skill. Give them these steps, with their numbers, using the
  names of the Portuguese interface (the English ones, in parentheses, only
  if they use Moodle in English):
  1. Open the workshop and go to **Configurações** (Settings).
  2. Under **Configurações de avaliação** (Grading settings), set **Nota
     máxima do trabalho** (Maximum grade for submission) and **Nota máxima
     da avaliação** (Maximum grade for assessment), e.g. 50 and 50 for
     50%/50%, and click **Guardar alterações e mostrar** (Save and display).
  3. Run "Calculate submission grades" and "Calculate assessment grades"
     again, so Moodle rescales what it stored.
  4. If the course's gradebook weighs the workshop's two grade items itself
     (**Gradebook setup**), that weighting is what the students see in the
     course total: check it there too.

  Then `W export <wid>` again (the reviews already written are kept), re-run
  `W formula` and ask again.
- **They want an undone assessment to cost only its own 0**, instead of the
  whole activity: `W decide ... --missed review` (back with `--missed final`).
- **They find the formula too harsh or too lenient on reviewers, or want the
  peers to weigh more**: `W decide ... --strictness <n>` or
  `--reference-weight <n>` (see "Choosing the knobs" in
  `references/grading.md`).

Re-run `W formula` after any change and ask again until they agree. Every
decision goes in `decisions.json` next to the export, which `report` and
`plan` read, so they always agree with what the teacher confirmed. If the
maxima change after the confirmation, `report` and `plan` warn that it no
longer holds. Run `--formula-ok` only on the teacher's answer to this
question: a split named in their request ("com a divisão 60/40") confirms
the split, not the rest of the formula. When the teacher is not available,
go on with the workshop's settings without `--formula-ok`, and say in your
final message that the formula was not confirmed.

## 2. Reference material and interpretation notes

```bash
W prepare exports/ws<wid>/workshop.json
```

It writes `review/rubric.md` (instructions and every criterion, numbered
from 1), stages each submission under `review/files/<submissionid>/` (photos
as JPEG, zips extracted, code and PDFs copied, online text as
`texto-online.html` with its images beside it) and the queues
`review/queue.json` and `review/bonus-queue.json`.

It names submissions by id; `review/students.json` gives each one's
author. If it reports a submission that **may be unreadable**, tell the
teacher before grading, naming the students. Photos are converted to JPEG
with whatever is available (macOS `sips`, Pillow, ImageMagick); without one,
iPhone photos (HEIC) cannot be opened and large photos are not shrunk, which
is usual on Windows and Linux. When installing a converter would help,
`prepare` prints the exact command for this machine: give it to the teacher
as it is (installing software is their call; run it yourself only if they
ask), then re-run `prepare`, which converts what it could not before. The
teacher can also convert a file themselves and put it in that submission's
folder under `review/files/`, or accept a low-confidence review. An image of
the online text that was not downloaded needs a new export instead.

Read `review/rubric.md`. Then, before any grading, **tell the teacher they
can give the graders reference material**, because many teachers do not know
they can, and it is what makes the reference review match how they teach.
Anything they put in `exports/ws<wid>/reference/` (give them the absolute
path) is read by every grader and comment judge, together with the rubric:

- the exercise statement, a starting diagram or starting code;
- the slides or a cheat sheet of the class, so that the graders use the
  notation and vocabulary the students were taught (e.g. how this course
  writes UML, which Java constructs it has covered);
- a model solution or the expected API of a programming exercise;
- anything else they would show a teaching assistant grading with them.

PDFs, images, text, Markdown and code are read as they are; slides should be
exported to PDF (graders may not open `.pptx` or `.key`). `prepare` reports
how many files are there. Rubrics often grade against such material: if the
instructions or criteria mention some and the folder is empty, say which
criteria depend on it and wait for the teacher. If they go on without it,
tell every grader which criteria cannot be checked. Material added after
grading does not change the reviews already written: say so, and offer to
regrade the criteria it affects (regrade prompt, step 4).

When the teacher is not available to answer, go on with what is there and
mention the folder in your final message.

`exports/ws<wid>/notes.md` holds the teacher's decisions on how to read the
rubric. It is binding for every agent. Create it as soon as there is a first
decision. If the teacher has standing preferences (e.g. "do not run the
code", "case does not matter"), write them there before grading.

## 3. Grade every submission (blind)

**First, calibrate.** Pick 2 or 3 submissions from `pending` in
`review/queue.json` that differ (file type, size, apparent quality) and have
one fresh grader review them with the grading prompt. Settle the
ambiguities it reports with the teacher as in step 4, before anything else
is graded. Each decision taken now saves a regrade of the whole workshop
later. If the teacher would rather skip this, go straight to the batches.

**Then the rest.** Re-run `W prepare` and split `pending` into batches: 5
submissions per grader for photos or short files, 2-3 for sizeable code
projects. Start all the graders in parallel, each with a fresh context and
the grading prompt from `references/prompts.md`, filled in. If the harness
caps how many run at once, start them in rounds until every batch is out.

Each grader ends by listing every file it opened. If any list includes
`workshop.json`, `publish.json`, a `results-*.md` or a file in `bonus/`,
that batch is not blind: have a fresh grader redo it, which overwrites its
reviews.

Re-run `W prepare`: it must report 0 pending. It checks every review it
finds, and a malformed one (wrong number of grades, a grade out of range, an
empty comment, the wrong submission id) goes back into `pending` with the
reason in `invalid`: grade those again.

## 4. Settle the ambiguities

Collect the ambiguities the graders reported. Then compare the batches: the
same situation graded differently by two graders (e.g. the same fault in two
submissions, one deducted and one not) is the most important thing to
surface, because it is unfair between students.

Put the inconsistencies first, then the readings the graders applied
uniformly. Ask the teacher about them **one at a time**: one question per
message, then wait for the answer before the next. A list of ten decisions
in one message gets skimmed, and the answers get mixed up. Each question
looks like this, in the teacher's language:

> **1 of 4. Criterion 2 - a class whose only method is its constructor**
>
> - The rubric asks that every class have "pelo menos um método (abstrato
>   ou não)".
> - Not counted as a method (1 point off per class): Ana Silva (a22501234),
>   Bruno Costa (a22504567), Carla Mendes (a22507890).
> - Accepted as a method: Diogo Lopes (a22502468) and Eva Rocha (a22513579).
> - Recommendation: a constructor does not count. Constructors have their
>   own criterion (7), and a constructor can't be abstract. Under this rule
>   Diogo Lopes and Eva Rocha each lose points.
>
> Do you agree with the recommendation?

That is: what the rubric says, how each submission was actually graded
(the students on each side), a recommendation with its reason and its
consequence, and a yes/no question. The teacher may answer with another
rule; take it as given. After each answer:

1. Add the decision to `notes.md`, phrased as a rule.
2. Find the reviews it affects (read the comments in `reference-reviews/*.json`;
   reading is fine, writing is not).
3. Start a fresh regrader with the regrade prompt from
   `references/prompts.md`, naming the reviews and criteria, and asking it to
   also scan the other reviews for the same situation. It can run while you
   ask the next question.

Re-run `W prepare` after the regrades to check that every review is still
valid.

Low-confidence reviews (unreadable photo, empty or wrong file) are left out
of everyone's review grade and their submission keeps the peers' grade. Ask
the teacher to look at those submissions (name the students). If the
reference review is right, run
`W confirm exports/ws<wid>/workshop.json <student number>`, which makes it
count; otherwise regrade it with the teacher's reading in `notes.md`.

## 5. Judge the comments (bonus)

Peers often leave comments, and good ones are real work: a bonus on the
review score rewards comments that are specific, useful and **correct**
against the submission. Whether to give it, and how much, is the teacher's
choice. Do this after step 4, because the judges check comments against the
reference reviews.

**First, propose it.** Ask the teacher, as one question of its own (step 4's
format, in their language), whether to apply a bonus, recommending this
one:

> **Bónus pela qualidade dos comentários**
>
> Proponho somar à nota de cada avaliação feita por um aluno um bónus de 0
> a 10 pontos (em 100, sem passar de 100) pela qualidade dos comentários
> escritos, verificados contra a submissão:
>
> | Bónus | Comentários |
> |---|---|
> | 0 | vazios, só "bom trabalho", cópia da rubrica, ou maioritariamente errados |
> | 1-4 | pelo menos uma observação específica e correta |
> | 5-7 | várias observações corretas e úteis para o autor |
> | 8-10 | qualidade de professor: aponta os problemas reais e como corrigir |
>
> Afirmações falsas sobre a submissão baixam o bónus. Aplico este bónus,
> prefere outro máximo ou outros níveis, ou nenhum bónus?

Then record the answer:

- this bonus: `W decide exports/ws<wid>/workshop.json --bonus 10`;
- another maximum or other levels: `--bonus` with their maximum, and write
  their levels in `notes.md` as a rule, so the judges follow them;
- no bonus: `--bonus 0`, and skip the rest of this step.

If the teacher is not available, apply the recommendation and say so in
your final message. Until a choice is recorded, `prepare` queues nothing for
the judges and `report` applies no bonus.

**Then judge.** Re-run `W prepare`, split `pending` of
`review/bonus-queue.json` into batches of about 10, keeping the assessments
of one submission together, and start one fresh judge per batch, in
parallel, with the bonus prompt from `references/prompts.md` and the chosen
maximum. Re-run `W prepare` until the bonus queue is empty; an invalid
judgement, or one above a maximum the teacher lowered, goes back into it.

## 6. Report

```bash
W report exports/ws<wid>/workshop.json
```

From here on you see the peer grades, so any further regrade must go to a
fresh context, never be done by you.

It writes `exports/ws<wid>/results-workshop-<name>.md`: per submission each
peer grade next to the reference review's; per reviewer Moodle's review
grade, the bonus and the review grade against the reference; current and
proposed final grades; and per-criterion details with the reference review's
reasoning. How the grades are computed is in `references/grading.md`;
explain it when the teacher asks. A malformed file in `reference-reviews/` or `bonus/`
stops it with the file name: regrade that one.

Tell the teacher, briefly:

- the reviewers with the lowest review grade, with the reason that stands out
  in the details (e.g. "gave 100 to everything", "missed the missing month
  parameter in all three");
- the submissions whose peer mean is furthest from the reference grade;
- if there is a bonus, the best comments and their authors (highest bonus,
  from `bonus/*.json`, field `best`);
- students who left allocated assessments undone, and what it cost them
  (their final is 0, unless the teacher chose `--missed review`);
- any remaining low-confidence review.

Say that the reference review is a reference, not ground truth, and suggest
spot-checking a few rows of the details table against the submissions.

If the teacher finds the grades too harsh or too lenient, the knobs are
`--strictness` (default 2) and `--reference-weight` (default 4). Try a value
with `W report ... --strictness <n>` and show its effect on a few named
students; once the teacher adopts it, record it with `W decide`, so that
`plan` uses it too. The split is changed in Moodle, as in step 1.
Prefer these over changing the rubric's criterion weights (in the workshop's
**Grelha de avaliação**, the assessment form). `--gap` (default
15) only changes which peer grades the report highlights in bold.

## 7. Publish (only on the teacher's request)

1. The workshop must still be in the evaluation phase, with the maxima of
   the export. `publish` refuses otherwise.
2. `W plan exports/ws<wid>/workshop.json` writes `publish.json`: every
   override and the Portuguese feedback text, with the teacher's decisions.
3. `W publish exports/ws<wid>/publish.json --dry-run`. Show the teacher one
   author feedback and one reviewer feedback from `publish.json`.
4. **Offer to publish one student first**, as a question of its own, before
   anything is written: "Quer que publique primeiro só um aluno, para
   verificar no Moodle antes de publicar os restantes? (recomendado)".
   Suggest a student whose grades show most of what the plan does (one who
   assessed others and has feedback on both sides), by name and number.
   - Yes: `W publish ... --only <student number>`, then `W verify ...
     --only <student number>`. Ask the teacher to run "Calculate submission
     grades" and "Calculate assessment grades", check that student's grades
     and feedback in Moodle, and say whether to go on.
   - No: go to the next step, which publishes everyone.
5. On the teacher's go: `W publish exports/ws<wid>/publish.json`, then
   `W verify exports/ws<wid>/publish.json`. Students who skipped assessments
   are planned at 0, which `verify` checks like any other value.
6. The teacher recalculates both grades in the workshop again, and closes it
   when satisfied so the students see grades and feedback.

Re-running `publish` writes the same values again, so it is safe after a
partial failure.

## 8. CSV export

Once `publish.json` exists (published or not), ask the teacher, as a
question of its own: "Quer exportar as notas finais num CSV, de 0 a 20, com
o número, o nome, a nota da submissão, a nota da avaliação e a nota final?".
On yes:

```bash
W csv exports/ws<wid>/publish.json
```

It writes, next to the plan, from exactly what the plan publishes, on a
0-20 scale (`--scale` for another):

- `notas-finais.csv`: `número,nome,nota submissão,nota avaliação,nota
  final`, one row per student, for the teacher (opens in Excel with the
  accents right). The assessment grade is the mean of the student's
  assessment grades, as Moodle aggregates them; the final adds both over the
  workshop's two maxima, as Moodle's gradebook does. An absent student has
  `ausente` as submission and final grade; a skipped submission (no usable
  reference review) leaves both blank, and `csv` names those students.
- `submission-grades.csv` and `review-grades.csv` (`studentId` and one
  grade), for importing elsewhere.

Give the teacher the absolute path of `notas-finais.csv`. If the plan
changes after the CSV was written (a regrade, another decision), run `plan`
and `csv` again.

## Without subagents

Some agents cannot start subagents. Blind grading still holds if this
session never reads the peer grades before the grading is done, and nothing
before step 6 needs them:

- Do steps 3 to 5 yourself, following each prompt in
  `references/prompts.md` as if it were addressed to you, one batch at a
  time. Keep to the files each prompt allows; above all, do not open
  `workshop.json`.
- Regrades before step 6 are fine in this session.
- Once you have run `report` or read `publish.json`, you have seen the peer
  grades. A regrade after that needs a new session: give the teacher the
  regrade prompt, filled in, to paste into a fresh conversation.

Tell the teacher at the start that grading runs one batch at a time and
will be slower.

## When something surprises you

`references/moodle-notes.md` has the Moodle behaviour this relies on and the
traps already hit. Read it before improvising around an error.
