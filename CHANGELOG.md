# Changelog

## [0.9.0](https://github.com/Aetf/hass-proflame/compare/v0.8.1...v0.9.0) (2026-12-25)


### ⚠ BREAKING CHANGES

* the "Automatic control" binary sensor is replaced by a sensor naming who controls the fire.

### Features

* follow the handset's own thermostats, and leave the fire to them ([ac18550](https://github.com/Aetf/hass-proflame/commit/ac185504ef89c39bb75267787ed62c4ecdf1a155))


### Bug Fixes

* start a fresh fireplace from the state its handset was learned with ([#28](https://github.com/Aetf/hass-proflame/issues/28)) ([3bccd54](https://github.com/Aetf/hass-proflame/commit/3bccd54336dddf93796ee24b63745566f47e03e8))

## [0.8.1](https://github.com/Aetf/hass-proflame/compare/v0.8.0...v0.8.1) (2026-12-12)


### Bug Fixes

* **deps:** update proflame to 0.2.1 ([#26](https://github.com/Aetf/hass-proflame/issues/26)) ([426cc45](https://github.com/Aetf/hass-proflame/commit/426cc45c30ed0a91fa91ec9419c2caa7d6b56716))

## [0.8.0](https://github.com/Aetf/hass-proflame/compare/v0.7.0...v0.8.0) (2026-12-12)


### ⚠ BREAKING CHANGES

* on Home Assistant before 2026.12, an ESPHome radio can no longer be the receiver. Until the fireplace is moved to another receiver, it reports the missing receiver as a repair issue.

### Bug Fixes

* hear ESPHome radios only through their receiver entity ([#24](https://github.com/Aetf/hass-proflame/issues/24)) ([0c06dbe](https://github.com/Aetf/hass-proflame/commit/0c06dbe6a98796e589302a845174cf2a01c0197e))

## [0.7.0](https://github.com/Aetf/hass-proflame/compare/v0.6.0...v0.7.0) (2026-12-06)


### Features

* fix missing-radio repair issues through reconfigure ([b612af2](https://github.com/Aetf/hass-proflame/commit/b612af28d2851eb13049ee69868bd780d3af0358))

## [0.6.0](https://github.com/Aetf/hass-proflame/compare/v0.5.0...v0.6.0) (2026-12-06)


### Features

* listen through radio_frequency receiver entities ([ed6e318](https://github.com/Aetf/hass-proflame/commit/ed6e31887a2bc1b69deaa57c1677a8dbba024d18))
* raise a repair issue when a configured radio is gone ([614202d](https://github.com/Aetf/hass-proflame/commit/614202df3fa52618e11e8282c8ca9698441b3955))

## [0.5.0](https://github.com/Aetf/hass-proflame/compare/v0.4.1...v0.5.0) (2026-12-05)


### Features

* log every burst a receiver hears, timings and all ([5ad9e30](https://github.com/Aetf/hass-proflame/commit/5ad9e30e32b684299da7052e53ba2a8bd5c75227))
* log every point where a reception can go missing ([a88eee5](https://github.com/Aetf/hass-proflame/commit/a88eee512207d627e365915c286b20bee0f82e35))

## [0.4.1](https://github.com/Aetf/hass-proflame/compare/v0.4.0...v0.4.1) (2026-12-05)


### Bug Fixes

* hear the handset through receivers that merge repeats into one burst ([09e68eb](https://github.com/Aetf/hass-proflame/commit/09e68ebe0fb82c6ffc5a9434d5c6c6ff2f27821e))
* map light brightness to the nearest of the six levels ([#17](https://github.com/Aetf/hass-proflame/issues/17)) ([d17f8b9](https://github.com/Aetf/hass-proflame/commit/d17f8b9606f1fa29f6cbb9a0f8ac1171eeedb45f))

## [0.4.0](https://github.com/Aetf/hass-proflame/compare/v0.3.0...v0.4.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* the state re-send is off by default (interval 0). Entries that saved an interval in their options keep it, and from now on re-send only an extinguished fire.

### Features

* replace SIT's brand images with original artwork ([e392159](https://github.com/Aetf/hass-proflame/commit/e392159439ffe90cf34c145aa95ce58648c0dbe8))


### Bug Fixes

* re-send only an extinguished fire, and only when opted in ([0b7e572](https://github.com/Aetf/hass-proflame/commit/0b7e5722dcfbbc877e366e5454a28be11df2cfd5))

## [0.3.0](https://github.com/Aetf/hass-proflame/compare/v0.2.0...v0.3.0) (2026-09-12)


### Features

* choose the receiver independently of the transmitter ([59d1afb](https://github.com/Aetf/hass-proflame/commit/59d1afb6d26d11c6f739034b35bd84c0238b3fc8))
* hear the handset through an ESPHome receiver ([16f8ec1](https://github.com/Aetf/hass-proflame/commit/16f8ec1e9f0f7e3db25718433f5aaf5ae0033801))
* list and preselect only receivers confirmed to hear ([75c8cc3](https://github.com/Aetf/hass-proflame/commit/75c8cc36282b6f48e404de18570ac674ce54eacc))


### Bug Fixes

* carry the inter-frame gap in the command timings ([da0a1dc](https://github.com/Aetf/hass-proflame/commit/da0a1dc892b5a7afd7d31a9ccd760eba4619411d))
* require proflame 0.1.1, which decodes frames ending on a space ([3ae9a73](https://github.com/Aetf/hass-proflame/commit/3ae9a73c4a65834567dd5695b94d56ae1c95714b))

## [0.2.0](https://github.com/Aetf/hass-proflame/compare/v0.1.0...v0.2.0) (2026-08-20)


### Features

* ship the Proflame brand images, and drop the HACS brands workaround ([72c1c37](https://github.com/Aetf/hass-proflame/commit/72c1c37e321cc4602d2bbaaa1e9a221a4d20c5e7))

## 0.1.0 (2026-08-20)


### Features

* depend on the published proflame protocol library ([fd3977c](https://github.com/Aetf/hass-proflame/commit/fd3977cc6d5ba90937ece55192947e62b0ceb445))


### Bug Fixes

* drop the null switch name from the translations, ignore brands for now ([6c0dec7](https://github.com/Aetf/hass-proflame/commit/6c0dec704350e2af09142ba5a3e8e8239657db97))
