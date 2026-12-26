# 8. Deployment

## Hosting

One Amazon Lightsail server: Linux, 2 GB memory, public IPv4, **USD 12.00 for a full month** (AWS price page). It is deleted after 3 January 2027.

The address is a subdomain of `amsakib.com`, for example `support-agent.amsakib.com`. The name should not contain "markopolo": certificates are listed publicly, and it could look like one of their sites.

**Caddy** runs on the server in front of the API. It gets a free HTTPS certificate and renews it. Traffic is encrypted all the way to our server.

### The DNS record

1. Terraform creates the server and its fixed IP address.
2. The domain owner adds: type `A`, name `support-agent`, value the fixed IP.
3. Caddy gets the certificate once the record is live.

- If the domain is on Cloudflare, set the record to "DNS only", at least at first.
- Caddy's data directory is a named volume. Otherwise every deploy asks for a new certificate, and the issuer limits how many it gives.
- Remove the record when the server is deleted, so it does not point to an address someone else gets later.

## Before we can deploy

The current AWS key belongs to a limited user that cannot use Lightsail. The account owner must:

1. Create an IAM user `support-agent-deploy` with this policy.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{"Effect": "Allow", "Action": "lightsail:*", "Resource": "*"}]
   }
   ```

2. Run `aws configure --profile support-agent` and enter its key. The key stays on the laptop.
3. Install Terraform.
4. Make the SSH key: `ssh-keygen -t rsa -b 4096 -f ~/.ssh/support-agent`. Lightsail documents only RSA for keys that are brought along.

## Infrastructure as code

Terraform creates the server, its fixed IP and the firewall: ports 80 and 443, and port 22 with key login only. A start-up script installs Docker.

Lightsail wants every name to be unique, also between a server, its address and its key. So they cannot all be called `support-agent`.

Terraform runs from the laptop, and its state file stays there. This keeps AWS keys out of GitHub. A team would need shared state.

## On the server

Two Docker Compose stacks on one private network:

- **app:** Caddy, API, worker, Postgres with a named volume.
- **provider:** `mock_payments.py`, not reachable from the internet.

Containers restart when their process crashes. The app is safe to stop at any moment, so a deploy needs no special care for refunds or messages in progress. A deploy means a few seconds of downtime.

## Before the pipeline exists

The first deploy, on Friday, builds the image on the laptop and copies it to the server over SSH: `infra/deploy.sh COMMIT`. It builds from the commit and not from the folder, so nothing uncommitted and no secret can get into it. The first run makes the server's `.env` with a random database password and session secret. The author adds the OpenRouter key there.

Certificates come from Let's Encrypt's test service first. Its limits are generous, so a mistake in the DNS record does not use up the real ones. The pipeline below comes in phase 5. The GitHub repository, `amsakib/support-agent`, stays private until submission.

Two limits of a private repository on a free account: GitHub Actions minutes are limited, and branch protection may not be available. So the gate is built into the pipeline itself: the deploy job cannot start unless the evaluation job passed.

## Pipeline

```mermaid
flowchart LR
    PR[Push] --> T[Lint, tests, crash test,<br/>code evaluation, gate of<br/>the saved real run]
    T --> M[Push to main:<br/>the same checks again]
    M -->|gate passes| B[Build image,<br/>tag with commit]
    B --> D[Deploy]
    D --> S[Health check and<br/>one test question]
    S -->|fails| R[Previous image]
