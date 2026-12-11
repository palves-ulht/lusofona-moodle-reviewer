# Lusófona Moodle reviewer

An agent skill for Lusófona teachers, of any department, who use **Moodle
workshops** (the "Workshop" activity, with peer assessment) on the Lusófona
Moodle. It works with Claude Code, Codex, GitHub Copilot, Gemini CLI and any
other agent that reads [Agent Skills](https://agentskills.io).

| Skill | What it does |
|---|---|
| `review-moodle-workshop` | The agent grades every submission against the workshop's rubric without seeing the peers' grades (photos of diagrams or handwritten work, code, PDFs, online text), judges the quality of each peer's comments, compares every peer assessment with its own, and proposes submission and review grades. On your request, it publishes the grades and feedback in Portuguese to Moodle and exports them as CSV. |

It stops for your decisions: how to read ambiguous criteria (asked one at a
time, naming the students affected), which settings to use, and before
anything is written to Moodle. Nothing is published until you ask, and it
publishes one student first for you to check.

## Install

Pick one route per agent. The plugin routes update themselves; the others
copy the files, and you update them by running the command again.

<details>
<summary><strong>Claude Code</strong></summary>

```bash
claude plugin marketplace add palves-ulht/lusofona-moodle-reviewer
claude plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

Or, inside a session, `/plugin marketplace add palves-ulht/lusofona-moodle-reviewer`
and `/plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer`.
`/plugin update lusofona-moodle-reviewer` picks up later versions.

</details>

<details>
<summary><strong>Codex</strong></summary>

```bash
codex plugin marketplace add palves-ulht/lusofona-moodle-reviewer
codex plugin add lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

Updates itself at startup.

</details>

<details>
<summary><strong>GitHub Copilot</strong> (CLI and VS Code)</summary>

```bash
copilot plugin marketplace add palves-ulht/lusofona-moodle-reviewer
copilot plugin install lusofona-moodle-reviewer@lusofona-moodle-reviewer
```

In VS Code, run **Chat: Install Plugin From Source** and enter
`https://github.com/palves-ulht/lusofona-moodle-reviewer`.

</details>

<details>
<summary><strong>Gemini CLI</strong> (manual updates)</summary>

```bash
gemini skills install https://github.com/palves-ulht/lusofona-moodle-reviewer.git --path skills/review-moodle-workshop
```

Run it again to update.

</details>

<details>
<summary><strong>Any other agent</strong> (Cursor, OpenCode, Windsurf, ...; manual updates)</summary>

```bash
npx skills@latest add palves-ulht/lusofona-moodle-reviewer -a <agent>
```

`npx skills@latest update` updates it.

</details>

Requires Python 3.9 or later (no packages to install). On Windows use `py`
where the skill says `python3`. The agent's model must be able to look at
images, since most submissions are photos.

Photos are converted to JPEG, at most 2000 px, with whatever the computer
has: `sips` on macOS (always there), otherwise Pillow or ImageMagick. On
Windows and Linux without either, JPEG and PNG photos still work, but iPhone
photos (HEIC) cannot be read and big photos are not shrunk. The skill then
names the students affected and gives you the exact command to install
Pillow for your Python, for example on Windows:

```
py -m pip install pillow pillow-heif
```

Run it once, and the next `prepare` converts the photos it could not before.

## First use: connect to Moodle

Start your agent in a folder of your own for this work, for example a
`moodle-reviews` folder in your home folder (`/Users/<you>/moodle-reviews`
on macOS, `C:\Users\<you>\moodle-reviews` on Windows), and ask, in English
or Portuguese:

```
review Moodle workshop
```

The first time, the agent opens a **"Ligar ao Moodle"** page in your
browser. Sign in there with the username and password you use on Moodle;
the page tells you when you can close it. It gets a personal token from
Moodle (the same kind the Moodle mobile app uses) and saves only the token,
readable only by you, in `.config/lusofona-moodle-reviewer/config.json`
under your home folder (on Windows,
`C:\Users\<you>\.config\lusofona-moodle-reviewer\config.json`).
The page runs on your own computer and sends your password straight to
Moodle: it is never stored and never goes through the agent. Never paste the
password or the token into the chat.

If you sign in to Moodle only with your Microsoft account, you have no Moodle
password: ask the Moodle administrators for a token for the "Moodle mobile
web service" and paste it on the same page, under "Entra no Moodle só com a
conta Microsoft?".

The token acts as you, with your permissions. To revoke it:
https://moodle.ensinolusofona.pt/user/managetoken.php

## Using it

Ask in your own words, naming the workshop as it appears in Moodle, e.g.
"corrige o workshop TPC teórico 3" or "review the TPC teórico 3 workshop".
Part of the name is enough; if it matches more than one workshop, or you
give no name, the agent lists your workshops by name and course and asks
which one. In its messages it calls workshops by their name and students by
name and number, never by Moodle's internal ids. In Claude Code you can also
type `/lusofona-moodle-reviewer:review-moodle-workshop TPC teórico 3`.

A typical run:

1. Close the assessment phase (switch to evaluation) and run "Calculate
   submission grades" and "Calculate assessment grades" in the workshop.
2. The agent exports the workshop and explains how the final grade will be
   computed from its settings: the split comes from the workshop's "Nota
   máxima do trabalho" and "Nota máxima da avaliação", in Configurações >
   Configurações de avaliação (60 and 40 make 60%/40%), plus its own rules, such as what an undone assessment costs. If
   you want another split, it tells you what to change in the workshop's
   settings in Moodle, and exports again.
3. It tells you that you can add reference material (statement, slides,
   cheat sheet, model solution: see below). It insists if the rubric refers
   to material that is not in Moodle.
4. It grades two or three submissions first and asks you, one question at a
   time, how to read the criteria it found ambiguous. Your decisions are kept
   in `notes.md` and applied to every submission.
5. It grades the rest, then asks about any remaining ambiguity or any
   inconsistency between graders.
6. It proposes a bonus for the quality of the peers' written comments (by
   default up to 10 points on the review grade, in four levels, for
   comments that are specific and correct) and asks whether you want it,
   with another maximum or other levels, or not at all. Then it writes a
   report comparing each peer assessment with its own, with proposed
   grades.
