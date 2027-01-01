---
title: Sanitize a copy of a site's database
description: Take the people and secrets out of a restored WordPress database with wp sanitize, so that a copy can go to someone who may not see the original.
order: 1
tags: [sanitize, restore, privacy, woocommerce, mariadb]
updated: 2027-01-01
---

`wp restore` brings a copy of the live database into the dev shell, with every customer, order, comment and API key in it. `wp sanitize` takes those out, in place, so that the copy can go to a contractor, a test server or an AI agent.

```sh
wp restore                                # the newest dev-restore dump
wp sanitize --plan                        # what each column and key gets; changes nothing
wp sanitize                               # do it
wp cache flush                            # if the site has an object cache
wp-admin-user                             # a local administrator: nobody else can sign in
wp db export --add-drop-table clean.sql   # hand on this file, and nothing else
```

> [!CAUTION]
> It destroys data and cannot be undone. It refuses `WP_ENV=production`, and a database whose `home` is not a local address, because that may be production.

| Flag             | Effect                                                                                      |
| ---------------- | ------------------------------------------------------------------------------------------- |
| `--plan`         | Print what each column, option and key gets, and change nothing. It prints no data.         |
| `--copy-of HOST` | The database still has the live address `HOST` as its `home`, and is a copy all the same.   |
| `--rules FILE`   | More rules, after the site's own `sanitize.toml`. Repeatable.                               |
| `--strict`       | Also refuse when a single word of a name is left (see below).                               |
| `--prefix P`     | The table prefix, when the database holds more than one WordPress.                          |

Outside the dev shell it is `wordpress-nix db sanitize`, which reads the connection from `DB_HOST`, `DB_NAME`, `DB_USER` and `DB_PASSWORD`. It exits 0 when the copy is sanitized, 1 when it refused or found something left, and 3 when MariaDB could not be reached.

## What it does

Text is blanked unless a rule keeps it or replaces it, in every table of the database, so an option or a plugin's table that nobody has thought about loses its contents instead of leaking them. Serialized PHP and JSON are taken apart and put together again, so they stay valid. No PHP runs and no plugin is loaded.

| Data                                                                | What happens                                                                      |
| ------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Published pages, posts, products, menus and widgets                 | Stay. Known names, emails, phone numbers and addresses in them are replaced.      |
| Drafts, private and password-protected posts, unknown post types    | The row stays, its text is blanked.                                               |
| Revisions, auto-drafts, metadata of deleted posts and users         | Go.                                                                               |
| Names, emails, logins, phone numbers, addresses                     | Replaced with made-up ones. The same value gets the same replacement everywhere.  |
| Orders                                                              | Stay, with made-up people. Notes are blanked; amounts, dates and products stay.   |
| Comments and reviews                                                | The author is made up, the text is blanked.                                       |
| Form entries                                                        | The fields that are recognized are made up, the rest is blanked.                  |
| Passwords, API keys, licenses, tokens, webhook secrets              | Blanked or gone.                                                                  |
| Sessions, logs, queues, transients                                  | Every row goes, as do cron events with arguments.                                 |
| Site settings                                                       | The known ones stay. An unknown option keeps its structure and loses its text.    |
| Tables without a primary key, or whose key is text about somebody   | Every row goes.                                                                   |
| Uploaded files                                                      | Not touched: they are not in the database.                                        |

It all happens in one transaction. Before it is committed, the whole database is searched for the values that were replaced. A full name, an email address or a phone number that is still there undoes all of it, and the report names the place, never the value:

```text
db sanitize: real values are left. Nothing was changed.
  wp_acme_report.query: name (1)
```

A single word of a name, as in a page about "Birch furniture", is only a warning, because it is as often an ordinary word. Look at each place, or use `--strict`.

Tables that are MyISAM become InnoDB first, because MyISAM has no transactions. That is the one change that stays when a run is undone.

## Rules for a site

wordpress-nix ships rules for WordPress, WooCommerce and common plugins ([`sanitize.toml`](../../py/wordpress_nix_tools/wordpress_nix_tools/db/sanitize.toml)). A site adds its own in a `sanitize.toml` at the root of its repository, and the site's win.

```toml
content = ["event"]                       # post types whose published posts keep their text
empty = ["acme_chat"]                     # tables whose rows go
keep = ["postmeta.hero_*"]                # text that stays
settings = ["options.acme_settings"]      # stays, but for credentials and contacts in it
clear = ["acme_visits.seen_at"]           # goes, numbers and dates included
allow = ["Test Customer"]                 # made-up values that may be left

[fake]                                    # gets a made-up value
"acme_members.driver" = "name"
"options.acme_settings.owner" = "name"
```

A pattern is `table.column`, with `*` and `?`, and the table without its prefix. In `options` and the `*meta` tables it is `table.key`, and `table.key.entry` is one entry inside a serialized or JSON value. The pattern that says most wins. The kinds of `[fake]` are `first`, `last`, `name`, `email`, `login`, `phone`, `street`, `city`, `zip`, `company` and `code`.

Start with `--plan`, and look for what the site needs that is blanked: custom post types, a page builder's fields, the settings of its own plugins.

## What it does not promise

- **A person who appears only in published text is not found.** The search knows the names, addresses, emails and phone numbers that were in a field for them: a user, a customer, a comment's author. A staff page or a testimonial keeps the name of somebody who is none of those. So do a picture's title and caption, a category and a widget. It was public on the site already, but read those pages before you call the copy anonymous.
- The site itself is not hidden: its name, its pages, its products and its address stay.
- Dates, amounts and who bought what stay. Somebody who knows that one customer ordered one unusual item on one day can still recognize them.
- Only the database is sanitized. The uploads, the dumps in the dev shell, the `dev-restore` file and MariaDB's data directory still hold real data.
