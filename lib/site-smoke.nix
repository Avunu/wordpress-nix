# `checks.smoke` of a site flake (moonshot v3 §6.2, the `ci / smoke` gate): the
# site's own package, booted in a NixOS VM by nixosModules.default with its
# MariaDB, as the cluster runs it. tests/module.nix tests the module; this tests
# the site: its plugins and theme load on this platform.
#
#   - `wp core install`, `wp plugin activate --all` (premium plugins unlicensed;
#     repeated while it makes progress, for Requires Plugins add-ons that sort
#     before their dependency), the site's activeTheme;
#   - the admin's first visit to /wp/wp-admin/ (200, or an activation redirect);
#   - `/`, `/wp/wp-login.php` and `/wp-json/` answer 200;
#   - the code tree cannot be written; `/app/uploads/2024/01/x.php` is 403;
#   - no PHP fatal or warning in wp-cli's output (stdout and stderr) or the
#     journal, and no permission error in the journal; a failed DNS lookup is the
#     offline VM, not the site, and is not counted.
#
# A site whose composer.lock has WooCommerce runs the woocommerce profile.
#
# Needs KVM (the `kvm` system feature): CI runs it on the kvm runners.
{
  pkgs,
  lib ? pkgs.lib,
  wordpressModule,
  # nix-devops's lib.testDisks: the VM's disk does not fsync on the build host.
  testDisks,
  # The site's package (lib.mkBedrockSite); its passthru.wordpressNix carries
  # activeTheme.
  package,
  name ? package.pname,
}:
let
  inherit (package.passthru.wordpressNix or { }) activeTheme;
  # The sizing a cluster app gives a WooCommerce site (memory_limit 384M, not 192M).
  woocommerce = package.passthru.wordpressNix.woocommerce or false;
  # A statement or nothing: the test driver's type check refuses a branch on a
  # constant.
  activateTheme = lib.optionalString (
    activeTheme != null
  ) "wp(${builtins.toJSON "theme activate ${lib.escapeShellArg activeTheme}"})";

  # The eight Bedrock salts, as the cluster's generated secret holds them.
  secrets = pkgs.writeText "${name}-smoke-env" (
    lib.concatMapStrings (k: "${k}='smoke-${lib.toLower k}-0123456789abcdef'\n") [
      "AUTH_KEY"
      "SECURE_AUTH_KEY"
      "LOGGED_IN_KEY"
      "NONCE_KEY"
      "AUTH_SALT"
      "SECURE_AUTH_SALT"
      "LOGGED_IN_SALT"
      "NONCE_SALT"
    ]
  );
