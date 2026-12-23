import json

import pytest

from wordpress_nix_tools.common import data
from wordpress_nix_tools.wordpress_init import args as argsmod
from wordpress_nix_tools.wordpress_init import classify, composer_json, gitignore, template
from wordpress_nix_tools.wordpress_init.args import UsageError, parse_args
from wordpress_nix_tools.wordpress_init.config import InitConfig
from wordpress_nix_tools.wordpress_init.presets import load as load_presets
from wordpress_nix_tools.wordpress_init.state import Item, Run, normalize_name


def run_for(tmp_path, repo, **kw) -> Run:
    st = Run(
        args=parse_args(kw.pop("argv", [])),
        config=InitConfig(template=str(repo / "templates" / "bedrock-site"), data=str(repo / "data")),
        presets=load_presets(),
    )
    st.root = tmp_path
    st.php = "php84"
    st.name = "fixture"
    for k, v in kw.items():
        setattr(st, k, v)
    return st


def test_args_shared_flags():
    a = parse_args(["--migrate", "-y", "--skip-lock", "--commit=feat: x", "--name", "s", "--home-url=https://x", "d"])
    assert (a.mode, a.assume_yes, a.skip_lock, a.commit, a.commit_msg, a.name, a.home_url, a.target) == (
        "migrate",
        True,
        True,
        True,
        "feat: x",
        "s",
        "https://x",
        "d",
    )


def test_args_repeated_and_accept_modified():
    a = parse_args(["--keep-plugin", "a", "--keep-plugin=b", "--accept-modified", "x:vendor"])
    assert a.keep_plugins == ["a", "b"]
    assert a.accepted() == {"x": "vendor"}
    with pytest.raises(UsageError) as e:
        parse_args(["--accept-modified", "x:delete"])
    assert e.value.code == 1


def test_args_usage_codes():
    with pytest.raises(UsageError) as e:
        parse_args(["--bogus"])
    assert e.value.code == 1
    with pytest.raises(UsageError) as e:
        parse_args(["--sync", "--bogus"])
    assert e.value.code == 2
    with pytest.raises(UsageError):
        parse_args(["--php", "php82"])


def test_usage_lists_every_documented_flag(repo):
    doc = (repo / "docs" / "reference" / "scaffolder.md").read_text()
    for flag in ("--home-url", "--keep-salts", "--accept-modified", "--no-loosen", "--survey", "--dump", "--strict"):
        assert flag in argsmod.USAGE
        assert flag in doc


def test_normalize_name():
    assert normalize_name("site-ExamplePainting.com") == "examplepainting-com"
    assert normalize_name("___") == "site"


def test_headers():
    text = "<?php\n/**\n * Plugin Name: Akismet\n * Version: 5.3\n * Update URI: false\n */"
    h = classify.headers(text, classify.PLUGIN_KEYS)
    assert h == {"Plugin Name": "Akismet", "Version": "5.3", "Update URI": "false"}


def test_author_matches():
    assert classify.author_matches("<a href='x'>Automattic</a>", "Automattic - Anti-spam Team")
    assert not classify.author_matches("Avunu", "Bagus")
    assert classify.author_matches("", "Anyone")


def test_drop_reason():
    assert data.drop_reason("mainwp-child")
    assert data.drop_reason("xcloud-anything")
    assert data.drop_reason("jwt-auth") is None


def test_gitignore_block_is_derived_and_idempotent(tmp_path):
    (tmp_path / "web/app/plugins/premium").mkdir(parents=True)
    (tmp_path / "web/app/plugins/akismet").mkdir(parents=True)
    (tmp_path / "web/app/plugins/single.php").write_text("<?php")
    (tmp_path / "web/app/mu-plugins/custom").mkdir(parents=True)
    (tmp_path / "composer.json").write_text(
        json.dumps({"require": {"wp-plugin/akismet": "5.3", "wp-theme/astra": "4.0"}})
    )
    lines = gitignore.block_lines(tmp_path)
    assert lines == [
        "/.wordpress-nix-backup/",
        "!web/app/plugins/premium/",
        "!web/app/plugins/single.php",
        "!web/app/mu-plugins/custom/",
        "web/app/themes/astra/",
    ]
    once = gitignore.with_block("web/wp\n", lines)
    assert once.startswith("web/wp\n\n# BEGIN wordpress-nix (managed)")
    assert gitignore.with_block(once, lines) == once
    with pytest.raises(ValueError):
        gitignore.with_block("# BEGIN wordpress-nix (managed)\nx\n", lines)


