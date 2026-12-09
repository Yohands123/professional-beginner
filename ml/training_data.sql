-- Athena engine 3. Run after C9 adds the event IDs and a current, Athena-visible
-- suppression relation at pb_events.suppressed_installs (install_id varchar).
-- An unavailable suppression relation must cause the export to fail.
WITH
    vocabulary AS (
        SELECT
            ARRAY[
                'python', 'node', 'java', 'go', 'ruby', 'php', 'dotnet', 'flask',
                'django', 'fastapi', 'express', 'nextjs', 'react', 'spring', 'rails',
                'postgres', 'mysql', 'mongodb', 'redis', 'dynamodb', 'file_uploads',
                'auth', 'payments', 'ai', 'ml_model', 'websockets', 'background_jobs',
                'static_site', 'api_only', 'docker', 'serverless'
            ] AS tags,
            ARRAY[
                'vpc', 'security_group', 'ec2', 'rds', 'cloudwatch_alarm',
                's3_bucket', 'budget', 'custom'
            ] AS services
    ),
    recent_events AS (
        SELECT
            event_id, session_id, install_id, type, ts, app_tags, answer_value,
            plan_services, final_services,
            row_number() OVER (PARTITION BY install_id, event_id ORDER BY ts DESC) AS retry
        FROM pb_events.events
        WHERE dt BETWEEN CAST(current_date - INTERVAL '364' DAY AS varchar) AND CAST(current_date AS varchar)
          AND schema_version = 2
          AND event_id IS NOT NULL
          AND session_id IS NOT NULL
          AND install_id IS NOT NULL
          AND type IN ('session_start', 'question_answered', 'plan_shown', 'session_end')
    ),
    sessions AS (
        SELECT
            session_id,
            min(install_id) AS install_id,
            array_sort(array_distinct(coalesce(
                flatten(array_agg(app_tags) FILTER (WHERE app_tags IS NOT NULL)), ARRAY[]
            ))) AS app_tags,
            IF(
                count_if(type = 'question_answered' AND answer_value = 'not_sure') > 0,
                ARRAY['not_sure'], CAST(ARRAY[] AS array(varchar))
            ) AS answers,
            max_by(plan_services, ROW(ts, event_id))
                FILTER (WHERE type = 'plan_shown') AS plan_services,
            max_by(final_services, ROW(ts, event_id))
                FILTER (WHERE type = 'session_end') AS final_services
        FROM recent_events
        WHERE retry = 1
        GROUP BY session_id
        HAVING count(DISTINCT install_id) = 1
    ),
    valid_sessions AS (
        SELECT
            s.install_id,
            array_sort(array_intersect(s.app_tags, v.tags)) AS app_tags,
            s.answers,
            array_sort(array_intersect(s.plan_services, v.services)) AS plan_services,
            array_sort(array_intersect(s.final_services, v.services)) AS final_services
        FROM sessions s
        CROSS JOIN vocabulary v
        WHERE s.plan_services IS NOT NULL
          AND s.final_services IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM pb_events.suppressed_installs blocked WHERE blocked.install_id = s.install_id
          )
    ),
    eligible_cohorts AS (
        SELECT app_tags, answers
        FROM valid_sessions
        GROUP BY app_tags, answers
        HAVING count(DISTINCT install_id) >= 20
    )
SELECT
    json_format(CAST(s.app_tags AS JSON)) AS app_tags,
    json_format(CAST(s.answers AS JSON)) AS answers,
    json_format(CAST(s.plan_services AS JSON)) AS plan_services,
    json_format(CAST(s.final_services AS JSON)) AS final_services
FROM valid_sessions s
JOIN eligible_cohorts c ON c.app_tags = s.app_tags AND c.answers = s.answers;