in
pkgs.testers.runNixOSTest {
  name = "${name}-smoke";
  defaults = testDisks.module;

  nodes.site =
    { ... }:
    {
      imports = [ wordpressModule ];
      virtualisation.memorySize = if woocommerce then 3072 else 2048;
      environment.etc."wordpress-secrets.env" = {
        source = secrets;
        mode = "0400";
      };
      services.wordpress-nix = {
        enable = true;
        inherit package;
        profile = if woocommerce then "woocommerce" else "brochure";
        phpOptimize = false; # the clang/LTO build is not what this checks
        socketPath = "/run/wordpress/wp.sock";
        environmentFiles = [ "/etc/wordpress-secrets.env" ];
      };
    };

  testScript = ''
    import re
    import shlex

    PKG = "${package}"

    # PHP's own reports, logged ("PHP Warning:  …", stderr) or displayed ("Warning: … on
    # line N", stdout); wp-cli's own "Warning: …" lines carry no "on line".
    PHP_PROBLEM = re.compile(
        r"PHP (?:Fatal error|Warning|Parse error)"
        r"|^(?:Fatal error|Warning|Parse error): .* on line [0-9]+",
        re.MULTILINE,
    )

    # The VM has no network by design: a plugin's failed lookup of its vendor's API
    # (woo-advanced-shipment-tracking fetching api.trackship.com) is the sandbox, not
    # the site.
    OFFLINE = "php_network_getaddresses"

    def online(text):
        return "\n".join(line for line in text.splitlines() if OFFLINE not in line)

    def wp(args):
        out = site.succeed(f"runuser -u wordpress -- wp {args} 2>&1")
        found = PHP_PROBLEM.search(online(out))
        if found:
            raise AssertionError(f"wp {args}: {found.group(0)}\n{out}")
        return out.strip()

    def activate_all():
        # wp-cli activates in name order, and WordPress refuses an add-on whose
        # Requires Plugins dependency is not active yet: woo-chair-builder sorts
        # before woocommerce. `--all` only takes inactive plugins, so each pass
        # activates what the last one unblocked; fail once a pass adds nothing.
        active = None
        while True:
            status, out = site.execute("runuser -u wordpress -- wp plugin activate --all 2>&1")
            found = PHP_PROBLEM.search(online(out))
            if found:
                raise AssertionError(f"wp plugin activate --all: {found.group(0)}\n{out}")
            if status == 0:
                return
            now = site.succeed("runuser -u wordpress -- wp plugin list --status=active --format=count").strip()
            if now == active:
                raise AssertionError(f"wp plugin activate --all:\n{out}")
            active = now

    def request(path):
        return site.succeed(
            "curl -sS -o /dev/null -w '%{http_code}' --max-time 60"
            f" --unix-socket /run/wordpress/wp.sock http://localhost{shlex.quote(path)}"
        ).strip()

    start_all()
    for unit in ("wordpress-init", "mysql", "wordpress-migrate", "frankenphp"):
        site.wait_for_unit(f"{unit}.service")
    site.wait_for_file("/run/wordpress/wp.sock")

    with subtest("install, activate every plugin and the theme"):
        wp("core install --url=http://localhost --title=Smoke --admin_user=admin"
           " --admin_password=smoke_pw_123 --admin_email=admin@example.org --skip-email")
        activate_all()
        ${activateTheme}
        wp("rewrite structure /%postname%/")

    with subtest("the admin's first visit"):
        # Plugins write their defaults from admin_init on the first admin page load
        # (strong-testimonials' compat options), which a CLI install never runs.
        # stdout only: a plugin's warning on stderr is no part of the cookie.
        cookies = site.succeed("runuser -u wordpress -- wp eval " + shlex.quote(
            'foreach ([[AUTH_COOKIE, "auth"], [LOGGED_IN_COOKIE, "logged_in"]] as [$n, $s])'
            ' echo $n, "=", wp_generate_auth_cookie(1, time() + 600, $s), "; ";'
        ) + " 2>/dev/null").strip()
        out = site.succeed(
            "curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 60"
            f" -b {shlex.quote(cookies)} --unix-socket /run/wordpress/wp.sock http://localhost/wp/wp-admin/"
        ).strip()
        code, _, location = out.partition(" ")
        assert code == "200" or (code == "302" and "wp-login.php" not in location), (
            f"/wp/wp-admin/ as the admin: {out}"
        )

    with subtest("it serves"):
        for path in ("/", "/wp/wp-login.php", "/wp-json/"):
            code = request(path)
            assert code == "200", f"{path}: {code}"

    with subtest("read-only code, no PHP under uploads"):
        site.fail(f"runuser -u wordpress -- touch {PKG}/web/app/smoke-write")
        site.succeed(
            "install -d -o wordpress -g wordpress /var/lib/wordpress/uploads/2024/01"
            " && echo '<?php echo 1;' > /var/lib/wordpress/uploads/2024/01/x.php"
        )
        assert request("/app/uploads/2024/01/x.php") == "403"

    with subtest("no PHP fatal or warning, no permission error"):
        journal = online(site.succeed(
            "journalctl -o cat --no-pager -u frankenphp -u wordpress-init -u wordpress-migrate -u wordpress-cron"
        ))
        for bad in ("PHP Fatal", "PHP Warning", "Permission denied", "Read-only file system", "EACCES", "EROFS"):
            assert bad not in journal, f"{bad} in the journal:\n{journal}"
  '';
}