def test_template_flake_render(repo, tmp_path):
    st = run_for(tmp_path, repo, development_only=["wpcodebox2"], active_theme="cwicly", php="php85")
    text = template.render_flake((repo / "templates/bedrock-site/flake.nix").read_text(), st)
    assert 'name = "fixture";' in text
    assert 'php = "php85";' in text
    assert 'developmentOnlyPlugins = [ "wpcodebox2" ];' in text
    assert 'activeTheme = "cwicly";' in text
    # release-please's marker moves the template's tag; a site never carries it.
    assert "x-release-please" not in text
    assert 'inputs.wordpress-nix.url = "github:Avunu/wordpress-nix/v' in text


@pytest.mark.parametrize("url", ["github:Avunu/wordpress", "github:Avunu/wordpress-nix", "github:Avunu/wordpress/v2"])
def test_v2_flake_is_found_under_the_old_and_new_repo_name(url):
    from wordpress_nix_tools.wordpress_init import detect

    flake = f'{{ inputs.wordpress-nix.url = "{url}"; outputs = i: i.wordpress-nix.lib.mkFlake {{ inherit i; }} {{ }}; }}'
    assert detect.is_v2_flake(flake)
    assert not detect.is_wordpress_nix_flake(flake)


def test_dependabot_time_is_stable_and_early():
    t = template.dependabot_time("examplepainting")
    assert t == template.dependabot_time("examplepainting")
    assert "00:00" <= t <= "05:55"


def test_composer_reconcile(repo, tmp_path):
    st = run_for(tmp_path, repo, mode="migrate", wp_version="6.8.3")
    st.staging = template.render_template(st)
    st.items = [
        Item(kind="plugin", name="akismet", disp="composer", package="wp-plugin/akismet", constraint="5.3"),
        Item(kind="plugin", name="wp-cloud-files", disp="avunu", package="avunu/wp-cloud-files", constraint="^0.6"),
        Item(kind="theme", name="cwicly", disp="commit"),
    ]
    composer_json.reconcile(st)
    doc = json.loads((tmp_path / "composer.json").read_text())
    req = doc["require"]
    assert doc["name"] == "avunu/site-fixture"
    assert req["roots/wordpress"] == "6.8.3"
    assert req["wp-plugin/akismet"] == "5.3"
    assert req["avunu/wp-cloud-files"] == "^0.6"
    assert "wp-plugin/two-factor" in req
    assert "wp-theme/twentytwentyfive" not in req
    assert list(req)[0] == "php"
    assert doc["config"]["platform"]["php"] == "8.4"
    wp = next(r for r in doc["repositories"] if r["url"] == composer_json.WP_PACKAGES)
    assert wp["only"] == ["wp-plugin/*", "wp-theme/*"]
    before = (tmp_path / "composer.json").read_text()
    composer_json.reconcile(st)
    assert (tmp_path / "composer.json").read_text() == before
    assert composer_json.loosen(tmp_path)
    loose = json.loads((tmp_path / "composer.json").read_text())["require"]
    assert loose["wp-plugin/akismet"] == "^5.3"
    assert loose["roots/wordpress"] == "6.8.3"
    assert not composer_json.loosen(tmp_path)


def test_only_guard_added_when_missing():
    doc = {"repositories": [{"type": "composer", "url": "https://example.org"}]}
    composer_json.ensure_only_guard(doc)
    assert doc["repositories"][0]["url"] == composer_json.WP_PACKAGES


def test_suspicious_scan(tmp_path):
    (tmp_path / "a.php").write_text("<?php eval(base64_decode('x'));")
    (tmp_path / "b.php").write_text("<?php echo 1;")
    assert classify.scan_suspicious(tmp_path) == ["a.php"]


