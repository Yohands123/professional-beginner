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
            ] AS services,
            ARRAY[
                'traffic', 'expected_users', 'traffic_pattern', 'needs_database', 'database_engine',
                'file_uploads', 'user_logins', 'background_jobs', 'realtime', 'budget', 'uptime',
                'compute_choice', 'deploy_method', 'custom_domain', 'email_sending', 'data_sensitivity',
                'backups', 'environment', 'region_preference'
            ] AS questions,
            ARRAY[
                'yes', 'no', 'not_sure', 'none', 'low', 'medium', 'high',
                'under_100', '100_1k', '1k_10k', 'over_10k', 'steady', 'spiky',
                'postgres', 'mysql', 'mariadb', 'dynamodb', 'mongodb', 'redis',
                'ec2', 'lambda', 'ecs', 'lightsail', 'static', 'container',
                'single_az', 'multi_az', 'under_10', '10_50', '50_200', 'over_200',
                'best_effort', 'business_hours', 'always_on', 'dev', 'prod', 'both',
                'manual', 'git_push', 'docker', 'public', 'internal', 'sensitive'
            ] AS answer_values
    ),
    recent_events AS (
        SELECT
            event_id, session_id, install_id, type, ts, app_tags, question_id, answer_value,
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
    latest_answers AS (
        SELECT
            session_id, install_id, question_id,
            max_by(answer_value, ROW(ts, event_id)) AS answer
        FROM recent_events
        CROSS JOIN vocabulary
        WHERE retry = 1
          AND type = 'question_answered'
          AND contains(questions, question_id)
          AND contains(answer_values, answer_value)
        GROUP BY session_id, install_id, question_id
    ),
    answer_features AS (
        SELECT
            session_id, install_id,
            array_agg(question_id || '=' || answer ORDER BY question_id) AS answers
        FROM latest_answers
        GROUP BY session_id, install_id
    ),
    sessions AS (
        SELECT
            session_id,
            min(install_id) AS install_id,
            array_sort(array_distinct(coalesce(
                flatten(array_agg(app_tags) FILTER (WHERE app_tags IS NOT NULL)), ARRAY[]
            ))) AS app_tags,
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
            coalesce(a.answers, CAST(ARRAY[] AS array(varchar))) AS answers,
            array_sort(array_intersect(s.plan_services, v.services)) AS plan_services,
            array_sort(array_intersect(s.final_services, v.services)) AS final_services
        FROM sessions s
        LEFT JOIN answer_features a ON s.session_id = a.session_id AND s.install_id = a.install_id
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
