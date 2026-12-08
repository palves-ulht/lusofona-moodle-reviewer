# A workshop in a local Moodle

Reproduce a real workshop in a throwaway Moodle, anonymously, to try the
whole skill (export, grading, report and publish) without touching the real
one. Teachers usually cannot back up user data, so the structure comes from
a backup and the students' work from the skill's own export.

1. A local Moodle of the same major version or newer, e.g. with
   [moodle-docker](https://github.com/moodlehq/moodle-docker). Turn on web
   services, REST, and the mobile app service (Site administration >
   Mobile app), and add `idnumber` to "Show user identity"
   (`showuseridentity`) so student numbers reach the export.
2. In the real Moodle, back up the workshop without users (the default for
   teachers): statement with its images, rubric and settings.
3. Restore it into a new course (inside the Moodle container, from the
   Moodle root):

   ```bash
   php restore.php --file=/tmp/backup.mbz --shortname=LP2-TPC3
   ```

4. From the skill's export of the real workshop, make an anonymous seed:
   made-up students in a random order, neutral titles and file names, real
   names and numbers replaced in every text, photos without metadata.

   ```bash
   python3 make_seed.py exports/ws62 exports/ws62/local-seed
   ```

   `mapping.json` links made-up and real students: personal data, keep it
   with the export and do not copy it into the container.
5. Load it into the restored workshop (cmid printed by restore.php). It
   creates and enrols the students, adds submissions and files, allocates
   every reviewer, fills in the assessments that were done, calculates the
   grades and checks each submission grade against the original:

   ```bash
   php -d memory_limit=1024M seed.php --cmid=2 --seed=/tmp/seed
   ```

6. Enrol a teacher account in the course and point the skill at it with
   `MOODLE_URL` and `MOODLE_TOKEN` (they override the saved configuration).
