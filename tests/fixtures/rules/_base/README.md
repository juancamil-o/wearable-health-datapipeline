# Base fixture dataset

Clean data for 3 participants (P001–P003): one survey, one sleep session (5 contiguous stages in the
documented order, `sleep_end` = end of the last non-awake stage, reported efficiency = recomputed
93.3) and one record per minute file. Rule fixtures overlay files on top of it. On the base alone,
every check reports 0 violations except the coverage checks that expect 50 participants and 28 days
(listed in `BASE_COVERAGE_CHECKS` of the fixture test).
