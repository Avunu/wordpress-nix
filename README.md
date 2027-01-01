# wordpress-nix

Read-only WordPress sites built with Nix: each site is a stock [Roots Bedrock](https://roots.io/bedrock/) repository whose `composer.lock` Nix turns into an immutable tree, served on NixOS by [FrankenPHP](https://frankenphp.dev/) with its own MariaDB, migrate-on-deploy and a cron timer.

**Documentation:** [docs.avunu.net/wordpress-nix/](https://docs.avunu.net/wordpress-nix/). The same pages are in [`docs/`](docs/README.md), so they also read on GitHub.

## What it provides

-   **A scaffolder**, `nix run github:Avunu/wordpress-nix`, and a flake template that lay down a Bedrock site repository, or convert a legacy WordPress install into one.
-   **The site build**, `flakeModules.default` (`wordpress-nix.site`): core, wordpress.org plugins and themes from Composer, premium and custom code committed under `web/app/`, PHP 8.3 to 8.5 built ZTS with JIT, and `nix run .#relock` after a lock change.
-   **A NixOS module**, `services.wordpress-nix`: one read-only site per instance, one writable uploads directory that never runs PHP, migrations behind a verified snapshot, and journald logging with nix-devops's fields.
-   **Platform hardening** in mu-plugins injected into every build: two-factor for administrators, no update checks or executable uploads, no mail outside production, and user-enumeration protection.
-   **A devenv development shell** over the checkout, with MariaDB, Mailpit, `wp restore` and [`wp sanitize`](docs/development/sanitize.md).
-   **Site CI and updates**: the `wordpress-nix` command keeps each site's managed files to one standard, and reusable workflows gate, relock and audit it.

## Quick start

```sh
nix flake new -t github:Avunu/wordpress-nix site-mysite
cd site-mysite
sed -i 's/name = "changeme";/name = "mysite";/' flake.nix
nix run .#composer -- require --no-install wp-plugin/two-factor
nix run .#relock                 # nix/vendor-hash follows composer.lock
nix build                        # result/web is the document root
```

Then write the site's managed files (CI, Dependabot) and push it, as [Getting started](docs/getting-started.md) describes.

## Where to read more

| I want to… | Read |
| --- | --- |
| start a site | [Getting started](docs/getting-started.md), [Scaffolder](docs/reference/scaffolder.md) |
| convert a legacy WordPress site | [Convert a legacy WordPress site](docs/scaffolding/migrate.md), [The wordpress-nix CLI](docs/reference/wordpress-nix-cli.md) |
| understand the build | [The Bedrock build](docs/reference/bedrock-build.md) |
| deploy and configure a site | [The NixOS module](docs/reference/nixos-module.md), [Releases and the cluster](docs/production/releases.md) |
| set up a site's CI and dependency updates | [Site CI](docs/production/site-ci.md) |
| see the repository layout, logging and checks | [Overview](docs/README.md) |

## Development

```sh
nix develop               # PHP and Composer for work on the platform
nix flake check           # the flake checks CI runs, VM tests included (needs KVM)
```

Commits follow [Conventional Commits](https://www.conventionalcommits.org/), as `committed.toml` defines them.

## License

MIT, Copyright (c) 2026 Avunu LLC. See [LICENSE](LICENSE).
