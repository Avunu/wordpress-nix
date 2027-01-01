"""site import, verify's pieces, repo adopt and legacy survey, with recorded runners."""

import json
import os
import shutil
from types import SimpleNamespace

import pytest
from fakes import Recorder
from wordpress_nix_tools import repo_adopt
from wordpress_nix_tools.legacy import model, pull, survey
from wordpress_nix_tools.site import importer, verify
from wordpress_nix_tools.site.node import Container, find_node


def import_args(tmp_path, **kw):
    dump = tmp_path / "import.sql"
    dump.write_text("-- dump\n")
    base = dict(
        slug="fine",
        dump=str(dump),
        files=None,
        home="https://staging.fine.example",
        from_home=None,
        media_url="",
        inventory=str(tmp_path / "none.json"),
        replace=False,
        node="n1",
    )
    base.update(kw)
    return SimpleNamespace(**base)


SITE = {"home": "https://fine.example", "dropPlugins": ["mainwp-child", "jwt-auth"], "woocommerce": True}


def test_import_refuses_an_installed_site(tmp_path):
    r = Recorder().on("core is-installed", rc=0)
    rc = importer.run_import(Container("fine", "n1", runner=r), import_args(tmp_path), SITE, log=lambda m: None)
    assert rc == 1
    assert not r.ran("db import")


def test_import_sequence_on_staging(tmp_path):
    r = (
        Recorder()
        .on("core is-installed", rc=1)
        .on("TRIGGER_SCHEMA", out="0\t0\t0\t0\n")
        .on("user list", out="1\n4\n")
        .on("deactivate_plugins(", out="mainwp-child/mainwp-child.php\n")
    )
    c = Container("fine", "n1", runner=r)
    rc = importer.run_import(c, import_args(tmp_path), SITE, log=lambda m: None)
    assert rc == 0
    lines = [line for line, _ in r.calls]
    assert all(
        line.startswith("ssh -o BatchMode=yes root@n1 nixos-container run fine -- runuser -u wordpress --")
        for line in lines
    )
    order = [
        next(i for i, line in enumerate(lines) if needle in line)
        for needle in (
            "db import -",
            "TRIGGER_SCHEMA",
            "search-replace",
            "wp eval",
            "woocommerce_file_download_method",
            "reset-password",
            "core update-db",
            "rewrite flush",
        )
    ]
    assert order == sorted(order)
    assert "--skip-email" in r.ran("reset-password")[0]
    assert "https://staging.fine.example" in " ".join(r.ran("search-replace"))
    assert not r.ran("cluster-backup")


def test_import_replace_backs_up_and_emails_at_production(tmp_path):
    r = (
        Recorder()
        .on("core is-installed", rc=0)
        .on("BASE TABLE", out="wp_options\nwp_posts\n\n")
        .on("TRIGGER_SCHEMA", out="0\t0\t0\t0\n")
        .on("user list", out="1\n")
    )
    c = Container("fine", "n1", runner=r)
    rc = importer.run_import(
        c, import_args(tmp_path, replace=True, home="https://fine.example"), SITE, log=lambda m: None
    )
    assert rc == 0
    assert r.ran("cluster-backup fine")
    assert "--skip-email" not in r.ran("reset-password")[0]


def test_import_replaces_a_half_emptied_database(tmp_path):
    """WordPress no longer loads, and the tables left refer to each other."""
    r = (
        Recorder()
        .on("core is-installed", rc=1)
        .on("BASE TABLE", out="wp_pbb_browsers\nwp_pbb_log_browsers\n\n")
        .on("TRIGGER_SCHEMA", out="0\t0\t0\t0\n")
    )
    c = Container("fine", "n1", runner=r)
    assert importer.run_import(c, import_args(tmp_path), SITE, log=lambda m: None) == 1
    assert not r.ran("DROP TABLE")
    assert importer.run_import(c, import_args(tmp_path, replace=True), SITE, log=lambda m: None) == 0
    lines = [line for line, _ in r.calls]
    at = [next(i for i, line in enumerate(lines) if n in line) for n in ("cluster-backup", "DROP TABLE", "db import -")]
    assert at == sorted(at)
    drop = r.ran("DROP TABLE")[0]
    assert "foreign_key_checks = 0; DROP TABLE IF EXISTS `wp_pbb_browsers`, `wp_pbb_log_browsers`;" in drop


