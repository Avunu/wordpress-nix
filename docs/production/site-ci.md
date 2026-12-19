---
title: Site CI and the dependency pipeline
description: "The three reusable workflows every site repository calls, what each runs, and how dependency updates and audits reach a site."
nav_title: Site CI
order: 3
tags: [ci, dependabot, production]
updated: 2026-12-15
---

# Site CI and the dependency pipeline

Every site repository (`Avunu/site-<slug>`) runs the same three workflows, thin
callers of wordpress-nix's reusable ones, pinned to the wordpress-nix revision
the site's `flake.lock` locks. `wordpress-nix sync` (or `wordpress-init
--sync`) writes them; nobody edits them by hand.

| Site workflow | Calls | Runs on |
|---|---|---|
| `.github/workflows/ci.yml` | `site-ci.yml` | every pull request, every push to `main` |
| `.github/workflows/deps.yml` | `site-deps.yml` | every pull request (it acts on Dependabot's), pushes to `main`, every 6 hours |
| `.github/workflows/audit.yml` | `site-audit.yml` | daily and weekly |

## The managed files

A site opts in with `wordpress-nix.toml`:

```toml
[tool.wordpress-nix]
schema = 1
profile = "deployment"        # the wordpress-site profile, deployment@1.0

[tool.wordpress-nix.site]
home-url = "https://example.org"
# woocommerce = true          # default: whether composer.lock locks wp-plugin/woocommerce
# drop-plugins = ["mainwp-child/mainwp-child.php"]
# local-upload-prefixes = ["cwicly", "fonts", "wpcodebox", "fluentform"]
```

`deployment@1.0` is wordpress-nix's built-in profile for a site, a deployment
project in nix-devops's terms: everything `recommended` has except a
release flow. Its files:

| File | Module | What |
|---|---|---|
| `.github/dependabot.yml` | dependabot | Composer daily (a time between 02:00 and 05:59 hashed from the slug), grouped `wordpress-core`, `wp-plugins`, `avunu`, `php-libs`; cooldown 7 days, 1 for patches, none for core; github-actions weekly, ignoring wordpress-nix's own workflows |
| `.github/workflows/{ci,deps,audit}.yml` | ci | the callers above |
| `.github/workflows/merge.yml` | ci | only with `dependabot.merge-on-green`: calls `site-merge.yml` when `ci` or `deps` completes (below) |
| `.github/wordpress-nix.json` | site | the site's facts (`slug`, `woocommerce`, `homeUrl`, `dropPlugins`, `localUploadPrefixes`), which the workflows, the decision table and the data commands read without Python |
| `.editorconfig` | editorconfig | 4 spaces for PHP, 2 for the rest |
| `.pre-commit-config.yaml` | lint | no dumps, `auth.json` or `.env` in git; `php -l`; committed's message check |
| `committed.toml` | commits | conventional commits |
| `.gitignore`, the `site` block at its end | dev-shell | never committed: `auth.json`, `.env`, dumps; always built: `/vendor`, `web/wp`, uploads. Bedrock's own lines above it stay, plugin and theme wildcards included: the block goes last, so a wildcard in it would re-ignore the premium code the `# BEGIN wordpress-nix` lines un-ignore |

`repo-policy` makes `main` require `ci / flake`, `ci / smoke` and `ci / audit`,
with no required approval (Dependabot's pull requests must merge with no person
in the loop), squash merges only.

### merge-on-green: a private repository on GitHub Free

GitHub Free has no rulesets on private repositories, so nothing can make `main`
require the gates, and GitHub's auto-merge would merge a pull request before its
CI ran. Such a site turns GitHub's auto-merge off (`repo apply --settings-only`)
and sets:

```toml
[tool.wordpress-nix.dependabot]
auto-merge = true
merge-on-green = true

[tool.wordpress-nix.ci]
github-app = { app-id = "AVUNU_CI_APP_ID", private-key = "AVUNU_CI_PRIVATE_KEY" }
```

