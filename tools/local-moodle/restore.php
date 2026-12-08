<?php
// Restore an activity backup (.mbz) into a new course of a local Moodle.
// Run inside the Moodle container, from the Moodle root:
//
//   php restore.php --file=/tmp/backup.mbz --shortname=LP2-TPC3 --fullname="LP2 TPC 3"
//
// Prints the new course id and the course module id of each restored
// activity. Meant for a throwaway Moodle: it restores as the admin.

define('CLI_SCRIPT', true);
require(getcwd() . '/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/backup/util/includes/restore_includes.php');

[$options] = cli_get_params(['file' => '', 'shortname' => '', 'fullname' => ''], []);
if (!$options['file'] || !$options['shortname'] || !is_readable($options['file'])) {
    cli_error('usage: php restore.php --file=<backup.mbz> --shortname=<course> [--fullname=<name>]');
}
if ($DB->record_exists('course', ['shortname' => $options['shortname']])) {
    cli_error("a course with the short name {$options['shortname']} already exists");
}

$admin = get_admin();
\core\session\manager::set_user($admin);

$course = create_course((object)[
    'category' => core_course_category::get_default()->id,
    'shortname' => $options['shortname'],
    'fullname' => $options['fullname'] ?: $options['shortname'],
    'format' => 'topics', 'numsections' => 1,
]);

$folder = 'restore_' . uniqid();
$path = make_backup_temp_directory($folder);
get_file_packer('application/vnd.moodle.backup')->extract_to_pathname($options['file'], $path);

$rc = new restore_controller($folder, $course->id, backup::INTERACTIVE_NO,
    backup::MODE_GENERAL, $admin->id, backup::TARGET_EXISTING_ADDING);
if (!$rc->execute_precheck()) {
    $results = $rc->get_precheck_results();
    if (!empty($results['errors'])) {
        cli_error('precheck failed: ' . json_encode($results['errors']));
    }
}
$rc->execute_plan();
$rc->destroy();

echo "course {$course->id}\n";
foreach (get_fast_modinfo($course->id)->get_cms() as $cm) {
    echo "{$cm->modname} cmid {$cm->id} instance {$cm->instance} {$cm->name}\n";
}