def test_import_sends_no_password_email_where_jwt_auth_signs_in(tmp_path):
    r = (
        Recorder()
        .on("core is-installed", rc=0)
        .on("TRIGGER_SCHEMA", out="0\t0\t0\t0\n")
        .on("user list", out="1\n")
        .on("wp_platform_federated_login", out="yes")
    )
    rc = importer.run_import(
        Container("fine", "n1", runner=r),
        import_args(tmp_path, replace=True, home="https://fine.example"),
        SITE,
        log=lambda m: None,
    )
    assert rc == 0
    assert "--skip-email" in r.ran("reset-password")[0]


def test_import_activates_what_the_conversion_added(tmp_path):
    r = Recorder().on("core is-installed", rc=1).on("TRIGGER_SCHEMA", out="0\t0\t0\t0\n")
    site = {"home": "https://fine.example", "dropPlugins": ["wp-cloud-files"]}
    assert importer.run_import(Container("fine", "n1", runner=r), import_args(tmp_path), site, log=lambda m: None) == 0
    ran = r.ran("activate_plugin(")
    assert len(ran) == 2  # once, and once more when everything else is done
    assert all("two-factor" in x and "jwt-auth" in x and "wp-cloud-files" not in x for x in ran)


def test_keep_active_looks_again_after_every_change():
    class Site:
        def __init__(self, *answers):
            self.answers, self.asked = list(answers), 0

        def wp(self, argv):
            self.asked += 1
            return 0, self.answers.pop(0) if len(self.answers) > 1 else self.answers[0], ""

    switched_off_once = Site("a/a.php\n", "a/a.php\n", "")
    assert importer.keep_active(switched_off_once, ["a"], lambda m: None)
    assert switched_off_once.asked == 3
    said = []
    assert not importer.keep_active(Site("a/a.php\n"), ["a"], said.append)
    assert "do not stay active" in said[-1]


def test_import_refuses_executables(tmp_path):
    r = Recorder().on("core is-installed", rc=1).on("TRIGGER_SCHEMA", out="1\t0\t0\t0\n")
    rc = importer.run_import(Container("fine", "n1", runner=r), import_args(tmp_path), SITE, log=lambda m: None)
    assert rc == 1
    assert not r.ran("search-replace")


def test_deactivate_php_names_directories():
    php = importer.deactivate_php(["jwt-auth", "mainwp-child"])
    assert '["jwt-auth", "mainwp-child"]' in php and "deactivate_plugins($off, true)" in php


def test_find_node_from_nomad():
    allocs = [{"ClientStatus": "complete", "NodeName": "n0"}, {"ClientStatus": "running", "NodeName": "n2"}]
    r = Recorder().on("nomad job allocs -json app-fine", out=json.dumps(allocs))
    assert find_node("fine", "", runner=r) == "n2"


def test_counts_and_delta_sql():
    assert verify.parse_counts("wp_posts\t12\nwp_users\t3\n") == {"wp_posts": 12, "wp_users": 3}
    assert "UNION ALL" in verify.counts_sql(["a", "b"])
    sql = verify.delta_sql("wpx_", "2026-11-21 10:00:00")
    assert "`wpx_posts` WHERE `post_modified_gmt` > '2026-11-21 10:00:00'" in sql
    rep = verify.Report()
    verify.compare_counts(rep, {"a": 1, "b": 2}, {"a": 1, "b": 3})
    assert rep.failed == ["rows b: legacy 2 v3 3"]


def test_the_pull_master_stays_in_the_foreground():
    argv = pull.master_args("/tmp/cm", "root@legacy")
    assert "ControlPersist=no" in argv and argv[-2:] == ["-N", "root@legacy"]


