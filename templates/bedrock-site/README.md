# changeme

A WordPress site on [wordpress-nix](https://github.com/Avunu/wordpress-nix): stock
[Roots Bedrock](https://roots.io/bedrock/), built by Nix from `composer.lock`
and served read-only.

- wordpress.org plugins and themes, and core, are Composer packages
  (`wp-plugin/*`, `wp-theme/*` from WP Packages; `roots/wordpress`).
- Premium and custom code is committed under `web/app/{plugins,themes,mu-plugins}/<slug>/`,
  each directory whitelisted in the managed block of `.gitignore`.
- `nix/vendor-hash` is the hash of everything Composer installs. After any
  change to `composer.lock`, run `nix run .#relock` and commit both.

```sh
nix flake lock                        # once, after `nix flake init`
nix run .#wordpress-nix -- sync --write   # the managed files: CI callers, Dependabot, ...
composer update --no-install          # or: composer require wp-plugin/<slug>
nix run .#relock                      # rewrites nix/vendor-hash
nix build                             # the site: result/web is the document root
nix flake check --no-pure-eval        # composer-validate, vendor-hash, build, smoke (KVM)
nix run .#verify-wp-checksums         # the build against wordpress.org (network)
```

`wordpress-nix.toml` opts the site into wordpress-nix's standards (the
`deployment` profile): `.github/` (Dependabot, the `ci`, `deps` and `audit`
workflows), `.editorconfig`, `.pre-commit-config.yaml` and `committed.toml` are
rendered by `wordpress-nix sync` and never edited by hand. Dependabot's Composer
PRs are relocked, checked and merged by the `deps` workflow.

## Developing

The dev shell (direnv loads it through `.envrc`; by hand,
`nix develop --no-pure-eval`) runs the site the way production does, over this
checkout, with `WP_ENV=development` (file modifications allowed):

```sh
composer install                      # core, plugins and vendor/ into the tree
devenv up                             # FrankenPHP + MariaDB + Mailpit
wp restore                            # the newest dev-restore dump of the site
wp-admin-user                         # a local administrator
wp sanitize                           # take the people out, before a copy goes to anyone
```

Secrets a plugin needs locally (`S3_KEY`, ...) go in `.env`, which the shell
writes once with fresh salts and git ignores.
