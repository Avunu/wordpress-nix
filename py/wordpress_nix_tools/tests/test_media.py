import json
from types import SimpleNamespace

from wordpress_nix_tools.db import dump
from wordpress_nix_tools.media import offload

META = 'a:3:{s:4:"file";s:13:"2024/01/a.jpg";s:14:"original_image";s:9:"a-big.jpg";s:5:"sizes";a:1:{s:9:"thumbnail";a:1:{s:4:"file";s:13:"a-150x150.jpg";}}}'


def test_attachment_paths():
    atts = {"1": {"file": "2024/01/a.jpg", "meta": META}, "2": {"file": "woocommerce_uploads/p.zip"}}
    assert offload.attachment_paths(atts) == {
        "2024/01/a.jpg",
        "2024/01/a-big.jpg",
        "2024/01/a-150x150.jpg",
        "woocommerce_uploads/p.zip",
    }


def test_unlisted_sizes():
    local = ["2024/01/a-300x400.jpg", "2024/01/a-300x400.bk.jpg", "2024/01/b-300x400.jpg", "2024/02/a-300x400.jpg"]
    assert offload.unlisted_sizes(local, {"2024/01/a.jpg", "2024/01/c.jpg"}) == {"2024/01/a-300x400.jpg"}


def test_attachment_paths_include_alternative_formats():
    def s(x):
        return f's:{len(x)}:"{x}";'

    def source(mime, name):
        return f's:7:"sources";a:1:{{{s(mime)}a:1:{{{s("file")}{s(name)}}}}}'

    size = f's:9:"thumbnail";a:2:{{{s("file")}{s("a-150x150.avif")}{source("image/avif", "a-113x150.avif")}}}'
    meta = f'a:3:{{{s("file")}{s("2024/01/a.jpg")}s:5:"sizes";a:1:{{{size}}}{source("image/webp", "a.webp")}}}'
    assert offload.attachment_paths({"1": {"file": "2024/01/a.jpg", "meta": meta}}) == {
        "2024/01/a.jpg",
        "2024/01/a.webp",
        "2024/01/a-150x150.avif",
        "2024/01/a-113x150.avif",
    }


PREFIXES = ["cwicly", "fonts", "woocommerce_uploads", "wpo_wcpdf*", "fluentform"]


def test_plan_partitions():
    atts = {"2024/01/a.jpg", "2024/01/a-150x150.jpg", "woocommerce_uploads/p.zip", "2024/01/gone.jpg"}
    source = [
        "2024/01/a.jpg",
        "2024/01/a-150x150.jpg",
        "woocommerce_uploads/p.zip",
        "cwicly/css/x.css",
        "wpcodebox/index.php",
        "x.php",
        "2024/01/shell.phtml",
        "unknown/data.json",
    ]
    p = offload.plan(atts, source, prefixes=PREFIXES)
    assert p.offload == ["2024/01/a-150x150.jpg", "2024/01/a.jpg"]
    assert p.missing == ["2024/01/gone.jpg"]
    assert p.excluded_attachments == ["woocommerce_uploads/p.zip"]
    assert sorted(p.local) == [
        "cwicly/css/x.css",
        "unknown/data.json",
        "woocommerce_uploads/p.zip",
        "wpcodebox/index.php",
    ]
    assert sorted(p.executables) == ["2024/01/shell.phtml", "x.php"]
    inv = offload.inventory(p, PREFIXES)
    assert "unknown" in inv["excludePrefixes"] and "cwicly" in inv["excludePrefixes"]
    assert "2024" not in inv["excludePrefixes"]


def test_stub_only_when_exact():
    p = offload.plan(set(), ["wpcodebox/index.php"], prefixes=[], stub_ok=lambda path: False)
    assert p.executables == ["wpcodebox/index.php"] and p.local == []


def test_adopt():
    atts = {"a.jpg", "b.jpg", "c.jpg"}
    p = offload.plan(atts, ["a.jpg", "b.jpg"], prefixes=[], bucket=["b.jpg", "c.jpg"])
    assert p.adopted == ["b.jpg", "c.jpg"]
    assert p.offload == ["a.jpg"]
    assert p.missing == []
    p = offload.plan({"d.jpg"}, [], prefixes=[], bucket=[])
    assert p.missing == ["d.jpg"]


