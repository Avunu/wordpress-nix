# Changelog

## [3.7.0](https://github.com/Avunu/wordpress-nix/compare/v3.6.0...v3.7.0) (2027-01-02)


### Features

* sanitize a copy of a site's database ([#171](https://github.com/Avunu/wordpress-nix/issues/171)) ([10ff8e8](https://github.com/Avunu/wordpress-nix/commit/10ff8e85670c10df2737528ccada4ce5e0ef1a43))

## [3.6.0](https://github.com/Avunu/wordpress-nix/compare/v3.5.1...v3.6.0) (2027-01-01)


### Features

* **mu-plugins:** mail plugins' credentials from the environment ([#168](https://github.com/Avunu/wordpress-nix/issues/168)) ([3d77a7c](https://github.com/Avunu/wordpress-nix/commit/3d77a7c1bc6ababd3e0b5e264e23bcf989d0ecbe))
* **site:** send the dump compressed to the node ([#165](https://github.com/Avunu/wordpress-nix/issues/165)) ([5bcffef](https://github.com/Avunu/wordpress-nix/commit/5bcffef7766913b78a121450d2f46a89af5c0377))


### Bug Fixes

* **verify:** follow a homepage that redirects to itself with a query ([#167](https://github.com/Avunu/wordpress-nix/issues/167)) ([5194d04](https://github.com/Avunu/wordpress-nix/commit/5194d04c978c065fe0f53369d1defc8077e4b4ae))

## [3.5.1](https://github.com/Avunu/wordpress-nix/compare/v3.5.0...v3.5.1) (2026-12-31)


### Bug Fixes

* **cutover:** replace a database whose tables refer to each other ([#163](https://github.com/Avunu/wordpress-nix/issues/163)) ([ac626f3](https://github.com/Avunu/wordpress-nix/commit/ac626f36b84bb1b60fa14ca381ecc1d79a1c8564))
* **module:** serve assets enqueued by their path on the server ([#162](https://github.com/Avunu/wordpress-nix/issues/162)) ([b336dbb](https://github.com/Avunu/wordpress-nix/commit/b336dbb636108227b1e6bdd3aee37d1ae1af7c5f))

## [3.5.0](https://github.com/Avunu/wordpress-nix/compare/v3.4.1...v3.5.0) (2026-12-30)


### Features

* **media:** leave an image optimizer's unused copies behind ([#161](https://github.com/Avunu/wordpress-nix/issues/161)) ([f817421](https://github.com/Avunu/wordpress-nix/commit/f817421908116adcca26cfb893dc1de6f947533d))


### Bug Fixes

* **module:** give wp-cli its own memory limit ([#157](https://github.com/Avunu/wordpress-nix/issues/157)) ([01c23b7](https://github.com/Avunu/wordpress-nix/commit/01c23b7cc374a869e1d779a0148d281aa0388525))
* **module:** keep WordPress Download Manager's files private ([#160](https://github.com/Avunu/wordpress-nix/issues/160)) ([bfa50b7](https://github.com/Avunu/wordpress-nix/commit/bfa50b73780656264a401bc5e5fcfb7fad526161))

## [3.4.1](https://github.com/Avunu/wordpress-nix/compare/v3.4.0...v3.4.1) (2026-12-30)


### Bug Fixes

* **legacy:** pull works with ControlPersist; verify leaves out Elementor's caches ([#153](https://github.com/Avunu/wordpress-nix/issues/153)) ([cb58530](https://github.com/Avunu/wordpress-nix/commit/cb58530370d30275e85fb6b78564a3926875b60b))
* **media:** copy an image's alternative formats to the bucket ([#150](https://github.com/Avunu/wordpress-nix/issues/150)) ([3db7f66](https://github.com/Avunu/wordpress-nix/commit/3db7f663abef30d3d7c96d1ac18c3e484e52361d))
* **media:** copy the image sizes a theme made itself ([#152](https://github.com/Avunu/wordpress-nix/issues/152)) ([e2ff032](https://github.com/Avunu/wordpress-nix/commit/e2ff03276e69a83b794814e42f8bc971f11b6f6a))
* **site:** the import makes sure its plugins stay active ([#151](https://github.com/Avunu/wordpress-nix/issues/151)) ([0ca0860](https://github.com/Avunu/wordpress-nix/commit/0ca08601c5026d5bc3a21b9ec6ca8d7a3726a758))
* **tools:** build with flit_core 4 too ([#155](https://github.com/Avunu/wordpress-nix/issues/155)) ([b4e349b](https://github.com/Avunu/wordpress-nix/commit/b4e349ba09dd8733802aa620018eee81d9a7f091))

## [3.4.0](https://github.com/Avunu/wordpress-nix/compare/v3.3.0...v3.4.0) (2026-12-29)


### Features

* writable plugin directories, and cutover, rules and verify for sites off the usual hostnames ([#144](https://github.com/Avunu/wordpress-nix/issues/144)) ([93db343](https://github.com/Avunu/wordpress-nix/commit/93db3430d25672a9dd4c22ef072c291dabbe925f))


### Bug Fixes

* **module:** close WordPress's web installer ([#146](https://github.com/Avunu/wordpress-nix/issues/146)) ([125ef96](https://github.com/Avunu/wordpress-nix/commit/125ef96ce1656bfc45bc3e3eac2803a23a584d4d))
* **site:** a plugin's own libraries reach the autoloader; pages' images reach the bucket ([#148](https://github.com/Avunu/wordpress-nix/issues/148)) ([68f61e2](https://github.com/Avunu/wordpress-nix/commit/68f61e26ba492f97653a85b7e957bc0ac9bfbe5f))


### Performance Improvements

* **tests:** do not fsync the disks of VM tests ([#149](https://github.com/Avunu/wordpress-nix/issues/149)) ([e26a7d2](https://github.com/Avunu/wordpress-nix/commit/e26a7d2c01288381ea7c9bbfec6f4db068144981))

## [3.3.0](https://github.com/Avunu/wordpress-nix/compare/v3.2.0...v3.3.0) (2026-12-24)


### Features

* a public binary cache at cache.avunu.io/wordpress-nix ([#139](https://github.com/Avunu/wordpress-nix/issues/139)) ([81c7245](https://github.com/Avunu/wordpress-nix/commit/81c72459f0f8e37cd596d1708aafae129927f60e))

## [3.2.0](https://github.com/Avunu/wordpress-nix/compare/v3.1.2...v3.2.0) (2026-12-23)


### Features

* **ci:** replace the Attic cache with niks3 ([#127](https://github.com/Avunu/wordpress-nix/issues/127)) ([02b1698](https://github.com/Avunu/wordpress-nix/commit/02b1698b88a4ac5513ea401bd138fa2070d6713a))
* sign in through avunu/jwt-auth, and challenge the login page ([#138](https://github.com/Avunu/wordpress-nix/issues/138)) ([053085e](https://github.com/Avunu/wordpress-nix/commit/053085efdc7acd01068d43f0b57fc578c90e3e8e))

## [3.1.2](https://github.com/Avunu/wordpress-nix/compare/v3.1.1...v3.1.2) (2026-12-13)


### Bug Fixes

* **site:** keep package shebangs as published ([#121](https://github.com/Avunu/wordpress-nix/issues/121)) ([19e6fe5](https://github.com/Avunu/wordpress-nix/commit/19e6fe590885f7809c7863662a13e0fdcca9b5d3))

## [3.1.1](https://github.com/Avunu/wordpress-nix/compare/v3.1.0...v3.1.1) (2026-12-13)


### Bug Fixes

* site deps, merge and audit jobs run on the caller's runner, not ubuntu-latest ([#119](https://github.com/Avunu/wordpress-nix/issues/119)) ([707e376](https://github.com/Avunu/wordpress-nix/commit/707e376854b8f7418a30a5b729c82734132f9f8e))
* **site:** drop package dotenv files; lint fails only on parse errors ([#117](https://github.com/Avunu/wordpress-nix/issues/117)) ([daf5fe6](https://github.com/Avunu/wordpress-nix/commit/daf5fe674ab65789ff8adf57f39d3b6d1c74ac9e))
* **site:** smoke activates plugins in passes, visits wp-admin, sizes WooCommerce sites ([#118](https://github.com/Avunu/wordpress-nix/issues/118)) ([5076397](https://github.com/Avunu/wordpress-nix/commit/5076397b309fc6b6fa0b275c6a6c9ab136c501ef))

## [3.1.0](https://github.com/Avunu/wordpress-nix/compare/v3.0.3...v3.1.0) (2026-12-11)


### Features

* merge-on-green for sites no required checks can protect; Wordfence optional ([#114](https://github.com/Avunu/wordpress-nix/issues/114)) ([56712d7](https://github.com/Avunu/wordpress-nix/commit/56712d7076e9d1dee6c659a60e0b5bbab76f288a))

## [3.0.3](https://github.com/Avunu/wordpress-nix/compare/v3.0.2...v3.0.3) (2026-12-11)


### Bug Fixes

* a conversion's site facts survive `wordpress-nix sync` ([#111](https://github.com/Avunu/wordpress-nix/issues/111)) ([5e27074](https://github.com/Avunu/wordpress-nix/commit/5e27074250b04f37576767f7dbe5f0c3669e861c))

## [3.0.2](https://github.com/Avunu/wordpress-nix/compare/v3.0.1...v3.0.2) (2026-12-10)


### Bug Fixes

* the committed-PHP lint fails on parse errors only, not deprecations ([#109](https://github.com/Avunu/wordpress-nix/issues/109)) ([71633aa](https://github.com/Avunu/wordpress-nix/commit/71633aacda49ac766ec98ca7d48588f216747195))

## [3.0.1](https://github.com/Avunu/wordpress-nix/compare/v3.0.0...v3.0.1) (2026-12-10)


### Bug Fixes

* name the repository Avunu/wordpress-nix everywhere ([#107](https://github.com/Avunu/wordpress-nix/issues/107)) ([a23ebf2](https://github.com/Avunu/wordpress-nix/commit/a23ebf2cd4c29447b3c1bb77c9c0dc19026a2ea2))

## [3.0.0](https://github.com/Avunu/wordpress-nix/compare/v3.0.0...v3.0.0) (2026-12-09)


### Continuous Integration

* release wordpress-nix with release-please, as frappe-nix and odoo-nix do ([#105](https://github.com/Avunu/wordpress-nix/issues/105)) ([0e43597](https://github.com/Avunu/wordpress-nix/commit/0e4359707c1e6cad80872a9ae54ce83f14fa900b))
