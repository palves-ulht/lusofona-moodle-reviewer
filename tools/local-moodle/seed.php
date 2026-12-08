<?php
// Load a seed (make_seed.py) into a workshop of a local Moodle: create and
// enrol the students, add their submissions with files, allocate every
// reviewer, fill in the assessments that were filled in, and calculate the
// submission and assessment grades as "Calculate grades" does. Run inside
// the Moodle container, from the Moodle root:
//
//   php -d memory_limit=1024M seed.php --cmid=2 --seed=/tmp/seed --password='Aluno123!'
//
// (Moodle 4.5 removes EXIF from every new image and needs the memory.)
//
// The workshop must have no submissions yet. Prints, per submission, the
// grade Moodle calculates next to the one in the original export.

define('CLI_SCRIPT', true);
require(getcwd() . '/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/mod/workshop/locallib.php');

[$options] = cli_get_params(['cmid' => 0, 'seed' => '', 'password' => 'Aluno123!'], []);
$seedfile = rtrim($options['seed'], '/') . '/seed.json';
if (!$options['cmid'] || !is_readable($seedfile)) {
    cli_error("usage: php seed.php --cmid=<workshop cmid> --seed=<folder with seed.json> [--password=<students' password>]");
}
$seed = json_decode(file_get_contents($seedfile));

\core\session\manager::set_user(get_admin());
$cm = get_coursemodule_from_id('workshop', $options['cmid'], 0, false, MUST_EXIST);
$course = $DB->get_record('course', ['id' => $cm->course], '*', MUST_EXIST);
$workshop = new workshop($DB->get_record('workshop', ['id' => $cm->instance], '*', MUST_EXIST), $cm, $course);
if ($workshop->strategy !== 'accumulative') {
    cli_error("only the accumulative grading strategy is supported, not {$workshop->strategy}");
}
if ($DB->record_exists('workshop_submissions', ['workshopid' => $workshop->id])) {
    cli_error('the workshop already has submissions; restore it again into a new course');
}
$dims = array_values($DB->get_records('workshopform_accumulative', ['workshopid' => $workshop->id], 'sort'));

// Students, enrolled with the student role.
$enrol = enrol_get_plugin('manual');
$instance = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);
$studentrole = $DB->get_field('role', 'id', ['shortname' => 'student'], MUST_EXIST);
$ids = [];
foreach ($seed->students as $s) {
    $user = $DB->get_record('user', ['username' => $s->username]);
    $id = $user ? $user->id : user_create_user((object)[
        'username' => $s->username, 'password' => $options['password'],
        'firstname' => $s->firstname, 'lastname' => $s->lastname, 'idnumber' => $s->idnumber,
        'email' => $s->email, 'auth' => 'manual', 'confirmed' => 1,
        'mnethostid' => $CFG->mnet_localhost_id]);
    $enrol->enrol_user($instance, $id, $studentrole);
    $ids[$s->key] = $id;
}

$fs = get_file_storage();
$strategy = $workshop->grading_strategy_instance();
$now = time();
$subids = [];
foreach ($seed->submissions as $n => $sub) {
    $record = (object)[
        'workshopid' => $workshop->id, 'example' => 0, 'authorid' => $ids[$sub->author],
        'timecreated' => $sub->timecreated ?: $now, 'timemodified' => $sub->timecreated ?: $now,
        'title' => $sub->title, 'content' => $sub->content, 'contentformat' => $sub->contentformat,
        'contenttrust' => 0, 'attachment' => count($sub->files) ? 1 : 0,
        'published' => 0, 'late' => $sub->late,
    ];
    $record->id = $DB->insert_record('workshop_submissions', $record);
    $subids[$n] = $record->id;
    foreach ($sub->files as $f) {
        $fs->create_file_from_pathname([
            'contextid' => $workshop->context->id, 'component' => 'mod_workshop',
            'filearea' => 'submission_attachment', 'itemid' => $record->id,
            'filepath' => '/', 'filename' => $f->filename,
            'userid' => $record->authorid], rtrim($options['seed'], '/') . '/' . $f->path);
    }
    foreach ($sub->assessments as $a) {
        $aid = $workshop->add_allocation($record, $ids[$a->reviewer], $a->weight);
        if ($aid === workshop::ALLOCATION_EXISTS) {
            cli_error("submission {$record->id}: {$a->reviewer} allocated twice");
        }
        if ($a->grades === null) {
            continue;  // allocated, never done
        }
        $data = (object)['nodims' => count($dims)];
        foreach ($dims as $i => $dim) {
            $data->{'gradeid__idx_' . $i} = 0;
            $data->{'dimensionid__idx_' . $i} = $dim->id;
            $data->{'grade__idx_' . $i} = $a->grades[$i];
            $data->{'peercomment__idx_' . $i} = $a->comments[$i] ?? '';
        }
        $assessment = $DB->get_record('workshop_assessments', ['id' => $aid], '*', MUST_EXIST);
        $strategy->save_assessment($assessment, $data);
        $DB->update_record('workshop_assessments', (object)[
            'id' => $aid, 'feedbackauthor' => $a->feedbackauthor, 'feedbackauthorformat' => FORMAT_HTML,
            'timecreated' => $a->timecreated ?: $now, 'timemodified' => $a->timecreated ?: $now]);
    }
}

// Calculate submission grades, then assessment grades, as the teacher does
// in the evaluation phase, with the workshop's own comparison setting.
$workshop->aggregate_submission_grades();
$evaluator = $workshop->grading_evaluation_instance();
$settings = $DB->get_record('workshopeval_best_settings', ['workshopid' => $workshop->id]);
$evaluator->update_grading_grades((object)['comparison' => $settings ? $settings->comparison : 5]);
$workshop->aggregate_grading_grades();

$diffs = 0;
foreach ($seed->submissions as $n => $sub) {
    $grade = $DB->get_field('workshop_submissions', 'grade', ['id' => $subids[$n]]);
    $same = ($grade === null && $sub->original_grade === null)
        || ($grade !== null && $sub->original_grade !== null && abs($grade - $sub->original_grade) < 0.01);
    $diffs += $same ? 0 : 1;
    printf("submission %d (%s): grade %s, original %s%s\n", $subids[$n], $sub->author,
        $grade === null ? '-' : round($grade, 2),
        $sub->original_grade === null ? '-' : round($sub->original_grade, 2), $same ? '' : '  <-- differs');
}
echo count($seed->students) . " students, " . count($seed->submissions) . " submissions, "
    . "$diffs submission grades differ from the original\n";
