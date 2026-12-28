#!/usr/bin/env bash
# Create the server in AWS Mumbai and install Docker on it. Safe to run again: it reuses what exists.
#   PAKKA_AWS_PROFILE=<profile> deploy/setup_server.sh        prints the server's IP address at the end
set -euo pipefail
# Named on purpose: an AWS_PROFILE left over in the shell could be somebody else's account.
export AWS_PROFILE="${PAKKA_AWS_PROFILE:?say which AWS profile to use}"
export AWS_REGION=ap-south-1 AWS_PAGER=""
NAME=pakka
KEY="${PAKKA_SSH_KEY:-$HOME/.ssh/pakka-deploy}"
TAGS="Tags=[{Key=project,Value=$NAME},{Key=Name,Value=$NAME}]"

# 1. SSH key: made on this computer, only the public half goes to AWS.
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N "" -C "$NAME" -f "$KEY"
if [ -z "$(aws ec2 describe-key-pairs --filters "Name=key-name,Values=$NAME" \
  --query 'KeyPairs[].KeyName' --output text)" ]; then
  aws ec2 import-key-pair --key-name "$NAME" --public-key-material "fileb://$KEY.pub" \
    --tag-specifications "ResourceType=key-pair,$TAGS" >/dev/null
fi

# 2. Firewall: the web ports for everybody, SSH only for the address we are on now.
group() {
  aws ec2 describe-security-groups --filters "Name=group-name,Values=$NAME" "Name=tag:project,Values=$NAME" \
    --query "SecurityGroups[].$1" --output text
}
GROUP=$(group GroupId)
if [ -z "$GROUP" ]; then
  GROUP=$(aws ec2 create-security-group --group-name "$NAME" --description "Pakka API server" \
    --tag-specifications "ResourceType=security-group,$TAGS" --query GroupId --output text)
  for port in 80 443; do
    aws ec2 authorize-security-group-ingress --group-id "$GROUP" --protocol tcp --port "$port" \
      --cidr 0.0.0.0/0 >/dev/null
  done
fi
MY_IP="$(curl -4fsS https://checkip.amazonaws.com)/32"
ALLOWED=$(group 'IpPermissions[] | [?FromPort==`22`].IpRanges[].CidrIp')
for old in $ALLOWED; do
  [ "$old" = "$MY_IP" ] ||
    aws ec2 revoke-security-group-ingress --group-id "$GROUP" --protocol tcp --port 22 \
      --cidr "$old" >/dev/null
done
if ! grep -qwF "$MY_IP" <<<"$ALLOWED"; then
  aws ec2 authorize-security-group-ingress --group-id "$GROUP" --protocol tcp --port 22 \
    --cidr "$MY_IP" >/dev/null
fi

# 3. The server itself.
SERVER=$(aws ec2 describe-instances --query 'Reservations[].Instances[].InstanceId' --output text \
  --filters "Name=tag:project,Values=$NAME" "Name=instance-state-name,Values=pending,running,stopped")
if [ -z "$SERVER" ]; then
  IMAGE=$(aws ssm get-parameter --query Parameter.Value --output text \
    --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id)
  SERVER=$(aws ec2 run-instances --image-id "$IMAGE" --instance-type t3.small --key-name "$NAME" \
    --security-group-ids "$GROUP" --associate-public-ip-address --metadata-options HttpTokens=required \
    --block-device-mappings \
    'DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}' \
    --tag-specifications "ResourceType=instance,$TAGS" "ResourceType=volume,$TAGS" \
    --query 'Instances[0].InstanceId' --output text)
else
  aws ec2 start-instances --instance-ids "$SERVER" >/dev/null # does nothing if it is already running
fi
aws ec2 wait instance-running --instance-ids "$SERVER"
IP=$(aws ec2 describe-instances --instance-ids "$SERVER" --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)

# 4. Docker, and swap so that building the image does not run out of memory.
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=5 "ubuntu@$IP")
for _ in $(seq 30); do "${SSH[@]}" true 2>/dev/null && break; sleep 5; done
"${SSH[@]}" 'bash -s' <<'REMOTE'
set -euo pipefail
cloud-init status --wait >/dev/null || true
if ! docker compose version >/dev/null 2>&1; then
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq docker.io docker-compose-v2 docker-buildx rsync curl
fi
sudo usermod -aG docker ubuntu
if [ ! -f /swapfile ]; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
# Swap is for building. Otherwise idle programs would be moved to disk, and the first call after a quiet hour would be slow.
echo 'vm.swappiness=1' | sudo tee /etc/sysctl.d/90-pakka.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/90-pakka.conf
REMOTE
echo "Server ready. Next: deploy/deploy.sh $IP"
