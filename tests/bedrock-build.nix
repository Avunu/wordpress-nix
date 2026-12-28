# lib/mk-bedrock-site.nix over tests/fixtures/bedrock-site: stock Bedrock
# 1.32.0 whose composer.lock resolves from a local Composer `artifact`
# repository (tests/fixtures/bedrock-site/artifacts, make-artifacts.py), so
# nothing here reaches the network. The two Composer plugins and the
# roots/wordpress metapackage are the real upstream packages; core, the
# plugin, the theme and the PSR-4 library are small stand-ins.
#
#   bedrock-build          the package: autoloader files, InstalledVersions,
#                          web/wp/wp-includes/version.php, committed code beside
#                          Composer's (not nested), platform mu-plugins, the
#                          runtime symlinks, vendor-src; the autoloader resolves
#                          a vendor class; the vendor FOD lacks installed.php and
#                          InstalledVersions.php, so the install hook wrote them.
#   bedrock-build-rebuild  the vendor FOD built a second time under another
#                          name, against the same committed hash: a stable hash
#                          over two clean builds.
#   bedrock-build-collision  a committed plugin named like a Composer package
#                          fails the build.
#   bedrock-build-eval     passthru: the WordPress version from composer.lock.
#   bedrock-build-package-dotenv  a Composer package's .env.testing and
#                          .env.local.example are dropped, not a build failure.
#   bedrock-build-shebang  an executable package file's `#!/usr/bin/env php`
#                          is left as published, not patched to a store path.
#   bedrock-build-lint-warning  committed PHP with a compile warning (a private
#                          __wakeup) builds.
#   bedrock-build-lint-error  committed PHP that does not parse fails, naming
#                          the file, though other files share its lint batch.
{
  pkgs,
  checks,
  # mkBedrockSite over the fixture, with composerRepositoryPaths = [ "artifacts" ],
  # productionOnlyPlugins = [ "fixture-plugin" ], activeTheme = "fixture-theme".
  site,
  # The same with writablePluginPaths: one the plugin has, and one of no plugin.
  stateSite,
  stateMissing,
}:
let
  inherit (pkgs) lib;

  # The FOD's store path is its name and its hash, so another name is another
  # build from scratch, which must land on the same committed hash.
  rebuilt = site.vendor.overrideAttrs { name = "bedrock-fixture-rebuild-composer-vendor-0"; };

  # The committed premium plugin step-aside (preBuild) must not paper over a
  # real clash: a committed directory named like a Composer-installed plugin.
  collision = site.overrideAttrs (old: {
    postConfigure = old.postConfigure + ''
      mkdir -p web/app/plugins/fixture-plugin
      echo '<?php' > web/app/plugins/fixture-plugin/fixture-plugin.php
    '';
  });

  # rank-math, give and kadence-blocks ship these from the registry.
  packageDotenv = site.overrideAttrs (old: {
    postBuild = old.postBuild + ''
      touch web/app/plugins/fixture-plugin/.env.testing web/app/plugins/fixture-plugin/.env.local.example
    '';
  });

  # give bundles stripe-php's update_certs.php, executable, with this shebang.
  shebang = site.overrideAttrs (old: {
    postBuild = old.postBuild + ''
      printf '#!/usr/bin/env php\n<?php\n' > web/app/plugins/fixture-plugin/cli.php
      chmod +x web/app/plugins/fixture-plugin/cli.php
    '';
  });

  # More committed files, as if in the repository: the lint runs first thing
  # in postConfigure, over the unpacked tree.
  withCommitted =
    files:
    site.overrideAttrs {
      preConfigure = lib.concatStrings (
        lib.mapAttrsToList (path: text: ''
          mkdir -p "$(dirname ${path})"
          cp ${pkgs.writeText "committed.php" text} ${path}
        '') files
      );
    };

  lintWarning = withCommitted {
    "web/app/plugins/committed-premium/legacy.php" = ''
      <?php
      class Legacy_Singleton { private function __wakeup() {} }
    '';
  };

  lintError = withCommitted {
    "web/app/plugins/committed-premium/a-fine.php" = "<?php echo 1;\n";
    "web/app/plugins/committed-premium/broken.php" = "<?php\n$x = $phone{0};\n";
  };

  php = lib.getExe pkgs.php84;
