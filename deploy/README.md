# Hosting

    browser -> Cloudflare Worker -> Caddy (HTTPS) -> API -> Postgres, MongoDB
               serves web/           |               ^                      |
               adds the key          |               voice agent            |
                                     '------- one AWS server in Mumbai -----'

    microphone calls: browser <-> LiveKit Cloud <-> voice agent

- `Dockerfile`: the API image. The embedding model is downloaded while building, so the server never waits for it.
- `compose.prod.yml`: Caddy, API, voice agent, Postgres and MongoDB. Only Caddy has open ports.
- `Caddyfile`: HTTPS for `<ip-with-dashes>.sslip.io`, a free name that points at that IP address.
- `setup_server.sh`: SSH key, firewall, server (t3.small, Ubuntu 24.04) and Docker. Safe to run again.
- `deploy.sh`: sends the code and the keys, builds on the server, waits for `/health`.
- `cloudflare/`: the Worker. It passes `/api/*` on, up to 8 KB per request and about 120 requests a minute per visitor.

**Where the keys are.** `deploy.sh` copies the keys from `.env` to `~/pakka/secrets/` on the server, over SSH. The API and
the voice agent each get only their own. The database password and the shared `API_KEY` are made on the server the first time. No key is in the image
or in git.

## Put it online

Needs: the AWS CLI signed in, Node, and a filled `.env`. The AWS profile must be named, so the server cannot end up in
another account by accident. From the repository root:

    export PAKKA_AWS_PROFILE=<profile>
    deploy/setup_server.sh              # prints the IP address
    export IP=<that address>
    deploy/deploy.sh $IP

Then the Worker. The second secret goes straight from the server to Cloudflare and is never shown:

    cd deploy/cloudflare
    npx wrangler@4.177.0 login
    npx wrangler@4.177.0 deploy
    echo "https://${IP//./-}.sslip.io" | npx wrangler@4.177.0 secret put API_ORIGIN
    ssh -i ~/.ssh/pakka-deploy ubuntu@$IP 'grep ^API_KEY= pakka/secrets/server.env | cut -d= -f2-' |
      npx wrangler@4.177.0 secret put API_KEY

`deploy` prints the public link. The hosted voice agent is called `pakka-voice-live`, so it never takes a call meant for
one that runs on a laptop.

## Later

- New code: `deploy/deploy.sh $IP`. New page or Worker: `npx wrangler@4.177.0 deploy`. The data stays, unless
  `db/schema.sql` changed: then the mock data starts fresh.
- Your own IP address changed and SSH hangs: run `deploy/setup_server.sh` again.
- Logs: `ssh -i ~/.ssh/pakka-deploy ubuntu@$IP docker compose -p pakka logs --tail 100 api`
- Stopping the server in AWS gives it a new IP address, so the name changes too: deploy again and set `API_ORIGIN` again.

## Remove everything

The server costs money until it is terminated. This also deletes its disk, with both databases and the keys on it.

    export AWS_PROFILE=$PAKKA_AWS_PROFILE AWS_REGION=ap-south-1
    ID=$(aws ec2 describe-instances --filters Name=tag:project,Values=pakka \
      Name=instance-state-name,Values=pending,running,stopping,stopped \
      --query 'Reservations[].Instances[].InstanceId' --output text)
    aws ec2 terminate-instances --instance-ids $ID
    aws ec2 wait instance-terminated --instance-ids $ID
    aws ec2 delete-security-group --group-name pakka
    aws ec2 delete-key-pair --key-name pakka
    (cd deploy/cloudflare && npx wrangler@4.177.0 delete)
    rm ~/.ssh/pakka-deploy ~/.ssh/pakka-deploy.pub

Check that nothing is left: `aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=pakka`
(a terminated server can stay in the list for about an hour).
