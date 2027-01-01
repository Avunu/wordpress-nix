"""`wordpress-nix db sanitize` against a real MariaDB (tests/sanitize.nix).

A small network of two sites with WordPress's own tables, some of WooCommerce's, and a
few nobody has heard of. Everyone in it is made up. WORDPRESS_NIX_TEST_SOCKET is the
server's; each test gets a database of its own.
"""

import os
import re

import pymysql
import pytest
from wordpress_nix_tools.common import phpserial
from wordpress_nix_tools.db import sanitize as s

SOCKET = os.environ["WORDPRESS_NIX_TEST_SOCKET"]
USER = os.environ.get("WORDPRESS_NIX_TEST_USER", "root")

CORE = """
CREATE TABLE {p}options (option_id bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY,
  option_name varchar(191) NOT NULL DEFAULT '', option_value longtext NOT NULL,
  autoload varchar(20) NOT NULL DEFAULT 'yes', UNIQUE KEY option_name (option_name)) {e};
CREATE TABLE {p}posts (ID bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, post_author bigint unsigned NOT NULL DEFAULT 0,
  post_date datetime NOT NULL DEFAULT '0000-00-00 00:00:00', post_content longtext NOT NULL DEFAULT '', post_title text NOT NULL DEFAULT '',
  post_excerpt text NOT NULL DEFAULT '', post_status varchar(20) NOT NULL DEFAULT 'publish', post_password varchar(255) NOT NULL DEFAULT '',
  post_name varchar(200) NOT NULL DEFAULT '', guid varchar(255) NOT NULL DEFAULT '', post_type varchar(20) NOT NULL DEFAULT 'post') {e};
CREATE TABLE {p}postmeta (meta_id bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, post_id bigint unsigned NOT NULL DEFAULT 0,
  meta_key varchar(255), meta_value longtext) {e};
CREATE TABLE {p}comments (comment_ID bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, comment_author tinytext NOT NULL,
  comment_author_email varchar(100) NOT NULL DEFAULT '', comment_author_IP varchar(100) NOT NULL DEFAULT '',
  comment_content text NOT NULL, comment_type varchar(20) NOT NULL DEFAULT 'comment') {e};
"""
SCHEMA = (
    "SET SESSION sql_mode = '';"
    + CORE.format(p="wp_", e="ENGINE=InnoDB")
    + CORE.format(p="wp_2_", e="ENGINE=MyISAM")
    + """
CREATE TABLE wp_users (ID bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, user_login varchar(60) NOT NULL DEFAULT '',
  user_pass varchar(255) NOT NULL DEFAULT '', user_nicename varchar(50) NOT NULL DEFAULT '', user_email varchar(100) NOT NULL DEFAULT '',
  user_registered datetime NOT NULL DEFAULT '0000-00-00 00:00:00', display_name varchar(250) NOT NULL DEFAULT '',
  acme_mobile varchar(40), birthdate date, UNIQUE KEY mail (user_email));
CREATE TABLE wp_usermeta (umeta_id bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, user_id bigint unsigned NOT NULL DEFAULT 0,
  meta_key varchar(255), meta_value longtext);
CREATE TABLE wp_wc_orders (id bigint unsigned NOT NULL PRIMARY KEY, status varchar(20), billing_email varchar(320),
  ip_address varchar(100), customer_note text, total_amount decimal(26,8));
CREATE TABLE wp_woocommerce_sessions (session_id bigint unsigned NOT NULL AUTO_INCREMENT PRIMARY KEY, session_value longtext NOT NULL);
CREATE TABLE wp_acme_members (member_no varchar(40) NOT NULL PRIMARY KEY, remarks text);
CREATE TABLE wp_acme_log (id int NOT NULL AUTO_INCREMENT PRIMARY KEY, who varchar(80) NOT NULL, extra longtext CHECK (json_valid(extra)),
  raw varbinary(200), phone_number bigint, slug varchar(40) NOT NULL UNIQUE, points int);
CREATE TABLE users_backup (user_login varchar(60), user_email varchar(100));
INSERT INTO wp_users (ID, user_login, user_pass, user_nicename, user_email, display_name, acme_mobile, birthdate) VALUES
  (1, 'abirch', '$P$Breal', 'abirch', 'ada@shop.com', 'Ada Birch', '717-555-0123', '1980-02-03'),
  (2, 'theo.marsh', 'x', 'theo-marsh', 'Theo@Shop.com', 'Theo Marsh', NULL, NULL);
INSERT INTO wp_usermeta (user_id, meta_key, meta_value) VALUES (1, 'first_name', 'Ada'), (1, 'last_name', 'Birch'),
  (1, 'wp_capabilities', 'a:1:{s:13:"administrator";b:1;}'), (1, 'wp_2_capabilities', 'a:1:{s:6:"editor";b:1;}'),
  (1, 'session_tokens', 'a:0:{}'), (1, 'description', 'Likes tea'), (99, 'last_name', 'Orphanson');
INSERT INTO wp_options (option_name, option_value) VALUES ('home', 'http://127.0.0.1:8100'), ('siteurl', 'http://127.0.0.1:8100/wp'),
  ('blogname', 'The Shop'), ('active_plugins', 'a:1:{i:0;s:13:"acme/acme.php";}'), ('admin_email', 'office@shop.com'),
  ('widget_text', 'a:1:{i:2;a:1:{s:4:"text";s:24:"Ask for Ada Birch today.";}}'), ('acme_settings', 'a:2:{s:4:"note";s:9:"Ada Birch";s:2:"on";b:1;}'),
  ('_transient_x', 'Ada Birch'), ('posts_per_page', '10');
INSERT INTO wp_posts (ID, post_type, post_status, post_title, post_name, post_content, post_password) VALUES
  (1, 'page', 'publish', 'About Ada Birch', 'about-ada-birch', '<p>Ring Ada Birch on 717.555.0123. Amazing Grace.</p>', ''),
  (2, 'page', 'draft', 'A plan', 'a-plan', 'Nobody may know', ''), (3, 'page', 'publish', 'Members', 'members', 'Inner circle', 'pw'),
  (4, 'revision', 'inherit', 'About', '1-revision-v1', 'Old words', ''), (5, 'acme_lead', 'publish', 'A lead', 'a-lead', 'Lead words', '');
INSERT INTO wp_postmeta (post_id, meta_key, meta_value) VALUES (1, '_yoast_wpseo_title', 'Meet Ada Birch'), (2, '_yoast_wpseo_title', 'Draft words'),
  (4, 'x', 'Revision words'), (1, 'hero_line', 'Hero words');
INSERT INTO wp_comments (comment_author, comment_author_email, comment_author_IP, comment_content) VALUES ('Ada Birch', 'ada@shop.com', '203.0.113.9', 'Comment words');
INSERT INTO wp_wc_orders VALUES (7, 'wc-completed', 'ADA@shop.com', '203.0.113.9', 'Leave at the door', 12.5);
INSERT INTO wp_woocommerce_sessions (session_value) VALUES ('Ada Birch');
INSERT INTO wp_acme_members VALUES ('ada@shop.com', 'Member words');
INSERT INTO wp_acme_log (who, extra, raw, phone_number, slug, points) VALUES ('Ada Birch', '{"email":"ada@shop.com","n":5}', 'Ada Birch', 7175550123, 'ada', 5),
  ('Theo Marsh', NULL, x'ff00', 7175550124, 'theo', 6);
INSERT INTO users_backup VALUES ('abirch', 'ada@shop.com');
INSERT INTO wp_2_options (option_name, option_value) VALUES ('home', 'http://127.0.0.1:8100/two'), ('admin_email', 'ada@shop.com'), ('wp_2_user_roles', 'a:0:{}');
INSERT INTO wp_2_posts (ID, post_type, post_title, post_content) VALUES (1, 'page', 'Two', 'By Theo Marsh');
INSERT INTO wp_2_postmeta (post_id, meta_key, meta_value) VALUES (1, 'secret_note', 'Second words');
"""
)
#: What nobody may find afterwards, in any table.
REAL = (
    "Ada Birch", "ada-birch", "abirch", "theo.marsh", "Theo Marsh", "shop.com", "555-0123", "555.0123", "7175550123",
    "203.0.113.9", "$P$Breal", "Likes tea", "Orphanson", "Nobody may know", "Inner circle", "Old words", "Lead words",
    "Draft words", "Revision words", "Comment words", "Leave at", "Member words", "Second words", "1980-02-03", "Hero words",
)  # fmt: skip


