"""db sanitize without a database: the rules, and what happens to one value. The passes
over a real one are in tests/test_sanitize_db.py at the repository's root."""

import json
import re

import pytest

from wordpress_nix_tools.common import phpserial
from wordpress_nix_tools.db import sanitize as s


def rules(*texts):
    return s.Policy([*s.load_rules(()), *(s.Rules.parse(t, "site") for t in texts)])


def cleaner(*known, policy=None, collect=False):
    k = s.Known()
    for kind, value in known:
        k.add(kind, value)
    return s.Cleaner(policy or rules(), k, s.Faker("salt", k.is_real), collect=collect)


@pytest.fixture(autouse=True)
def elsewhere(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


# --- serialized PHP


@pytest.mark.parametrize(
    "raw",
    [
        b'a:2:{i:0;s:4:"a";b";s:1:"k";O:9:"Acme_Lead":2:{s:8:"\0*\0email";N;s:1:"n";R:2;}}',
        b'C:3:"Foo":5:{x;y}z}',
        b'E:11:"Suit:Hearts";',
        b"d:0.5;",
        's:5:"Zoë!";'.encode(),
        b"a:0:{}",
    ],
)
def test_php_round_trip(raw):
    assert phpserial.unparse(phpserial.parse(raw)) == raw


@pytest.mark.parametrize("raw", [b"", b"a:1:{i:0;}", b's:9:"short";', b"i:1;i:2;", b"a:1:{N;N;}", b"a:1:{" * 999])
def test_php_refuses_what_is_broken(raw):
    with pytest.raises(phpserial.PhpSerialError):
        phpserial.parse(raw)


# --- rules


def test_an_unknown_place_is_denied():
    p = rules()
    assert p.column("options", "acme_settings") == "deny"
    assert p.column("acme_loyalty", "remarks") == "deny"
    assert p.column("options", "blogname") == "keep"


def test_the_pattern_that_says_most_wins():
    p = rules()
    assert p.column("options", "woocommerce_email_from_address") == "email"
    assert p.column("options", "woocommerce_store_address") == "street"
    assert p.column("options", "woocommerce_enable_coupons") == "settings"
    assert p.column("usermeta", "session_tokens") == "drop"


def test_the_site_has_the_last_word():
    p = rules('keep = ["postmeta.hero_*"]\n[fake]\n"options.blogname" = "company"')
    assert p.column("postmeta", "hero_text") == "keep"
    assert p.column("options", "blogname") == "company"


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ('keep = ["*.*"]', "keeps everything"),
        ('content = ["*"]', "keeps everything"),
        ('keep = ["posts"]', "table.column"),
        ('kep = ["a.b"]', "unknown key"),
        ('[fake]\n"a.b" = "surname"', "takes"),
        ('keep = ["a.b"]\nclear = ["a.b"]', "both"),
        ("keep = [", "site"),
    ],
)
def test_a_mistake_in_the_rules_is_refused(text, says):
    with pytest.raises(s.SanitizeError, match=says):
        rules(text)


# --- values


def test_serialized_values_stay_valid():
    raw = 'a:3:{s:5:"email";s:16:"ada@shop.example";s:3:"who";s:9:"Ada Birch";s:2:"on";b:1;}'
    out = cleaner().value(raw, "deny", "options", "acme")
    data = phpserial.loads(out)
    assert data["email"].endswith("@example.invalid")
    assert data["who"] == ""
    assert data["on"] is True


def test_serialized_inside_json_inside_serialized():
    inner = json.dumps({"contact": {"email": "ada@shop.example", "n": 3}})
    mid = phpserial.unparse(
        phpserial.Node("a", pairs=[(phpserial.Node("i", b"i:0;"), phpserial.Node("s", inner.encode()))])
    )
    raw = phpserial.unparse(phpserial.Node("s", mid)).decode()
    out = cleaner().value(raw, "deny", "options", "acme")
    got = json.loads(phpserial.loads(phpserial.loads(out))[0])
    assert got["contact"]["n"] == 3
    assert got["contact"]["email"].endswith("@example.invalid")


def test_an_object_of_a_class_nobody_has():
    out = cleaner().value('O:9:"Acme_Lead":1:{s:8:"\0*\0email";s:5:"a@b.c";}', "deny", "options", "x")
    assert out.startswith('O:9:"Acme_Lead":1:{s:8:"\0*\0email";s:') and "a@b.c" not in out
    # One in a form only its class knows is gone, and its place is not.
    assert cleaner().value('a:1:{i:0;C:3:"Foo":9:{Ada Birch}}', "deny", "options", "x") == "a:1:{i:0;N;}"


