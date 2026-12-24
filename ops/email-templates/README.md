# Termii email templates

Termii only sends emails from templates created in its dashboard; the API
fills in the variables. These files are the source for those templates.

| File | Use | Variables | Parameter for its template id |
|---|---|---|---|
| `password-reset.html` | Forgot-password link (expires) | `{{first_name}}`, `{{link}}`, `{{hours}}` | `/ymr/prod/config/TERMII_TEMPLATE_PASSWORD_RESET` |
| `approval.html` | A super admin approved a counsellor | `{{first_name}}`, `{{link}}` | `/ymr/prod/config/TERMII_TEMPLATE_APPROVAL` |

The API sends the subject line itself ("Reset your YMR Counselling password",
"You're approved — welcome to the YMR counselling team"), so a subject set in
the dashboard is overridden.

## Set-up

1. Termii dashboard → Email → create a template, choose the HTML/code option,
   and paste one file's contents. Keep the variable names exactly as written
   (`first_name`, `link`, `hours`). Repeat for the second file.
2. Note each template's id and the email configuration id (the sender).
3. Store the API key: `ops/aws/set-secret.sh TERMII_API_KEY`.
4. Store the ids and your account's base URL (Termii dashboard) as plain
   config parameters under `/ymr/prod/config/`: `TERMII_BASE_URL`,
   `TERMII_EMAIL_CONFIG_ID`, `TERMII_TEMPLATE_PASSWORD_RESET`,
   `TERMII_TEMPLATE_APPROVAL`, and `TERMII_SENDER_ID` (YMRFollowUp).
5. Reload the server and send a test from a super admin account:
   `POST /api/notifications/test` with `{"channel": "email", "to": "..."}` or
   `{"channel": "sms", "to": "080..."}`.