def connect(name=None):
    return pymysql.connect(unix_socket=SOCKET, user=USER, database=name, charset="utf8mb4", autocommit=False)


@pytest.fixture
def db(request, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    name = re.sub(r"\W", "_", request.node.name)[:60]
    conn = connect()
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS `{name}`")
        cur.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
        cur.execute(f"USE `{name}`")
        for statement in re.split(r";\n|(?<=sql_mode = '');", SCHEMA):
            if statement.strip():
                cur.execute(statement)
    conn.commit()
    yield name
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE `{name}`")
    conn.close()


def query(db, statement):
    conn = connect(db)
    with conn.cursor() as cur:
        cur.execute(statement)
        rows = list(cur.fetchall())
    conn.commit()
    conn.close()
    return rows


def everything(db):
    return {t: query(db, f"SELECT * FROM `{t}`") for (t,) in query(db, "SHOW TABLES")}


def run(db, *texts, **kwargs):
    rules = [*s.load_rules(()), *(s.Rules.parse(t, "site") for t in texts)]
    return s.sanitize(lambda: connect(db), rules, **kwargs)


def test_nobody_is_left(db):
    words = run(db)
    text = repr(everything(db))
    assert [r for r in REAL if r.lower() in text.lower()] == []
    assert set(words) <= {"posts.post_content", "posts.post_title", "posts.post_name"}


def test_the_site_is_still_a_site(db):
    run(db)
    options = dict(query(db, "SELECT option_name, option_value FROM wp_options"))
    assert options["home"] == "http://127.0.0.1:8100"
    assert options["blogname"] == "The Shop"
    assert options["active_plugins"] == 'a:1:{i:0;s:13:"acme/acme.php";}'
    assert options["posts_per_page"] == "10"
    assert "_transient_x" not in options
    assert phpserial.loads(options["acme_settings"]) == {"note": "", "on": True}
    assert re.fullmatch(r"Ask for \w+ \w+ today\.", phpserial.loads(options["widget_text"])[2]["text"])
    posts = {
        i: rest for i, *rest in query(db, "SELECT ID, post_title, post_name, post_content, post_status FROM wp_posts")
    }
    assert posts[1][0].startswith("About ") and posts[1][1].startswith("about-")
    assert "Amazing Grace" in posts[1][2]
    assert posts[2] == ["page 2", "page-2", "", "draft"]
    assert posts[3][2] == posts[5][2] == ""
    assert 4 not in posts
    caps = dict(query(db, "SELECT meta_key, meta_value FROM wp_usermeta WHERE user_id = 1"))
    assert caps["wp_capabilities"] == 'a:1:{s:13:"administrator";b:1;}'
    assert caps["wp_2_capabilities"] == 'a:1:{s:6:"editor";b:1;}'
    assert query(db, "SELECT status, total_amount FROM wp_wc_orders")[0][0] == "wc-completed"


def test_one_person_everywhere(db):
    run(db)
    ((login, email, name),) = query(db, "SELECT user_login, user_email, display_name FROM wp_users WHERE ID = 1")
    assert query(db, "SELECT billing_email FROM wp_wc_orders") == [(email,)]
    assert query(db, "SELECT comment_author, comment_author_email FROM wp_comments") == [(name, email)]
    assert query(db, "SELECT option_value FROM wp_2_options WHERE option_name = 'admin_email'") == [(email,)]
    first, last = (
        v
        for (v,) in query(
            db, "SELECT meta_value FROM wp_usermeta WHERE meta_key IN ('first_name', 'last_name') ORDER BY umeta_id"
        )
    )
    assert name == f"{first} {last}"
    assert name in query(db, "SELECT post_title FROM wp_posts WHERE ID = 1")[0][0]
    assert login.startswith("user-")


def test_names_that_are_only_in_separate_columns(db):
    """One customer in a row of two columns, and one in two rows of metadata."""
    query(
        db,
        "CREATE TABLE wp_wc_order_addresses (id bigint PRIMARY KEY, order_id bigint, first_name text, last_name text)",
    )
    query(db, "INSERT INTO wp_wc_order_addresses VALUES (1, 7, 'Mia', 'Stone'), (2, 7, 'Noah', 'Brook')")
    query(
        db,
        "INSERT INTO wp_postmeta (post_id, meta_key, meta_value) VALUES (2, '_billing_first_name', 'Lea'), "
        "(5, '_billing_first_name', 'Tom'), (5, '_billing_last_name', 'Field'), (2, '_billing_last_name', 'Winter')",
    )
    page = "Thanks to Mia Stone and <b>Lea</b> Winter, and to Tom Winter."
    query(db, f"UPDATE wp_posts SET post_excerpt = '{page}' WHERE ID = 1")
    run(db)
    ((made,),) = query(db, "SELECT post_excerpt FROM wp_posts WHERE ID = 1")
    assert "Mia" not in made and "Stone" not in made and "Lea<" not in made
    # Tom Winter is nobody: the two names are of two people.
    assert made.endswith("and to Tom Winter.")
    assert " ".join(query(db, "SELECT first_name, last_name FROM wp_wc_order_addresses WHERE id = 1")[0]) in made


def test_tables_nobody_has_heard_of(db):
    run(db)
    assert query(db, "SELECT count(*) FROM wp_acme_members") == [(0,)]  # named after people
    assert query(db, "SELECT count(*) FROM users_backup") == [(0,)]  # no key
    rows = query(db, "SELECT who, raw, phone_number, points FROM wp_acme_log ORDER BY id")
    assert rows == [("", b"", None, 5), ("", b"", None, 6)]
    slugs = [v for (v,) in query(db, "SELECT slug FROM wp_acme_log")]
    assert len(set(slugs)) == 2 and not {"ada", "theo"} & set(slugs)


def test_the_sites_own_rules(db):
    run(db, 'content = ["acme_lead"]\nkeep = ["postmeta.hero_*", "acme_log.who"]')
    assert query(db, "SELECT post_content FROM wp_posts WHERE ID = 5") == [("Lead words",)]
    assert query(db, "SELECT meta_value FROM wp_postmeta WHERE meta_key = 'hero_line'") == [("Hero words",)]
    assert "Birch" not in repr(query(db, "SELECT who FROM wp_acme_log"))


def test_a_value_that_is_left_undoes_it_all(db):
    # Kept, and without a key there is no changing one row of it.
    before = everything(db)
    with pytest.raises(s.SanitizeError, match=r"users_backup\.user_email: email \(1") as e:
        run(db, 'keep = ["users_backup.*"]')
    assert "ada" not in str(e.value).lower()
    assert everything(db) == before


def test_a_refused_change_undoes_it_all(db):
    query(db, "ALTER TABLE wp_acme_log ADD CONSTRAINT named CHECK (who <> '')")
    before = everything(db)
    with pytest.raises(s.SanitizeError, match="wp_acme_log: MariaDB refused") as e:
        run(db)
    assert "Birch" not in str(e.value)
    assert everything(db) == before


def test_strict_refuses_a_single_word(db):
    query(db, "UPDATE wp_posts SET post_excerpt = 'With thanks to Birch' WHERE ID = 1")
    before = everything(db)
    with pytest.raises(s.SanitizeError, match="one word of a name"):
        run(db, strict=True)
    assert everything(db) == before
    assert run(db)["posts.post_excerpt"] == 1


def test_it_refuses_what_may_be_production(db):
    query(db, "UPDATE wp_options SET option_value = 'https://www.shop.com' WHERE option_name = 'home'")
    before = everything(db)
    with pytest.raises(s.SanitizeError, match="may be production"):
        run(db)
    assert everything(db) == before
    run(db, copy_of="shop.com")


def test_a_core_table_without_its_key(db):
    query(db, "ALTER TABLE wp_postmeta MODIFY meta_id bigint unsigned NOT NULL, DROP PRIMARY KEY")
    with pytest.raises(s.SanitizeError, match="restore-core-keys"):
        run(db)


def test_the_plan_shows_no_data(db):
    query(db, "INSERT INTO wp_options (option_name, option_value) VALUES ('seen_ada@shop.com', '1')")
    before = everything(db)
    plan = "\n".join(s.describe(connect(db), s.load_rules(())))
    assert "wp_options acme_settings: blanked" in plan
    assert "wp_acme_members: every row goes" in plan
    assert "wp_posts of type acme_lead: text blanked" in plan
    assert not [r for r in REAL if r in plan]
    assert everything(db) == before


def test_twice_is_fine(db):
    run(db)
    run(db)