Then a verdict that would enable auto-merge labels the PR `merge-on-green`
instead; `disarm` removes the label from every new head of a Dependabot PR, and
`hold` removes it with the `needs-review` label. `merge.yml` runs
`site-merge.yml` whenever `ci` or `deps` completes on a pull request. It merges,
with the App's token and pinned to the head (`PUT /pulls/N/merge` with `sha`),
only an open `dependabot[bot]` PR onto `main`, labelled `merge-on-green`, whose
head is the commit the run completed on, once `ci / flake`, `ci / smoke` and
`ci / audit` succeeded there, no check run on that head is still running (`deps`'
own among them, so the label is that head's verdict), none failed, and no commit
status is failing. Without the App nothing is merged; the PR waits for a person.

## The gates (`site-ci.yml`)

| Check | Runner | What |
|---|---|---|
| `ci / flake` | `[self-hosted, nixos]` | every check of the site flake but `smoke`: `composer-validate`, `vendor-hash`, `build` and any the site adds; no tracked `*.sql`, `auth.json` or `.env`. On a push to `main`, the vendor tree is uploaded to the cache |
| `ci / smoke` | `[self-hosted, linux, x64, kvm]` | `checks.smoke`: the package in a NixOS VM with MariaDB; `wp core install`, every plugin activated, the theme, `/`, `/wp/wp-login.php`, `/wp-json/`; a read-only code tree; PHP under uploads refused; no PHP warning or permission error |
| `ci / audit` | `[self-hosted, nixos]`, networked steps | `composer audit --locked --no-dev`; `nix run .#verify-wp-checksums`; when `WORDFENCE_API_KEY` is set, `nix run .#wordpress-nix -- audit --base-rev <merge-base>` (Wordfence: only what the change introduces fails; without the key, a warning) |
| `ci / premium-diff` | `[self-hosted, nixos]` | advisory: warnings on `eval`, `base64_decode`, `gzinflate`, `create_function`, `assert($…)`, outbound PHP URLs and long opaque strings that a change adds to committed code |

A pull request from a fork runs on `ubuntu-latest`.

## A Composer pull request, end to end (`site-deps.yml`)

1. Dependabot opens `fix(deps): bump the wp-plugins group …`, changing
   `composer.json` and `composer.lock`. `disarm` turns off any auto-merge an
   earlier head enabled.
2. `relock-plan` (the caller's runner, no write token) runs `nix run .#relock`
   on the PR's head and uploads the patch.
3. `relock-push` (`ubuntu-latest`) installs wordpress-nix-tools from the
   integration branch's pinned wordpress-nix, hash-locked, then, before the App's
   token exists:
   - `wordpress-nix ci apply-relock-patch`: the patch touches `nix/vendor-hash`
     only, a regular file;
   - `wordpress-nix ci verify-relock` against the PR's merge-base (below);
   - `wordpress-nix ci verdict`, the decision table.

   It pushes `chore(deps): relock vendor hash [dependabot skip]` with the App's
   token, and enables auto-merge for that commit only when the lock is `ok` and
   the verdict is `relock`. Otherwise the PR is labelled `needs-review` with
   auto-merge off.
4. CI runs on the new head (an App's push starts it): flake, smoke, audit.
5. GitHub merges it once the required checks pass (under merge-on-green,
   `site-merge.yml` does). The merge, made by the App,
   pushes to `main`, whose `ci / flake` uploads the vendor tree to the cache.
6. The cluster's Worker dispatches `flake-update.yml` in cluster-ovh-01 (see
   [Releases and the cluster](releases.md)).

A github-actions PR needs no relock: `auto-merge` enables auto-merge (third-party
actions) or closes it (wordpress-nix's own workflows, which move only through
the rollout). `hold` turns auto-merge off on any head no job reached a verdict on.

### `verify-relock`: the URL names the same package and version

frappe-nix's rule, never a host allowlist. For every package `composer.lock`
adds or changes:

| Package | Its `dist.url` must be |
|---|---|
| `wp-plugin/<s>`, `wp-theme/<s>` | `https://downloads.wordpress.org/{plugin,theme}/<s>.<version>.zip` (and the svn source wordpress.org's for `<s>`) |
| `roots/wordpress-no-content` | `https://downloads.w.org/release/wordpress-<version>-no-content.zip` (or the same path on downloads.wordpress.org), with the lock's `shasum` |
| anything else (Packagist) | `https://api.github.com/repos/<o>/<r>/zipball/<ref>` or `https://codeload.github.com/<o>/<r>/legacy.zip/<ref>`, where `<o>/<r>` is `source.url`'s and `<ref>` is `source.reference` |

A mismatch is a `reject`: nothing is pushed and the PR is held. That is a
wordpress.org or core URL naming another slug, version or host, a core dist
without its `shasum`, or a Packagist package from GitHub whose dist is not its
source's own zipball (another owner, repository, reference or host). A
Packagist package not on GitHub at all (its source on GitLab or Bitbucket, a
`path` or `artifact` dist) is another host, which plan §4.4 sends to
`needs-review`: the relock is pushed, CI runs on the real change, and a person
reads it. So is a package the lock adds or removes. `nix/vendor-hash` must be
one SRI hash, never `lib.fakeHash`.

It also gives the §6.4 rows the version change decides, read from the base's and
the head's versions (the first number major, the second minor), as
`needs-review`: a `roots/wordpress*` minor or major, any major, and a
`wp-plugin/woocommerce*` minor where the head's `.github/wordpress-nix.json` says
`woocommerce: true`.

### The decision table

Every Composer PR is relocked (`verify_relock` then gives the rows the version
change decides, above), so a major is reviewed on a head whose vendor hash is
current rather than failing `ci / flake` on a stale one.

| Change | Verdict |
|---|---|
| `roots/wordpress*` patch | relock, then auto (no cooldown) |
| `roots/wordpress*` minor or major | relock, then review (until previews smoke-test it) |
| any major | relock, then review |
| `wp-plugins` group, minor or patch | relock, then auto |
| `wp-plugin/woocommerce*` minor on a site whose `woocommerce` is true | relock, then review |
| `php-libs` group, minor or patch | relock, then auto |
| `avunu/*` | relock, then auto |
| a new or removed package, a package off GitHub | relock, then review |
| a `verify-relock` reject | held: nothing is pushed |
| github-actions, `Avunu/wordpress*` | close (moves through the rollout) |
| github-actions, other | auto |

Auto-merge still waits for every required check. A vulnerability fix is an
operator's: `composer update wp-plugin/<x>` and `nix run .#relock` on a
`security/<x>` branch, which bypasses Dependabot's cooldown; every gate applies.

## The scheduled audits (`site-audit.yml`)

| Job | When | What |
|---|---|---|
| `vulnerabilities` | daily, when `WORDFENCE_API_KEY` is set | `wordpress-nix audit`; one issue, *Vulnerable packages* (label `security`), updated while there are findings, closed when there are none |
| `vendor-rebuild` | weekly | `nix build --rebuild .#vendor`; a mismatch under an unchanged lock opens *Vendor hash drift* (`security`). Never relock it: a registry served different bytes for a locked version |
| `cluster-compat` | daily, not required | the site built with the wordpress-nix and nixpkgs cluster-ovh-01 pins (`--override-input`), read from its `flake.lock` with the App's token on a hosted runner |

## Secrets, variables, runners

Named per the frappe-nix contract. `wordpress-nix repo apply` provisions them;
`APP_ID`, `APP_PRIVATE_KEY`, `WORDPRESS_NIX_CACHE_READ_TOKEN`,
`WORDPRESS_NIX_CACHE_URL` and `WORDFENCE_API_KEY` are both **org Actions
secrets and org Dependabot secrets**, scoped to `site-*` repositories: a run on
Dependabot's own head sees only Dependabot secrets, a run on an App-pushed head
only Actions secrets.

| Name | Kind | Used by |
|---|---|---|
| `APP_ID`, `APP_PRIVATE_KEY` (or the names `ci.github-app` gives; the ID may be an Actions variable) | secret (Actions + Dependabot) | relock-push, auto-merge, update-branches, site-merge; site-audit's cluster read |
| `WORDPRESS_NIX_CACHE_READ_TOKEN` | secret (Actions + Dependabot), Cachix only | every nix job |
| `WORDPRESS_NIX_CACHE_TOKEN` | secret (Actions only), Cachix only | `ci / flake` on a push to `main` |
| `WORDPRESS_NIX_CACHE_URL` | secret (Actions + Dependabot), niks3 only | every nix job reads the cache at this URL, its read credential; `ci / flake` pushes to it on a push to `main`, and fails without it. Optional for reading when the site flake's `nixConfig` lists the cache |
| `WORDFENCE_API_KEY` | secret (Actions + Dependabot), optional | `ci / audit`, `vulnerabilities` (as `wordpress-nix audit`'s `WORDPRESS_NIX_WORDFENCE_KEY`) |
| `WORDPRESS_NIX_CACHE` | variable | `cachix:<name>` before the cluster is live, then `niks3:<audience>`, the cluster's niks3 cache's push audience (`avc cache show` prints it, e.g. `niks3:https://cache.example.com/acme`) |
| `WORDPRESS_NIX_CACHE_KEY` | variable, niks3 only | the cache's public key, `<name>:<base64>`; optional when the site flake's `nixConfig` lists it |

### The niks3 cache and `id-token: write`

A niks3 cache takes no write token: `ci / flake` pushes the vendor tree with the
job's GitHub OIDC token (nix-devops's `nix-cache` action), and the cache's push
rule accepts it only from the site repository's pushes to `main`. So site-ci's
`flake` job asks for `id-token: write`, and GitHub refuses to start a reusable
workflow whose jobs ask for more than the caller grants: the site's `ci.yml`
must grant it. `wordpress-nix sync` writes it; a hand-written caller needs:

```yaml
jobs:
  ci:
    permissions:
      contents: read
      id-token: write # site-ci's flake pushes to the niks3 cache with its OIDC token
    uses: Avunu/wordpress-nix/.github/workflows/site-ci.yml@<sha> # vX.Y.Z
```

Reading needs no token. Every nix job sets `accept-flake-config`, so a site
flake whose `nixConfig` lists the cache (`extra-substituters`,
`extra-trusted-public-keys`) is read without `WORDPRESS_NIX_CACHE_URL` or
`WORDPRESS_NIX_CACHE_KEY`; the URL is a read credential, so a public site
repository keeps it in the secret instead. A self-hosted runner's Nix uses such
a substituter only for a trusted user (`nix.settings.trusted-users`) or one its
daemon lists in `trusted-substituters`.

Runners are nixos-dev-host's org runners: `[self-hosted, nixos]` for the
sandboxed checks and the audits, `[self-hosted, linux, x64, kvm]` for the smoke
VM. Never a production node. Every job that can hold the App's key runs on
`ubuntu-latest`.

## The fixture site (M5a)

`Avunu/site-fixture` proves the pipeline before any real site depends on it. It
holds no licensed code, and uses a private Cachix cache through
`WORDPRESS_NIX_CACHE` until the cluster's niks3 cache is live. Its content is the
template's output:

```sh
nix flake new -t github:Avunu/wordpress-nix site-fixture && cd site-fixture
sed -i 's/name = "changeme";/name = "fixture";/' flake.nix
git init -b main && git remote add origin git@github.com:Avunu/site-fixture.git
git add -A && nix flake lock
nix run .#wordpress-nix -- sync --write   # the callers, pinned to the locked wordpress-nix
nix run .#relock && nix flake check --no-pure-eval
git add -A && git commit -m "feat: the fixture site"
```

Then, by hand (M5a's exit criteria in the v3 plan):

1. Create the private repository and push; run `wordpress-nix repo apply`
   (auto-merge, squash only, the `main` ruleset requiring the three gates,
   secret scanning) and provision the secrets and the variable above.
2. Make sure the org runners carry the `nixos` and `kvm` labels.
3. Wait for Dependabot's first Composer PR, or pin an older `wp-plugin/*` to
   provoke one; it must relock, auto-merge and upload to the cache with no
   person acting. Likewise a github-actions PR and a `php-libs` group PR.
4. Refusals: push a branch whose `composer.lock` names a foreign dist host for a
   `wp-plugin/*`, and one whose Packagist dist owner differs from its source;
   `verify-relock` must refuse both (selftest-scaffold covers the first offline
   of GitHub).
5. Lock a known-vulnerable plugin version: `ci / audit` fails on the PR, and
   `site-audit`'s daily run opens the *Vulnerable packages* issue.
6. Settle whether Dependabot needs a credential-less `registries:` entry for WP
   Packages.
