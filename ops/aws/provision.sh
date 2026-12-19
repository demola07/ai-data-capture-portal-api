#!/usr/bin/env bash
# One-time (and re-runnable) AWS setup for the YMR API. Safe to run again:
# every step checks for what already exists.
#
#   AWS_PROFILE=ymr bash ops/aws/provision.sh
#
# Creates, in us-east-2 (next to the Neon database):
#   - ECR repository `ymr-api` for the API image (keeps the last 15 images)
#   - IAM role + instance profile `ymr-api-ec2` for the server
#   - GitHub OIDC provider + role `ymr-github-deploy` (the repo's `production`
#     environment only; the workflow uses it for main-branch deploys)
#   - security group `ymr-api` (80/443 in, no SSH)
#   - one t4g.small instance tagged Project=ymr, with an Elastic IP
set -euo pipefail

REGION=us-east-2
PROFILE=${AWS_PROFILE:-ymr}
GH_REPO=demola07/ai-data-capture-portal-api
HERE=$(cd "$(dirname "$0")" && pwd)
aws_() { aws --profile "$PROFILE" --region "$REGION" "$@"; }
ACCOUNT=$(aws_ sts get-caller-identity --query Account --output text)
echo "Account $ACCOUNT, region $REGION"

# ---- image registry ---------------------------------------------------------
if ! aws_ ecr describe-repositories --repository-names ymr-api >/dev/null 2>&1; then
  aws_ ecr create-repository --repository-name ymr-api --image-scanning-configuration scanOnPush=true \
    --image-tag-mutability MUTABLE --tags Key=Project,Value=ymr >/dev/null
  aws_ ecr put-lifecycle-policy --repository-name ymr-api --lifecycle-policy-text \
    '{"rules":[{"rulePriority":1,"description":"keep last 15","selection":{"tagStatus":"any","countType":"imageCountMoreThan","countNumber":15},"action":{"type":"expire"}}]}' >/dev/null
  echo "created ECR repository ymr-api"
fi
ECR_URI="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/ymr-api"

# ---- server role ----------------------------------------------------------------
if ! aws --profile "$PROFILE" iam get-role --role-name ymr-api-ec2 >/dev/null 2>&1; then
  aws --profile "$PROFILE" iam create-role --role-name ymr-api-ec2 --tags Key=Project,Value=ymr \
    --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ec2.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws --profile "$PROFILE" iam attach-role-policy --role-name ymr-api-ec2 --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
  aws --profile "$PROFILE" iam attach-role-policy --role-name ymr-api-ec2 --policy-arn arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly
  aws --profile "$PROFILE" iam create-instance-profile --instance-profile-name ymr-api-ec2 >/dev/null
  aws --profile "$PROFILE" iam add-role-to-instance-profile --instance-profile-name ymr-api-ec2 --role-name ymr-api-ec2
  echo "created role ymr-api-ec2"
fi
aws --profile "$PROFILE" iam put-role-policy --role-name ymr-api-ec2 --policy-name ymr-api-app \
  --policy-document "file://$HERE/ymr-api-ec2-role-policy.json"

# ---- GitHub Actions deploy role (OIDC, no stored keys) ---------------------------
OIDC_ARN="arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com"
if ! aws --profile "$PROFILE" iam get-open-id-connect-provider --open-id-connect-provider-arn "$OIDC_ARN" >/dev/null 2>&1; then
  aws --profile "$PROFILE" iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com \
    --client-id-list sts.amazonaws.com --tags Key=Project,Value=ymr >/dev/null
  echo "created GitHub OIDC provider"
fi
TRUST=$(cat <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Federated":"$OIDC_ARN"},"Action":"sts:AssumeRoleWithWebIdentity",
 "Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com",
  "token.actions.githubusercontent.com:sub":"repo:$GH_REPO:environment:production"}}}]}
EOF
)
if ! aws --profile "$PROFILE" iam get-role --role-name ymr-github-deploy >/dev/null 2>&1; then
  aws --profile "$PROFILE" iam create-role --role-name ymr-github-deploy --assume-role-policy-document "$TRUST" --tags Key=Project,Value=ymr >/dev/null
  echo "created role ymr-github-deploy"
else
  aws --profile "$PROFILE" iam update-assume-role-policy --role-name ymr-github-deploy --policy-document "$TRUST"
