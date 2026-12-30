# Recovery alert settings — frontend candidate

The project alerts page retains its existing terminal-failure preference. A separate recovery-alert control consumes GET and PUT /control/v1/projects/{project}/recovery-alerts/ from backend PR #388. The backend owner and project eligibility checks remain authoritative. GET 404 hides the optional feature; malformed data or failed reads are unavailable, never interpreted as disabled. PUT accepts only an enabled boolean with session and origin checks, no arbitrary recipient or credential. Failed or ambiguous writes disable further edits until the user refreshes.

Recovery emails indicate an observed interruption or successful recovery attempt, not complete backlog drainage. Both alert types share the project email cap. Retention gaps are disclosed. No customer email or feature flag is activated by this frontend change.

Required staging checks: exact deployed backend and frontend revisions, owner/viewer/foreign-project authorization, opt-in/out, interrupted response, disabled feature, missing history, actual email acceptance with synthetic recipients, mobile 320/390px, tablet, 1366x768, wide desktop, light and dark. Run existing frontend CI and authenticated browser tests. Do not promote production.
