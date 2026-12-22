-- Preserve historical publications. Stop v2 readers before detaching.
RENAME TABLE active_release TO archived_active_release,
             data_releases TO archived_data_releases;