fi
DEPLOY_POLICY=$(cat <<EOF
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":"ecr:GetAuthorizationToken","Resource":"*"},
 {"Effect":"Allow","Action":["ecr:BatchCheckLayerAvailability","ecr:InitiateLayerUpload","ecr:UploadLayerPart","ecr:CompleteLayerUpload","ecr:PutImage","ecr:BatchGetImage","ecr:GetDownloadUrlForLayer","ecr:DescribeImages"],
  "Resource":"arn:aws:ecr:$REGION:$ACCOUNT:repository/ymr-api"},
 {"Effect":"Allow","Action":"ssm:SendCommand","Resource":"arn:aws:ec2:$REGION:$ACCOUNT:instance/*","Condition":{"StringEquals":{"aws:ResourceTag/Project":"ymr"}}},
 {"Effect":"Allow","Action":"ssm:SendCommand","Resource":"arn:aws:ssm:$REGION::document/AWS-RunShellScript"},
 {"Effect":"Allow","Action":["ssm:GetCommandInvocation","ssm:ListCommandInvocations","ec2:DescribeInstances"],"Resource":"*"}
]}
EOF
)
aws --profile "$PROFILE" iam put-role-policy --role-name ymr-github-deploy --policy-name ymr-deploy --policy-document "$DEPLOY_POLICY"

# ---- network ----------------------------------------------------------------------
VPC=$(aws_ ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
if [ "$VPC" = "None" ]; then aws_ ec2 create-default-vpc >/dev/null; VPC=$(aws_ ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text); fi
SG=$(aws_ ec2 describe-security-groups --filters Name=group-name,Values=ymr-api Name=vpc-id,Values="$VPC" --query 'SecurityGroups[0].GroupId' --output text)
if [ "$SG" = "None" ]; then
  SG=$(aws_ ec2 create-security-group --group-name ymr-api --description "YMR API: HTTP/HTTPS only, no SSH" --vpc-id "$VPC" \
    --tag-specifications 'ResourceType=security-group,Tags=[{Key=Project,Value=ymr}]' --query GroupId --output text)
  for p in 80 443; do aws_ ec2 authorize-security-group-ingress --group-id "$SG" --ip-permissions "IpProtocol=tcp,FromPort=$p,ToPort=$p,IpRanges=[{CidrIp=0.0.0.0/0}],Ipv6Ranges=[{CidrIpv6=::/0}]" >/dev/null; done
  echo "created security group $SG"
fi

# ---- server ----------------------------------------------------------------------
INSTANCE=$(aws_ ec2 describe-instances --filters Name=tag:Name,Values=ymr-api Name=instance-state-name,Values=pending,running,stopping,stopped \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
if [ "$INSTANCE" = "None" ]; then
  AMI=$(aws_ ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64 --query Parameter.Value --output text)
  sleep 10  # a brand-new instance profile takes a moment to become usable
  INSTANCE=$(aws_ ec2 run-instances --image-id "$AMI" --instance-type t4g.small --iam-instance-profile Name=ymr-api-ec2 \
    --security-group-ids "$SG" --metadata-options HttpTokens=required,HttpEndpoint=enabled,HttpPutResponseHopLimit=2 \
    --block-device-mappings 'DeviceName=/dev/xvda,Ebs={VolumeSize=20,VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}' \
    --user-data "file://$HERE/bootstrap.sh" \
    --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=ymr-api},{Key=Project,Value=ymr}]' 'ResourceType=volume,Tags=[{Key=Project,Value=ymr}]' \
    --query 'Instances[0].InstanceId' --output text)
  echo "launched $INSTANCE"
  aws_ ec2 wait instance-running --instance-ids "$INSTANCE"
fi
EIP=$(aws_ ec2 describe-addresses --filters Name=tag:Project,Values=ymr --query 'Addresses[0].PublicIp' --output text)
if [ "$EIP" = "None" ]; then
  ALLOC=$(aws_ ec2 allocate-address --domain vpc --tag-specifications 'ResourceType=elastic-ip,Tags=[{Key=Project,Value=ymr},{Key=Name,Value=ymr-api}]' --query AllocationId --output text)
  aws_ ec2 associate-address --instance-id "$INSTANCE" --allocation-id "$ALLOC" >/dev/null
  EIP=$(aws_ ec2 describe-addresses --allocation-ids "$ALLOC" --query 'Addresses[0].PublicIp' --output text)
  echo "attached Elastic IP"
fi

echo
echo "ECR:        $ECR_URI"
echo "Instance:   $INSTANCE"
echo "Elastic IP: $EIP   <- point api.ymrcounselling.com (A record) here"
echo "Deploy role for GitHub: arn:aws:iam::$ACCOUNT:role/ymr-github-deploy"