def test_counts_leave_out_elementors_caches():
    sql = verify.counts_sql(["wpx_postmeta", "wpx_posts"], "wpx_")
    assert "FROM `wpx_postmeta` WHERE `meta_key` IS NULL OR `meta_key` NOT IN ('_elementor_css'," in sql
    assert "FROM `wpx_posts`;" in sql


def test_counts_tolerate_the_audit_strip():
    sql = verify.counts_sql(["wpx_options", "wpx_posts"], "wpx_")
    assert "FROM `wpx_options` WHERE `option_name` NOT LIKE '\\_transient\\_%'" in sql
    assert "FROM `wpx_posts`;" in sql
    rep = verify.Report()
    legacy = {"wpx_posts": 10, "wpx_options": 500, "wpx_usermeta": 80, "wpx_fluentform_submissions": 4}
    v3 = {"wpx_posts": 10, "wpx_options": 470, "wpx_usermeta": 72, "wpx_fluentform_submissions": 4}
    verify.compare_counts(rep, legacy, v3, "wpx_")
    assert rep.failed == []
    assert len(rep.ok) == 2 and len(rep.notes) == 2
    verify.compare_counts(rep, {"wpx_postmeta": 3}, {"wpx_postmeta": 2}, "wpx_")
    assert rep.failed == ["rows wpx_postmeta: legacy 3 v3 2"]


def test_delta_queries_only_the_tables_the_site_has():
    since = "2026-11-21 10:00:00"
    sql = verify.delta_sql("wpx_", since, {"wpx_posts", "wpx_comments"})
    assert "fluentform" not in sql and "give_donationmeta" not in sql
    assert "`wpx_posts` WHERE `post_date_gmt` > '2026-11-21 10:00:00' AND `post_type` = 'give_payment'" in sql
    assert "fluentform_submissions` WHERE `created_at`" in verify.delta_sql(
        "wpx_", since, {"wpx_fluentform_submissions"}
    )

    class Args:
        site_root = "/nonexistent"
        prefix = "wpx_"
        delta_since = since

    asked = []

    def legacy(q):
        asked.append(q)
        if q == verify.TABLES_SQL:
            return "wpx_comments\nwpx_options\nwpx_posts\n"
        return "wpx_posts\t0\t0\nwpx_comments\t0\t0\nwpx_posts (give_payment)\t0\t0\n"

    lines = []
    assert verify.run_verify(Args, legacy, None, None, None, log=lines.append) == 0
    assert "fluentform" not in asked[1] and lines[-1] == "3 ok, 0 failed"


def test_administrators_whose_login_has_a_space():
    assert verify.admins(lambda q: "agency\nFirst Last\n", "wp_") == {"agency", "First Last"}


