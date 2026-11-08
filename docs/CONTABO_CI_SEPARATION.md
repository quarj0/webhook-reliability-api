# Separate Contabo runner for unprivileged CI

Hookstride uses two **different runner registrations and Unix accounts**:

- `gha-hookstride` / label `contabo-hookstride`: trusted `main` production image build, Coolify deployment, and published CLI release operations. It must never run feature-branch code.
- `gha-hookstride-ci` / label `contabo-hookstride-ci`: tests, frontend builds, integration, CLI validation, and `backend-dev` rootless Docker smoke checks. No Coolify secrets or PyPI publishing permissions.

**Do not just add the CI label to the existing production runner.** Two Linux users on one VPS offer some separation, but not the security of separate disposable VMs. Prefer a separate CI VM with restricted network access when possible. On a shared VPS, restrict the CI account from production data, root-owned resources, daemon sockets and internal services.

## New CI runner installation

From the administrator's SSH account, create a separate, unprivileged Linux user if it does not already exist:

```bash
sudo useradd --create-home --shell /bin/bash gha-hookstride-ci
sudo passwd -l gha-hookstride-ci
sudo chmod 700 /home/gha-hookstride-ci
sudo -iu gha-hookstride-ci
mkdir -p ~/actions-runner && cd ~/actions-runner
```

In the private GitHub repository, open **Settings → Actions → Runners → New self-hosted runner**, select Linux x64 and run the **current GitHub-provided download and extract instructions** in this new directory (as `gha-hookstride-ci`, not as root). Then configure this as a **new runner registration**, using the registration token privately:

```bash
read -rs -p 'GitHub runner registration token: ' RUNNER_TOKEN; echo
./config.sh --url https://github.com/quarj0/webhook-reliability-api \
  --token "$RUNNER_TOKEN" --name contabo-hookstride-ci-01 \
  --labels contabo-hookstride-ci --work _work --unattended
unset RUNNER_TOKEN
```

Exit to the administrator account and install the **new** service:

```bash
cd /home/gha-hookstride-ci/actions-runner
sudo ./svc.sh install gha-hookstride-ci
sudo ./svc.sh start
sudo ./svc.sh status
```

Verify the GitHub runner list shows the existing `contabo-hookstride` and the **separate** `contabo-hookstride-ci` runner as online. Verify `gha-hookstride-ci` is not in the `docker` or `sudo` group and cannot access `/var/run/docker.sock`, the original runner's working directory, or production credentials.

## Rootless Docker for dev egress smoke checks

This new account needs `git`, Node/Python setup via GitHub Actions, Chromium's system libraries, and the Docker CLI/Compose plugin. The `backend-dev` Docker job uses a private temporary *rootless* daemon, not the production Docker socket. Host admin must ensure the rootless Docker prerequisites exist for the new account, with nonoverlapping `/etc/subuid` and `/etc/subgid` ranges:

```bash
sudo loginctl enable-linger gha-hookstride-ci
sudo systemctl start "user@$(id -u gha-hookstride-ci).service"
grep '^gha-hookstride-ci:' /etc/subuid /etc/subgid
```

If mappings are absent, provision distinct user namespace ranges without reusing those assigned to `gha-hookstride`. Confirm `dockerd-rootless.sh`, `rootlesskit`, `slirp4netns`, `newuidmap` and `newgidmap` are available. The rootless builder script checks which account is running each mode.

## Review and merge policy

All pushes **within the base repository**, including branches pushed by collaborators with write access, run eligible checks on the CI runner. Untrusted fork pull requests must not run on the production runner. Do not merge external fork changes without separately verified tests, a code review and branch protection requirements for successful checks on the exact head SHA.

GitHub Actions branch concurrency cancels superseded *new* runs. Older runs queued before the concurrency setting existed may need manual cancellation. Keep CI and launch PRs unmerged until checks for the latest revision succeed and current Codex findings are resolved.