def test_plan_runs_the_adopt_check(tmp_path, repo, monkeypatch, capsys):
    from wordpress_nix_tools import repo_adopt
    from wordpress_nix_tools.wordpress_init import plan

    st = run_for(tmp_path, repo)
    asked = []

    def decide(self, org, slug):
        asked.append((org, slug, self.cwd))
        return repo_adopt.Decision("replace", f"{org}/site-{slug}", ["its history holds backup.sql"])

    monkeypatch.setattr(repo_adopt.Adopter, "decide", decide)
    assert plan.adopt_check(st) == "Avunu/site-fixture: replace — its history holds backup.sql"
    assert asked == [("Avunu", "fixture", str(tmp_path))]

    def offline(self, org, slug):
        raise OSError("cloning Avunu/site-fixture: could not resolve host")

    monkeypatch.setattr(repo_adopt.Adopter, "decide", offline)
    note = plan.adopt_check(st)
    assert note.startswith("unavailable (cloning") and "repo adopt fixture --check" in note


def test_registry_reads_both_p2_shapes():
    from wordpress_nix_tools.wordpress_init import wporg

    bodies = {
        # WP Packages keys a package's versions by version string.
        "https://repo.wp-packages.org/p2/wp-plugin/keyed.json": {
            "packages": {"wp-plugin/keyed": {"4.6": {"version": "4.6"}, "4.7": {"name": "wp-plugin/keyed"}}}
        },
        # Packagist's p2: a list of version objects.
        "https://repo.wp-packages.org/p2/wp-plugin/listed.json": {
            "packages": {"wp-plugin/listed": [{"version": "v1.2"}, {"version": "1.3"}]}
        },
    }
    cat = wporg.NetworkCatalog(fetch=lambda url: json.dumps(bodies[url]).encode())
    assert cat.registry("plugin", "keyed") == {"4.6", "4.7"}
    assert cat.registry("plugin", "listed") == {"1.2", "1.3"}


class _Catalog:
    def __init__(self, author, files):
        self._author, self._files = author, files

    def info(self, kind, slug):
        from wordpress_nix_tools.wordpress_init.wporg import Info

        return Info(name=slug, author=self._author, versions=["1.0"])

    def registry(self, kind, slug):
        return {"1.0"}

    def files(self, kind, slug, version):
        return self._files

    def avunu(self, slug):
        return None


def _plugin(tmp_path, body, name="members", version="1.0", author="MemberPress"):
    d = tmp_path / "wp-content" / "plugins" / name
    d.mkdir(parents=True)
    (d / f"{name}.php").write_text(body)
    (d / "readme.txt").write_text("readme")
    header = {"Author": author} if author is not None else {}
    return Item(kind="plugin", name=name, version=version, header=header, active=True)


def test_a_sold_plugin_with_wordpress_orgs_files_is_not_a_collision(tmp_path, repo):
    from wordpress_nix_tools.wordpress_init import wporg

    item = _plugin(tmp_path, "<?php // members")
    d = tmp_path / item.source
    published = {p.name: wporg.sha256(p) for p in d.iterdir()}
    classify.classify_item(run_for(tmp_path, repo), item, _Catalog("Blair Williams", published))
    assert not item.has("collision")
    assert (item.disp, item.package) == ("composer", "wp-plugin/members")


def test_another_plugin_under_the_slug_is_a_collision(tmp_path, repo):
    item = _plugin(tmp_path, "<?php // someone else's")
    classify.classify_item(run_for(tmp_path, repo), item, _Catalog("Blair Williams", {"members.php": "0" * 64}))
    assert item.has("collision")
    assert item.disp == "commit"


def test_a_file_of_an_edited_tag_matches_any_of_its_hashes(tmp_path, repo):
    from wordpress_nix_tools.wordpress_init import wporg

    item = _plugin(tmp_path, "<?php // the release's header", author="Blair Williams")
    mine = wporg.sha256(tmp_path / item.source / "members.php")
    files = {"members.php": ["0" * 64, mine], "readme.txt": ["1" * 64, wporg.sha256(tmp_path / item.source / "readme.txt")]}
    classify.classify_item(run_for(tmp_path, repo), item, _Catalog("Blair Williams", files))
    assert not item.has("modified")
    assert item.disp == "composer"


