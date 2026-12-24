#!/bin/bash
# Resize the API server (about a minute offline; the Elastic IP and data stay).
# Usage: ops/aws/resize.sh <instance-type>
#   c7g.large  during YMR (2 full CPUs, 4 GB)
#   t4g.small  the rest of the year (2 burstable CPUs, 2 GB)
# The API runs two workers per CPU, so it follows the new size by itself.
set -e
T=$1; R=us-east-2
aws() { command aws --profile ymr --region $R "$@"; }
I=$(aws ec2 describe-instances --filters Name=tag:Name,Values=ymr-api Name=instance-state-name,Values=running,stopped --query 'Reservations[0].Instances[0].InstanceId' --output text)
CUR=$(aws ec2 describe-instances --instance-ids $I --query 'Reservations[0].Instances[0].InstanceType' --output text)
[ "$CUR" = "$T" ] && { echo "already $T"; exit 0; }
date -u +"%H:%M:%SZ stopping ($CUR)"; aws ec2 stop-instances --instance-ids $I >/dev/null; aws ec2 wait instance-stopped --instance-ids $I
aws ec2 modify-instance-attribute --instance-id $I --instance-type "{\"Value\":\"$T\"}"
date -u +"%H:%M:%SZ starting ($T)"; aws ec2 start-instances --instance-ids $I >/dev/null; aws ec2 wait instance-running --instance-ids $I
for i in $(seq 1 60); do c=$(curl -s -o /dev/null -m 5 -w "%{http_code}" https://api.ymrcounselling.com/health || true); [ "$c" = "200" ] && break; sleep 5; done
date -u +"%H:%M:%SZ health $c"
aws ec2 describe-instances --instance-ids $I --query 'Reservations[0].Instances[0].[InstanceType,State.Name]' --output text
