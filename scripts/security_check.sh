#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
status=0

gitleaks git --redact --no-banner . || status=1
gitleaks git --staged --redact --no-banner . || status=1

(cd backend && "${PYTHON:-python}" -m pytest -q \
    tests/test_security.py tests/test_dictionary.py tests/test_injection.py tests/test_handlers.py \
    tests/test_jobs.py tests/test_analyze_jobs.py tests/test_agent.py lambdas/tests) || status=1
node extension/lib/fill-policy.test.js || status=1
node --test extension/lib/analyze-job.test.mjs || status=1

if grep -RInI -E 'innerHTML|(^|[^[:alnum:]_$])eval[[:space:]]*\(' extension/; then
    printf '%s\n' 'Found innerHTML or eval in the extension.' >&2
    status=1
elif [ "$?" -ne 1 ]; then
    printf '%s\n' 'Could not scan the extension.' >&2
    status=1
fi

exit "$status"
