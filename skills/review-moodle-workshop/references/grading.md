# How the grades are computed

All of this is in `scripts/report.py`. Percentages are 0-100; the publish
plan converts them to points out of the workshop's maxima.

## Submission grade

The weighted mean of the peer assessments that were filled in, as Moodle
computes it, with the reference review added as one more assessment weighing
**4x** a student's (`--reference-weight`). Each assessment's grade is Moodle's
accumulative grade: every criterion normalised to its maximum, then the
weighted mean with the rubric's criterion weights. With one peer missing, two
students plus the reference decide it; the reference's weight keeps one generous or harsh
classmate from setting the grade alone.

## Review grade

How close each of the student's assessments is to the reference review, criterion by
criterion:

- error = the weighted mean, over the criteria (rubric weights), of
  |peer grade - reference grade| / criterion maximum;
- score = 100 - **2** x error x 100 (`--strictness`), floored at 0. At 2, an
  assessment off by half the scale on every criterion scores 0;
- plus the **comment bonus**, if the teacher chose one (the skill proposes
  0-10; `workshop.py bonus --max` records the maximum, 0 for none), capped
  at 100.

A student's review grade is the mean over the assessments allocated to them.

Moodle's own review grade ("comparison with the best assessment") rewards
agreeing with the other peers, so a reviewer who sides with a generous
majority scores near 100 even when everyone missed the same faults. The
report shows it next to the reference review grade for comparison,
recomputed with the reference review added to every submission. The workshop's "comparison of assessments"
level is not exposed by Moodle's web services; the report infers it by
replaying Moodle's calculation at every level (`--comparison` overrides).

## Rules

- **Every allocated assessment is mandatory.** One left undone counts 0 in the
  review grade, and by default the student's final is 0 (submission and
  review overrides are both 0). The teacher can choose instead that it costs
  only that 0 in the review grade (`workshop.py decide --missed review`). The
  exception is an assessment of an empty submission: there was nothing to
  assess, so leaving it undone costs nothing.
- **Absent is not 0.** A student who submitted nothing (no file, no online
  text) is absent. The report shows "ausente" for their submission and final
  grades, the plan writes no submission override for them (their review
  overrides are published as usual), and the submission CSV says `absent`.
  What an absence means for the student's grade is the teacher's decision.
- **Low-confidence reference reviews are left out**: that submission's grade
  comes from the peers alone, and its assessments do not count toward anyone's
  review grade. `workshop.py confirm` brings a review back in once the teacher
  has checked it.
- **Final grade**: Moodle's gradebook adds the submission grade, out of the
  workshop's "Nota máxima do trabalho" (Maximum grade for submission), and
  the assessment grade, out of its "Nota máxima da avaliação" (Maximum grade
  for assessment), both under Configurações > Configurações de avaliação. So the maxima set the split: 60 and 40
  make 60% submission, 40% reviews. The split is changed in the workshop's
  settings in Moodle, never in the skill; `workshop.py formula` explains it
  and the teacher confirms it before grading.
- **Decisions** (formula confirmed, bonus, undone assessments, strictness,
  reference weight) are kept in `decisions.json` next to the export, written
  by `workshop.py decide` and read by `report` and `plan`. A flag given to
  `report` tries another value without recording it.

## Choosing the knobs

- Too harsh on reviewers who agreed with a generous majority: lower
  `--strictness` (1.5 or 1). It raises every reviewer and keeps their order.
- Peers should weigh more in the submission grade: lower `--reference-weight`.
- Changing the rubric's own criterion weights (in the workshop's **Grelha de
  avaliação**, the assessment form) changes both the submission
  grades and the review grades; avoid it after the peers have graded.
