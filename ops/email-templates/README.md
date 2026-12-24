# Termii email templates

Termii only sends emails from templates created in its dashboard; the API
fills in the variables. These files are the source for those templates.

| File | Use | Variables | Parameter for its template id |
|---|---|---|---|
| `password-reset.html` | Forgot-password link (expires) | `{{first_name}}`, `{{link}}`, `{{hours}}` | `/ymr/prod/config/TERMII_TEMPLATE_PASSWORD_RESET` |
| `approval.html` | A super admin approved a counsellor | `{{first_name}}`, `{{link}}` | `/ymr/prod/config/TERMII_TEMPLATE_APPROVAL` |
| `application-received.html` | Someone applied to join the team (awaiting approval) | `{{first_name}}` | `/ymr/prod/config/TERMII_TEMPLATE_APPLICATION_RECEIVED` |
| `welcome-back.html` | Someone already on the team signed up again: details updated, added to this year's team | `{{first_name}}`, `{{link}}` | `/ymr/prod/config/TERMII_TEMPLATE_WELCOME_BACK` |
| `message.html` | **The one general template** for every email sent from the portal's Notifications page, to converts, counsellees or the team | `{{first_name}}`, `{{heading}}`, `{{message}}`, `{{reason}}`, `{{contact_phones}}`, `{{contact_email}}` | `/ymr/prod/config/TERMII_TEMPLATE_MESSAGE` |

The API sends the subject line itself ("Reset your YMR Counselling password",
"You're approved — welcome to the YMR counselling team", "We've received your
application to serve at YMR", "Welcome back to the YMR counselling team"), so a
subject set in the dashboard is overridden. Until a template's id is stored,
that email is simply skipped (a warning is logged); nothing else breaks.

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

## The general message template (`message.html`)

One template covers every email written in the portal, so only it needs Termii's approval.
The header, sign-off and footer are fixed; the server fills in the rest for each person:

- `first_name`: the person's first name ("there" if unknown), after "Hi".
- `heading`: the heading typed in the portal, or the subject if it was left empty.
- `message`: the message text. Plain text; line breaks are kept.
- `reason`: one line saying why they're getting it (new believer, asked for counselling, or team).
- `contact_phones`, `contact_email`: the contact box. These come from the server settings
  `MESSAGE_CONTACT_PHONES` and `MESSAGE_CONTACT_EMAIL`, so they can change without a new template.

Once Termii approves it, store its id as `/ymr/prod/config/TERMII_TEMPLATE_MESSAGE` and reload
the server. Until then the portal shows email as "not set up yet"; SMS works without it.