def test_http_checks():
    answers = {
        "/": (200, "", '<img src="https://media.fine.example/a.jpg">'),
        "/xmlrpc.php": (403, "", ""),
        "/wp-cron.php": (404, "", ""),
        "/.env": (404, "", ""),
        "/app/uploads/2024/01/wordpress-nix-probe.php": (403, "", ""),
        "/app/uploads/woocommerce_uploads/wordpress-nix-probe.zip": (403, "", ""),
        "/wp-admin/": (301, "https://fine.example/wp/wp-admin/", ""),
        "/wp-content/uploads/2024/01/wordpress-nix-probe.jpg": (301, "https://media.fine.example/2024/01/x.jpg", ""),
    }
    rep = verify.Report()
    verify.http_checks(
        rep, lambda url, host: answers[url.removeprefix("https://fine.example")], "https://fine.example", "fine.example"
    )
    assert rep.failed == [], rep.failed

    # A homepage that leads to one of the site's own pages is that page; another host's is not.
    home = answers["/"]
    answers["/files/"] = answers["/?v=0b3b97fa6688"] = home
    for to, failed in (
        ("https://fine.example/?v=0b3b97fa6688", 0),
        ("https://other.example/?v=0b3b97fa6688", 1),
        ("https://fine.example/files/", 0),
        ("https://other.example/files/", 1),
        ("https://fine.example/", 1),
    ):
        rep = verify.Report()
        page = {**answers, "/": (301, to, "")}
        base = "https://fine.example"
        verify.http_checks(
            rep, lambda u, host, page=page: page[u.removeprefix("https://fine.example")], base, "fine.example"
        )
        assert len(rep.failed) == failed, (to, rep.failed)

    # Media elsewhere than media.<domain>: the site says where.
    for path in ("/", "/wp-content/uploads/2024/01/wordpress-nix-probe.jpg"):
        answers[path] = tuple(
            str(v).replace("media.fine.example", "fine-media.host.example") if v != answers[path][0] else v
            for v in answers[path]
        )
    for url, failed in (("https://fine-media.host.example", 0), ("", 1)):
        rep = verify.Report()
        verify.http_checks(
            rep,
            lambda u, host: answers[u.removeprefix("https://fine.example")],
            "https://fine.example",
            "fine.example",
            media_url=url,
        )
        assert len(rep.failed) == failed, rep.failed


def test_repo_adopt_decisions(tmp_path):
    missing = "GraphQL: Could not resolve to a Repository with the name 'Avunu/site-fine'. (repository)"
    r = Recorder().on("gh repo view", rc=1, err=missing)
    assert repo_adopt.Adopter(r).decide("Avunu", "fine").action == "create"
    with pytest.raises(OSError, match="not logged in"):
        repo_adopt.Adopter(Recorder().on("gh repo view", rc=4, err="not logged in")).decide("Avunu", "fine")
    r = Recorder().on("gh repo view", rc=0).on("--name-only", out="wp-config.php\nwp-content/s212682.sql\nREADME.md\n")
    d = repo_adopt.Adopter(r).decide("Avunu", "fine")
    assert d.action == "replace" and "s212682.sql" in d.reasons[0]
    r = Recorder().on("gh repo view", rc=0).on("--name-only", out="composer.json\n")
    assert repo_adopt.Adopter(r).decide("Avunu", "fine").action == "pr"


def test_repo_adopt_replace_verifies_the_push():
    head = "a" * 40
    r = (
        Recorder()
        .on("rev-parse HEAD", out=head + "\n")
        .on("remote get-url origin", rc=0, out="https://github.com/Avunu/site-fine.git\n")
        .on("ls-remote", out=f"{head}\trefs/heads/main\n")
    )
    a = repo_adopt.Adopter(r)
    a.apply(repo_adopt.Decision("replace", "Avunu/site-fine"), "fine", log=lambda m: None)
    lines = [c for c, _ in r.calls]
    assert any("gh repo rename site-fine-legacy --repo Avunu/site-fine" in c for c in lines)
    assert any("gh repo archive Avunu/site-fine-legacy" in c for c in lines)
    assert any("gh repo create Avunu/site-fine --private" in c for c in lines)
    bad = Recorder().on("rev-parse HEAD", out=head).on("ls-remote", out="b" * 40 + "\trefs/heads/main\n")
    try:
        repo_adopt.Adopter(bad).push_verified("origin", "main")
    except OSError as e:
        assert "refusing" in str(e)
    else:
        raise AssertionError("a mismatched remote tip must fail")


def test_survey_compare_and_csv():
    old = {
        "wordpress": {"version": "6.8.3"},
        "plugins": [{"name": "a", "version": "1", "active": True}, {"name": "b", "version": "2", "active": False}],
        "themes": [{"name": "t", "version": "1", "active": True}],
        "activeTheme": {"stylesheet": "t", "template": "t"},
    }
    assert survey.compare(old, json.loads(json.dumps(old))) == []
    new = json.loads(json.dumps(old))
    new["plugins"][0]["version"] = "1.1"
    new["plugins"][1]["active"] = True
    new["plugins"].append({"name": "c", "version": "3"})
    assert survey.compare(old, new) == ["plugin a 1 → 1.1", "plugin b activated", "plugin c added (3)"]
    csv = survey.to_csv([dict(old, host="h", path="/p", score=3)])
    assert csv.splitlines()[0].startswith("host,path,home") and ",3" in csv.splitlines()[1]