7. On your request: plan and dry run. It offers to publish one student first,
   for you to check in Moodle, then publishes everyone and verifies. Then you
   recalculate the grades in Moodle and close the workshop.
8. It asks whether you want the final grades in a CSV, `notas-finais.csv`,
   on a 0-20 scale: number, name, submission grade, assessment grade and
   final grade.

The grading is blind: the agents that grade never see the peers' grades. If
your agent can start subagents, they grade in parallel; if not, the agent
grades one batch at a time before it ever looks at the peers' grades, which
is slower.

A student who submitted nothing is reported as absent, not given 0: what an
absence means is your decision.

How the grades are computed is in
`skills/review-moodle-workshop/references/grading.md`.

## Reference material: statement, slides, cheat sheet

The graders read the workshop's instructions and rubric from Moodle. Anything
else you would hand to a teaching assistant grading with you can make the
reference review match how you teach. After the export, put it in the
workshop's `reference` folder, next to the export:

```
exports/ws61/reference/
├── enunciado-ficha3.pdf      the exercise statement
├── slides-aula5.pdf          the class slides, for the notation taught
├── cheatsheet-uml.png        a cheat sheet
└── Solucao.java              a model solution or the expected API
```

- Every grader and comment judge reads all of it, together with the rubric.
- PDFs, images, text, Markdown and code are read as they are. Export slides
  to PDF first.
- The agent tells you about this folder before it grades, and asks for it if
  the rubric refers to material that is not in Moodle (a starting diagram,
  slides).
- Material added after grading changes nothing by itself: ask the agent to
  regrade the criteria it affects.

Decisions on how to read the rubric ("do not run the code", "a constructor is
not a method") go in `exports/ws61/notes.md`, which every grader must follow.
The agent writes it from your answers, and you can edit it too.

## Student data

Everything is written to a folder under `exports/` in the folder where you
started the agent: submissions, names, student numbers and grades. Keep that folder
private and out of any git repository.

The submissions, and the names and numbers the agent shows you, are also sent
to the AI provider behind your agent (Anthropic for Claude, OpenAI for
Codex, and so on) to be processed. The agents that grade get the work
without the students' names. Before using it, check that your institution's
data protection rules allow processing student work with that provider
under the kind of account you use.

## Development

The scripts have offline tests on two workshop exports, no Moodle needed:
a synthetic one (made-up students and work), and the LP2 2026/27 "TPC
teórico 3 - Diagrama da aparelhagem", with its real rubric of 12 weighted
criteria and four real, anonymous photos of hand-drawn diagrams under
made-up students:

```bash
python3 -m unittest discover tests
```

`python3 tests/fixture.py <folder>` (or `<folder> aparelhagem`) writes one of
them to a folder, to try the skill end to end without touching Moodle. The
eval `grades-real-diagrams-aparelhagem` grades the four real diagrams and
checks the facts the teacher settled for each.

## License

Apache 2.0.
