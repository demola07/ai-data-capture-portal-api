#!/usr/bin/env bash
# Store a production secret in Parameter Store and reload the API so it takes effect.
#
#   ops/aws/set-secret.sh BREVO_API_KEY
#   ops/aws/set-secret.sh ANTHROPIC_API_KEY
#
# The value is typed at a hidden prompt: it never appears on screen, in shell
# history or in a process list. Uses only the `ymr` AWS profile.
set -euo pipefail

NAME="${1:?usage: set-secret.sh NAME   (e.g. BREVO_API_KEY)}"
[[ "$NAME" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "Name must look like BREVO_API_KEY"; exit 1; }
PROFILE=ymr
PARAM_REGION=us-east-1   # secrets
SERVER_REGION=us-east-2  # the EC2 instance
INSTANCE=i-044b8b4d03f12c4f3

read -r -s -p "Paste the value for $NAME (hidden), then press Enter: " VALUE; echo
VALUE="${VALUE#"${VALUE%%[![:space:]]*}"}"; VALUE="${VALUE%"${VALUE##*[![:space:]]}"}"  # trim
[ -n "$VALUE" ] || { echo "Nothing entered; no change made."; exit 1; }
case "$VALUE" in *$'\n'*|\'*|\"*|"$NAME="*) echo "Paste only the value itself (no quotes, no NAME=)."; exit 1;; esac
if [ "$NAME" = BREVO_API_KEY ] && [[ "$VALUE" != xkeysib-* ]]; then
  echo "That isn't a Brevo API key (those start with xkeysib-). Use the API key, not the MCP key."; exit 1
fi
if [ "$NAME" = TERMII_BASE_URL ] && [[ ! "$VALUE" =~ ^https://[A-Za-z0-9.-]+/?$ ]]; then
  echo "Paste the base URL as shown on the Termii dashboard, starting with https:// (e.g. https://v3.api.termii.com)."; exit 1
fi
if [ "$NAME" = ANTHROPIC_API_KEY ] && [[ "$VALUE" != sk-ant-* ]]; then
  echo "That isn't an Anthropic API key (those start with sk-ant-)."; exit 1
fi

# Passed in a private temp file (deleted right after), so the value is not on any command line.
TMP=$(umask 077; mktemp -d)
trap 'rm -rf "$TMP"' EXIT
python3 -c 'import json,sys; v=sys.stdin.read().rstrip("\n"); print(json.dumps({"Name": sys.argv[1], "Type": "SecureString", "Overwrite": True, "Value": v}))' \
  "/ymr/prod/$NAME" <<<"$VALUE" > "$TMP/p.json"
unset VALUE
V=$(aws ssm put-parameter --profile "$PROFILE" --region "$PARAM_REGION" --cli-input-json "file://$TMP/p.json" --query Version --output text)
rm -rf "$TMP"
echo "Saved /ymr/prod/$NAME (version $V)"

echo "Reloading the API on the server..."
CMD=$(aws ssm send-command --profile "$PROFILE" --region "$SERVER_REGION" --instance-ids "$INSTANCE" \
  --document-name AWS-RunShellScript --comment "reload secrets ($NAME)" \
  --parameters 'commands=["/usr/local/bin/ymr-deploy \"$(cat /opt/ymr/current-image)\""]' \
  --query Command.CommandId --output text)
aws ssm wait command-executed --profile "$PROFILE" --region "$SERVER_REGION" --command-id "$CMD" --instance-id "$INSTANCE" 2>/dev/null || true
aws ssm get-command-invocation --profile "$PROFILE" --region "$SERVER_REGION" --command-id "$CMD" --instance-id "$INSTANCE" \
  --query '[Status, StandardOutputContent]' --output text | tail -2