def test_complexity_score():
    s = {
        "plugins": [{"premium": True, "writer": True}, {}],
        "woocommerce": True,
        "php": "8.2.1",
        "wordpress": {"locale": "de_DE"},
        "dbCode": {"triggers": [1]},
        "cloudflare": {"status": "active", "type": "full"},
    }
    assert model.complexity(s) == 2 + 3 + 2 + 15 + 5 + 5 + 10


def test_survey_runs_php_on_stdin():
    out = json.dumps(
        {
            "schema": 1,
            "wordpress": {"version": "6.8.3", "home": "https://fine.example"},
            "plugins": [{"name": "mainwp-child", "active": True}],
            "themes": [],
        }
    )
    r = Recorder().on("php -- /var/www/fine", out=out).on("bash -s", out="core ok\n")
    from wordpress_nix_tools.common.remote import Remote

    s = survey.run_survey(Remote("legacy@host", runner=r), "/var/www/fine")
    assert s["host"] == "legacy@host" and s["checksums"]["core"] == "ok"
    assert s["plugins"][0]["drop"]
    php_call = next(stdin for line, stdin in r.calls if "php -- " in line)
    assert b"SELECT" in php_call and b"INSERT" not in php_call.upper().replace(b"INSERTED", b"")


class Master:
    def __init__(self, exits_after=None):
        self.polls, self.exits_after = 0, exits_after

    def poll(self):
        self.polls += 1
        return 255 if self.exits_after is not None and self.polls > self.exits_after else None


def test_pull_waits_for_the_control_master():
    answers = iter([False, False, True])
    pull.wait_for_master(Master(), "/tmp/cm", "legacy", check=lambda cp, h: next(answers), sleep=lambda s: None)
    with pytest.raises(pull.RemoteError, match="master connection exited"):
        pull.wait_for_master(
            Master(exits_after=2), "/tmp/cm", "legacy", check=lambda cp, h: False, sleep=lambda s: None
        )
    with pytest.raises(pull.RemoteError, match="no control socket"):
        pull.wait_for_master(Master(), "/tmp/cm", "legacy", check=lambda cp, h: False, timeout=1, sleep=lambda s: None)
    assert "ControlMaster=no" in pull.ssh_args("/tmp/cm")


@pytest.fixture
def node_here(tmp_path, monkeypatch):
    """ssh and nixos-container that run their command on this machine."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in {
        "ssh": 'printf "%s\\n" "$4" > "$SEEN"; exec bash -c "$4"',
        "nixos-container": 'shift 3; exec "$@"',
        "runuser": 'shift 3; exec "$@"',
    }.items():
        (bin_ / name).write_text(f"#!{shutil.which('bash')}\n{body}\n")
        (bin_ / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    return Container("wordpress-x", "node1")


@pytest.mark.parametrize("compress", [True, False])
def test_stream_delivers_the_file(node_here, tmp_path, compress):
    src, out = tmp_path / "dump.sql", tmp_path / "out.sql"
    src.write_bytes(b"INSERT INTO `wp_posts` VALUES (1,'it''s \x00 \xff');\n" * 100_000)
    assert node_here.stream(["tee", str(out)], str(src), compress=compress) == 0
    assert out.read_bytes() == src.read_bytes()
    assert ("gzip -dc" in (tmp_path / "seen").read_text()) is compress


def test_stream_returns_the_commands_failure(node_here, tmp_path):
    src = tmp_path / "dump.sql"
    src.write_bytes(os.urandom(5_000_000))  # more than a pipe holds: the writer sees it close
    assert node_here.stream(["false"], str(src), compress=True) != 0