def test_excluded_globs():
    assert offload.excluded("wpo_wcpdf_9/x.pdf", ["wpo_wcpdf*"])
    assert offload.excluded("fluentform/temp/x", ["fluentform/temp"])
    assert not offload.excluded("fluentform/entries/x", ["fluentform/temp"])


DUMP = r"""CREATE TABLE `wp_options` (
INSERT INTO `wp_postmeta` VALUES (1,1,'_wp_attached_file','2024/01/a.jpg');
INSERT INTO `wp_posts` VALUES (2,'<img src=\"https://x.example/wp-content/uploads/Old%20Barn.jpg\"> https:\\/\\/x.example\\/wp-content\\/uploads\\/top.png\" https://x.example/wp-content/uploads/fluentform/private.pdf');
"""


def test_a_linked_file_outside_the_library_goes_to_the_bucket(tmp_path):
    path = tmp_path / "dump.sql"
    path.write_text(DUMP)
    assert dump.linked_uploads(path) == {"Old Barn.jpg", "top.png", "fluentform/private.pdf"}

    source = ["2024/01/a.jpg", "Old Barn.jpg", "top.png", "unlinked.jpg", "fluentform/private.pdf"]
    copied = []

    def rclone(argv):
        if argv[0] == "lsf":
            return 0, "\n".join(source)
        if argv[0] in ("copy", "check"):
            listed = open(argv[argv.index("--files-from-raw") + 1]).read().split("\n")[:-1]
            copied.append((argv[0], listed))
        return 0, ""

    args = SimpleNamespace(slug="x", path="/srv", dump=str(path), prefix="wp_", adopt=False, bucket="b", dry_run=False)
    assert offload.run_offload(args, rclone, tmp_path) == 0
    bucket = ["2024/01/a.jpg", "Old Barn.jpg", "top.png"]
    local = ["Old Barn.jpg", "fluentform/private.pdf", "top.png", "unlinked.jpg"]
    assert copied == [("copy", bucket), ("check", bucket), ("copy", local)]
    inv = json.loads((tmp_path / ".wordpress-nix-backup/inventory.json").read_text())
    assert inv["attachments"] == {"offloaded": 1, "adopted": 0, "missing": 0, "linked": 2}


def test_unused_image_copies_stay_behind(tmp_path):
    path = tmp_path / "dump.sql"
    path.write_text(
        "INSERT INTO `wp_x` VALUES ('{\\\\\"f\\\\\":\\\\\"used.png.webp\\\\\"}','https:\\\\/\\\\/x.example\\\\/My%20Barn.jpg.webp');\n"
    )
    copies = [
        "a.jpg.webp",
        "a.bk.jpg",
        "2024/b-1x1.PNG.avif",
        "used.png.webp",
        "My Barn.jpg.webp",
        "alone.jpg.webp",
        "c.webp",
    ]
    source = [*copies, "a.jpg", "2024/b-1x1.PNG", "used.png", "My Barn.jpg"]
    assert offload.unused_copies(copies, source, path) == {"a.jpg.webp", "a.bk.jpg", "2024/b-1x1.PNG.avif"}


def test_backup_archives_stay_behind(tmp_path):
    path = tmp_path / "dump.sql"
    path.write_text(DUMP)
    source = ["2024/01/a.jpg", "2024/01/a.jpg.webp", "keep.json", "backwpup-c33c0c-backups/old.zip"]
    packed = []

    def rclone(argv):
        if argv[0] == "lsf":
            return 0, "\n".join(source)
        if argv[0] == "copy" and not argv[-1].startswith("r2:"):
            packed.extend(open(argv[argv.index("--files-from-raw") + 1]).read().split("\n")[:-1])
        return 0, ""

    args = SimpleNamespace(slug="x", path="/srv", dump=str(path), prefix="wp_", adopt=False, bucket="b", dry_run=False)
    assert offload.run_offload(args, rclone, tmp_path) == 0
    assert packed == ["keep.json"]