def test_a_persons_address_as_an_array_key():
    out = cleaner().value('a:1:{s:16:"ada@shop.example";i:1;}', "deny", "options", "x")
    assert "ada@" not in out
    assert phpserial.loads(out)


def test_json_keeps_how_it_was_written():
    raw = '{"url":"https:\\/\\/x.example\\/a","email":"ada@shop.example"}'
    out = cleaner().value(raw, "settings", "options", "widget_x")
    assert '"https:\\/\\/x.example\\/a"' in out and "ada@" not in out
    same = '{ "a" : 1 }'
    assert cleaner().value(same, "keep", "options", "x") == same


def test_credentials_in_settings():
    raw = '{"enabled":"yes","secret_key":"abc","title":"Pay by card","misc":"x8Kd72mZq9LpW4vT"}'
    got = json.loads(cleaner().value(raw, "settings", "options", "woocommerce_x_settings"))
    assert got == {"enabled": "yes", "secret_key": "", "title": "Pay by card", "misc": ""}


def test_numbers_that_can_be_somebodys():
    c = cleaner()
    assert c.value("i:5551234567;", "deny", "options", "x") in ("", "i:0;")
    got = json.loads(
        c.value('{"phone":5551234567,"id":42,"at":1767225600,"pin":1234,"n":7175550123}', "deny", "o", "x")
    )
    assert got == {"phone": 0, "id": 42, "at": 1767225600, "pin": 0, "n": 0}


def test_one_person_is_one_person_everywhere():
    c = cleaner()
    first, last = (c.value(v, k, "t", "c") for v, k in (("Ada", "first"), ("Birch", "last")))
    assert c.value("Ada Birch", "name", "t", "c") == f"{first} {last}"
    assert c.value("ADA@shop.example ", "email", "t", "c") == c.value("ada@shop.example", "email", "t", "c")
    assert c.value("(717) 555-0123", "phone", "t", "c") == c.value("+1 717.555.0123", "phone", "t", "c")
    assert c.value("Ada.Birch", "login", "t", "c") == c.value("ada-birch", "login", "t", "c")


def test_a_setting_named_after_a_contact_is_still_a_setting():
    c = cleaner()
    assert c.value("optional", "phone", "options", "woocommerce_checkout_phone_field") == "optional"


def test_a_field_for_a_contact_that_holds_something_else():
    c = cleaner()
    for kind in ("phone", "email", "zip"):
        assert c.value("ask for Ada", kind, "usermeta", "billing_x") == ""
    assert c.value("ext 12 Ada", "phone", "usermeta", "billing_phone") == ""
    assert c.value("en_US", rules().column("usermeta", "locale"), "usermeta", "locale") == "en_US"
    assert c.value("Ada in English", rules().column("usermeta", "locale"), "usermeta", "locale") == ""


def test_kept_text_loses_the_people_who_are_known():
    c = cleaner(("name", "Ada Birch"), ("phone", "717-555-0123"), ("email", "ada@shop.example"), ("login", "ada77"))
    page = (
        '<p>Ask <b>Ada</b> Birch, ada@shop.example or <a href="tel:7175550123">(717) 555-0123</a>, '
        '<a href="/author/abirch/">her posts</a>, ada%40shop.example, /ada-birch/, ada77</p>'
    )
    out = c.scrub(page)
    for real in ("Birch", "birch", "ada@", "ada%40", "5550123", "555-0123", "ada77"):
        assert real not in out
    assert out.startswith("<p>Ask <b>") and out.count("<a href=") == 2
    # The link still dials the number that is written.
    dialled, written = re.search(r'tel:([^"]+)">([^<]+)<', out).groups()
    assert dialled.replace("-", " ") == written


def test_kept_text_is_otherwise_left_alone():
    c = cleaner(("name", "Grace Young"), ("phone", "717-555-0123"))
    for text in (
        "Amazing Grace, for the young",
        '<img src="/logo@2x.png" width="1024">',
        "2026-01-02 10:30:00",
        '<svg viewBox="0 0 2400 1200"><path d="M200 300 4000 12"/></svg>',
        '[gallery ids="2175550123,2175550124"]',
        "$1,234.50 for 12 x 400 mm",
    ):
        assert c.scrub(text, "posts.post_content") == text
    assert c.words["posts.post_content"] == 1