```

| File | Runs |
|---|---|
| `.github/workflows/check.yml` | On every push to a branch, and as the first job of a release. Free |
| `.github/workflows/release.yml` | On a push to `main`, and by hand to go back |

- Each job **needs** the one before it, so nothing reaches the server without passing the evaluation.
- Changes that touch only `docs/`, `reports/`, `deliverables/`, `scripts/`, `README.md` or `CLAUDE.md` release nothing: they are not in the image. Prompts are `.md` files too, and are not on that list.
- `infra/check_live.py` looks at the site after a deploy: does `/health` show the new version, and does the question get the right order status? If not, the version that was live before is deployed again.
- One release at a time, and it is never stopped halfway.
- **No paid model runs in the pipeline, and GitHub has no key for one.** A pass with the fake model says nothing about the real one, so the pipeline also checks the saved result of the last real run: did it pass, and was it made with this prompt, these tools and these models? See [the release gate](07-evaluation.md#release-gate).
- The test after a deploy is a question about an order status. It never changes an order. Its event ID stays the same, so the site answers with its saved reply and pays no model. It proves the webhook and the database, not the model.
- Pull requests from forks never receive secrets.
- One deliberately broken pull request was never merged. It shows that the gate blocks it.

## Rollback

| What went wrong | How we go back |
|---|---|
| Bad code, prompt or model choice | Start the previous image. All three are inside it. Automatic when the check after a deploy fails, by hand with an older commit. That skips the evaluation, so it takes only a commit whose image is already on the server |
| Bad policy | Add a corrected version. No redeploy |
| Database change | Migrations only add things, so the older image still works |
| Refunds already paid | Cannot be undone. This is why the evaluation runs **before** a release |

Done for real on 26 December 2026, by running the release workflow with an older commit: `b0414b437d37` was live after 42 seconds, and the current version again after 36. While the containers change, the site gives no answer for up to about 10 seconds. An event that is sent again after that is handled once, as always. The first automatic release took 3 minutes and 37 seconds.

## Secrets

| Secret | Where |
|---|---|
| OpenRouter key for the service, with a spending cap | Server `.env` |
| OpenRouter key for the evaluation, with a small cap | The laptop's `.env` only |
| Langfuse keys, optional | Server `.env`, and the laptop's `.env` |
| SSH key for deploying. A separate one, so it can be removed alone | GitHub |
| Staff tokens | Hashes in the database |
| AWS key | Laptop only |

### What the author enters on GitHub

Once, on the laptop. The commands never show a key.

1. Make an SSH key only for GitHub, let the server accept it, and hand over the private half:

   ```bash
   ADDRESS=$(terraform -chdir=infra output -raw address)
   ssh-keygen -t ed25519 -N "" -C github-deploy -f ~/.ssh/support-agent-github
   ssh -i ~/.ssh/support-agent ubuntu@$ADDRESS 'cat >> ~/.ssh/authorized_keys' < ~/.ssh/support-agent-github.pub
   gh secret set DEPLOY_SSH_KEY < ~/.ssh/support-agent-github
   ```

2. The server's own key, from the connection the laptop already trusts. With it, GitHub refuses any other server:

   ```bash
   ssh-keygen -F $ADDRESS | grep -v '^#' | gh secret set DEPLOY_KNOWN_HOSTS
   gh variable set SERVER --body ubuntu@$ADDRESS
   ```

3. Turn on the test chat: `ssh -i ~/.ssh/support-agent ubuntu@$ADDRESS "echo DEMO_MODE=1 >> support-agent/.env"`. The next deploy uses it.

To take GitHub's access away: delete the line ending in `github-deploy` from `~/.ssh/authorized_keys` on the server.

## Showing it to reviewers

- **Demo reset.** The sample lines cancel orders and create refunds, so a second visitor would see leftovers. A button in the test chat deletes messages, refunds and new policy versions, and loads the client's data again. It exists only with `DEMO_MODE`, and only for a person with all three brands. It refuses while a message or a refund is in progress. **The mock keeps its records**, as a real provider would: the same refund after a reset has the same key, so it ends as `paid` with the earlier payment, and nothing is paid twice.
- **Killing it.** Reviewers cannot kill the live server, so the README has a short recipe for a local kill: start a refund, `docker compose kill worker`, start it again, compare our records with the provider's.
- **Uptime.** The author opens `/health` by hand once a day until 3 January. No outside service: a few days do not justify another account. In real use there would be one, because nobody looks at 3 in the morning.
- **Repository access.** Make it public at submission, or invite the reviewers. Search the whole history for secrets first.

## Weak points

- One server. If it dies, the service is down and its data is lost, unless snapshots are on.
- SSH is open to the internet, because GitHub deploys through it. Keys only, no passwords.