in
{
  bedrock-build = checks.script "bedrock-build" { tools = [ pkgs.diffutils ]; } ''
    fail() { echo "FAIL: $*" >&2; exit 1; }
    pkg=${site}
    vendor=${site.vendor}

    for f in vendor/autoload.php vendor/composer/autoload_real.php \
             vendor/composer/installed.php vendor/composer/InstalledVersions.php \
             web/wp/wp-includes/version.php web/index.php web/wp-config.php \
             config/application.php; do
      [ -f "$pkg/$f" ] || fail "$f is missing from the package"
    done
    grep -q "wp_version = '7.1.5'" "$pkg/web/wp/wp-includes/version.php" || fail "core is not 7.1.5"

    # The FOD drops both files; the package has them, so the install hook's
    # offline `composer install` wrote them (docs/reference/bedrock-build.md).
    [ ! -e "$vendor/vendor/composer/installed.php" ] || fail "the FOD kept installed.php"
    [ ! -e "$vendor/vendor/composer/InstalledVersions.php" ] || fail "the FOD kept InstalledVersions.php"
    [ -d "$vendor/web/wp" ] || fail "the FOD lost web/wp"

    # Composer's and the repository's code side by side, nothing nested.
    for d in web/app/plugins/fixture-plugin web/app/plugins/committed-premium \
             web/app/themes/fixture-theme web/app/mu-plugins/bedrock-disallow-indexing; do
      [ -d "$pkg/$d" ] || fail "$d is missing"
    done
    for d in web/app/plugins/plugins web/app/themes/themes web/app/mu-plugins/mu-plugins; do
      [ ! -e "$pkg/$d" ] || fail "$d: an installer path was nested into the committed one"
    done
    [ -f "$pkg/web/app/mu-plugins/bedrock-autoloader.php" ] || fail "Bedrock's own mu-plugin is gone"
    for m in platform-environment platform-nonce platform-user-enumeration; do
      [ -f "$pkg/web/app/mu-plugins/$m.php" ] || fail "platform mu-plugin $m.php was not injected"
    done

    # Runtime state outside the store; no secrets or VCS state in it.
    [ "$(readlink "$pkg/web/app/uploads")" = /var/lib/wordpress/uploads ] || fail "uploads is not the state link"
    [ "$(readlink "$pkg/.env")" = /run/wordpress/bedrock.env ] || fail ".env is not the runtime link"
    [ ! -e "$pkg/web/app/cache" ] && [ ! -e "$pkg/web/app/upgrade" ] || fail "cache/upgrade left in the store tree"
    [ ! -e "$pkg/.env.example" ] || fail ".env.example reached the package"
    [ ! -e "$pkg/nix" ] || fail "nix/ reached the package"

    # The FOD is a runtime reference of the package.
    [ "$(cat "$pkg/share/wordpress-nix/vendor-src")" = "$vendor" ] || fail "vendor-src does not name the FOD"

    # The autoloader resolves a library that only a WordPress plugin requires (as
    # wp-cloud-files does the AWS SDK), and Composer's runtime API knows the locked core.
    said=$(cd "$pkg" && ${php} -n -r '
      require "vendor/autoload.php";
      echo \Fixture\Greeting\Greeting::hello(), "|";
      echo \Composer\InstalledVersions::getPrettyVersion("roots/wordpress-no-content");
    ')
    [ "$said" = "hello from the vendor tree|7.1.5" ] || fail "autoloader: got '$said'"
    echo "bedrock-build: ok"
  '';

  bedrock-build-rebuild = checks.script "bedrock-build-rebuild" { tools = [ pkgs.diffutils ]; } ''
    diff -r ${site.vendor} ${rebuilt}
    echo "bedrock-build-rebuild: two builds, one hash"
  '';

  bedrock-build-collision = checks.script "bedrock-build-collision" { } ''
    grep -q 'collides with a Composer package of the same name' \
      ${pkgs.testers.testBuildFailure collision}/testBuildFailure.log
  '';

  bedrock-build-package-dotenv = checks.script "bedrock-build-package-dotenv" { } ''
    pkg=${packageDotenv}
    [ -d "$pkg/web/app/plugins/fixture-plugin" ] || { echo "FAIL: fixture-plugin is missing" >&2; exit 1; }
    if find "$pkg/" -name '.env*' ! -path "$pkg/.env" | grep .; then
      echo "FAIL: a package dotenv file reached the store tree" >&2; exit 1
    fi
    echo "bedrock-build-package-dotenv: ok"
  '';

  bedrock-build-shebang = checks.script "bedrock-build-shebang" { } ''
    head -n1 ${shebang}/web/app/plugins/fixture-plugin/cli.php | grep -qx '#!/usr/bin/env php' \
      || { echo "FAIL: the package file's shebang was rewritten" >&2; exit 1; }
    echo "bedrock-build-shebang: ok"
  '';

  # A site whose plugin writes in its own directory (flake.nix's stateSite).
  bedrock-build-plugin-state = checks.script "bedrock-build-plugin-state" { } ''
    link=${stateSite}/web/app/plugins/fixture-plugin/log
    [ "$(readlink "$link")" = /var/lib/wordpress/uploads/plugin-state/fixture-plugin/log ]
    [ -d ${stateSite}/share/wordpress-nix/plugin-state/fixture-plugin/log ]
    grep -q 'the site has no such plugin' \
      ${pkgs.testers.testBuildFailure stateMissing}/testBuildFailure.log
    echo "bedrock-build-plugin-state: ok"
  '';

  bedrock-build-lint-warning = checks.script "bedrock-build-lint-warning" { } ''
    [ -f ${lintWarning}/web/app/plugins/committed-premium/legacy.php ]
    echo "bedrock-build-lint-warning: ok"
  '';

  bedrock-build-lint-error = checks.script "bedrock-build-lint-error" { } ''
    log=${pkgs.testers.testBuildFailure lintError}/testBuildFailure.log
    grep -q 'Parse error: .*committed-premium/broken.php' "$log"
    grep -q 'committed PHP under web/app does not parse' "$log"
    echo "bedrock-build-lint-error: ok"
  '';

  bedrock-build-eval = checks.eval "bedrock-build-eval" {
    expected = {
      wordpressVersion = "7.1.5";
      productionOnlyPlugins = [ "fixture-plugin" ];
      activeTheme = "fixture-theme";
      woocommerce = false;
      version = "7.1.5";
    };
    actual = {
      inherit (site.passthru.wordpressNix)
        wordpressVersion
        productionOnlyPlugins
        activeTheme
        woocommerce
        ;
      inherit (site) version;
    };
  };
}