def test_an_address_or_number_nobody_collected():
    c = cleaner()
    out = c.scrub("Write to office@shop.example or ring 717-555-0199 or +44 20 7946 0958")
    assert "office" not in out and "0199" not in out and "0958" not in out


def test_cron_events_with_arguments_go():
    def event(args):
        return 'a:1:{s:3:"abc";a:2:{s:8:"schedule";b:0;s:4:"args";' + args + "}}"

    raw = (
        'a:3:{i:1;a:2:{s:4:"tick";' + event("a:0:{}") + 's:4:"mail";' + event('a:1:{i:0;s:5:"a@b.c";}') + "}"
        'i:2;a:1:{s:4:"mail";' + event('a:1:{i:0;s:5:"a@b.c";}') + '}s:7:"version";i:2;}'
    )
    got = phpserial.loads(cleaner().value(raw, "cron", "options", "cron"))
    assert list(got) == [1, "version"] and list(got[1]) == ["tick"]


def test_long_texts_are_quick():
    c = cleaner(("name", "Ada Birch"), ("phone", "717-555-0123"), ("email", "ada@shop.example"))
    for text in (
        "<!-- 1234 " * 40_000,
        "a" * 400_000 + "@",
        "12 " * 130_000,
        "<" * 200_000,
        "ada " * 100_000,
        "1" * 400_000,
    ):
        c.scrub(text)


@pytest.mark.parametrize(
    "value", ["Ada Birch, ada@shop.example", "Ada Birch <ada@shop.example>", "Birch,ada@shop.example"]
)
def test_a_name_beside_an_address_goes_too(value):
    c = cleaner()
    for kind in ("name", "email", "phone"):
        assert re.fullmatch(r"user-\w+@example\.invalid", c.value(value, kind, "users", "display_name"))
    c = cleaner(collect=True)
    c.value(value, "name", "users", "display_name")
    assert "birch" in c.known.words and "ada@shop.example" in c.known.emails


def test_a_list_of_addresses_stays_a_list():
    out = cleaner().value("ada@shop.example, theo@shop.example", "email", "options", "x")
    assert re.fullmatch(r"user-\w+@example\.invalid, user-\w+@example\.invalid", out)


def test_first_and_last_names_in_one_array_are_one_name():
    c = cleaner(collect=True)
    people = [{"first_name": "Ada", "last_name": "Birch"}, {"lastName": "Marsh", "firstName": "Theo"}]
    c.value(json.dumps(people), "deny", "options", "x")
    c.value('a:2:{s:10:"first_name";s:3:"Mia";s:9:"last_name";s:5:"Stone";}', "deny", "options", "y")
    assert set(c.known.phrases) == {("ada", "birch"), ("theo", "marsh"), ("mia", "stone")}


# --- the search


def test_the_search_sees_through_escapes():
    k = s.Known()
    k.add("name", "Zoë Birch")
    k.add("email", "zoe@shop.example")
    assert k.find(s._unescaped('{"a":"Zo\\u00eb Birch"}')) == "name"
    assert k.find("mailto:zoe%40shop.example") == "email"
    assert k.find('a:2:{i:0;s:4:"Zoë";i:1;s:5:"Birch";}') is None


def test_names_that_start_alike():
    k = s.Known()
    for i in range(20_000):
        k.add("name", f"Maria Jose Name{i}")
    assert k.find("for Maria Jose Name19999.") == "name"


# --- what stands between this and production


@pytest.mark.parametrize(
    ("home", "copy_of", "env", "ok"),
    [
        ("http://127.0.0.1:8123", None, "development", True),
        ("https://shop.test", None, "", True),
        ("https://shop.com", None, "development", False),
        ("https://www.shop.com", "shop.com", "", True),
        ("https://shop.com", "other.com", "", False),
        ("http://127.0.0.1:8123", None, "production", False),
        ("", None, "", False),
    ],
)
def test_only_a_copy(home, copy_of, env, ok):
    if ok:
        s.check_copy(home, copy_of, env)
    else:
        with pytest.raises(s.SanitizeError):
            s.check_copy(home, copy_of, env)


def test_the_prefix():
    core = ("options", "posts", "postmeta", "users", "usermeta")
    assert s.find_prefix({f"wp_{t}" for t in core} | {f"wp_2_{t}" for t in core[:3]} | {"other"}) == "wp_"
    with pytest.raises(s.SanitizeError, match="more than one"):
        s.find_prefix({f"{p}{t}" for p in ("a_", "b_") for t in core})
    with pytest.raises(s.SanitizeError, match="no WordPress"):
        s.find_prefix({"things"})