def test_a_code_change_is_still_a_modification(tmp_path, repo):
    item = _plugin(tmp_path, "<?php evil();", author="Blair Williams")
    classify.classify_item(run_for(tmp_path, repo), item, _Catalog("Blair Williams", {"members.php": ["0" * 64, "1" * 64]}))
    assert item.has("modified")


def test_an_authorless_fork_at_an_unreleased_version_collides(tmp_path, repo):
    item = _plugin(tmp_path, "<?php // the fork", name="some-fork", version="4.2.2", author=None)
    classify.classify_item(run_for(tmp_path, repo), item, _Catalog("Bagus", {"some-fork.php": "0" * 64}))
    assert item.has("collision")
    assert item.disp == "commit"


def test_avunus_jwt_auth_is_its_package_and_wordpress_orgs_is_not(tmp_path, repo):
    ours = _plugin(tmp_path / "a", "<?php // ours", name="jwt-auth", version="4.2.2", author=None)
    classify.classify_item(run_for(tmp_path / "a", repo), ours, _Catalog("Bagus", {"jwt-auth.php": "0" * 64}))
    assert (ours.disp, ours.package, ours.constraint) == ("avunu", "avunu/jwt-auth", "^4.3")
    theirs = _plugin(tmp_path / "b", "<?php // theirs", name="jwt-auth", version="3.0.3", author="Bagus")
    classify.classify_item(run_for(tmp_path / "b", repo), theirs, _Catalog("Bagus", {"jwt-auth.php": "0" * 64}))
    assert theirs.disp != "avunu"


def test_a_development_only_plugin_without_its_companion_warns():
    wpcb = Item(kind="plugin", name="wpcodebox2", disp="commit")
    fp = Item(kind="plugin", name="wpcodebox_functionality_plugin", disp="commit")
    companion = "wpcodebox_functionality_plugin"
    assert classify.missing_companion(wpcb, companion, [wpcb, fp]) is None
    assert "would not run in production" in classify.missing_companion(wpcb, companion, [wpcb])
    # Absent on disk (active in the database only) counts as missing.
    gone = Item(kind="plugin", name=companion, present=False, disp="drop")
    assert classify.missing_companion(wpcb, companion, [wpcb, gone])
    # Dropped, or no companion at all: nothing to say.
    assert classify.missing_companion(Item(kind="plugin", name="wpcodebox2", disp="drop"), companion, []) is None
    assert classify.missing_companion(wpcb, None, [wpcb]) is None


def test_config_render_carries_the_site_facts(repo, tmp_path):
    """The facts `wordpress-nix sync` renders into .github/wordpress-nix.json live in
    wordpress-nix.toml, so a sync after the conversion keeps them (it owns that file)."""
    items = [
        Item(kind="plugin", name="litespeed-cache", active=True, disp="drop"),
        Item(kind="plugin", name="mainwp-child", active=True, disp="drop"),
        Item(kind="plugin", name="hello-dolly", active=False, disp="drop"),
        Item(kind="plugin", name="akismet", active=True, disp="composer"),
    ]
    st = run_for(tmp_path, repo, home="https://example-painting.pro", items=items)
    text = template.render_config((repo / "templates/bedrock-site/wordpress-nix.toml").read_text(), st)
    assert 'home-url = "https://example-painting.pro"' in text
    assert "example.org" not in text
    assert 'drop-plugins = ["litespeed-cache", "mainwp-child"]' in text
    assert template.render_config(text, st) == text
    # The conversion's own site JSON says the same.
    site = template.site_json(st)
    assert site["home"] == "https://example-painting.pro"
    assert site["dropPlugins"] == ["litespeed-cache", "mainwp-child"]


def test_config_render_without_facts_leaves_the_template(repo, tmp_path):
    st = run_for(tmp_path, repo, home="", items=[])
    src = (repo / "templates/bedrock-site/wordpress-nix.toml").read_text()
    assert template.render_config(src, st) == src


def test_site_json_reads_either_writer():
    from wordpress_nix_tools.site.site_json import site_home, site_name

    migrate = {"name": "fixture", "home": "https://a.example"}
    synced = {"slug": "fixture", "homeUrl": "https://a.example"}
    assert site_home(migrate) == site_home(synced) == "https://a.example"
    assert site_name(migrate) == site_name(synced) == "fixture"
    assert site_home({}) == site_name({}) == ""
