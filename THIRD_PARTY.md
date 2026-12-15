# Chart library, artwork and benchmark data

## Apache ECharts 6.1.0

The chart bundle [echarts.min.js](static/lib/echarts.min.js) is an unmodified
copy of `dist/echarts.min.js` from the [official npm archive](https://registry.npmjs.org/echarts/-/echarts-6.1.0.tgz).
It retains its embedded notices. The archive's SHA-512 integrity value was
checked against the [npm metadata](https://registry.npmjs.org/echarts/6.1.0).
The JavaScript file has SHA-256
`b66b25aeb4df84e33199dc21694014d336d222cbd9deb0e5a7c14bd6aa0d0fd0`.

Apache ECharts, Copyright 2017–2026 The Apache Software Foundation.
The following files accompany the bundle and must remain with it in releases.

- [Apache License 2.0 and component notes](static/lib/echarts-6.1.0/LICENSE)
- [Apache ECharts NOTICE](static/lib/echarts-6.1.0/NOTICE)
- [D3 BSD 3-Clause license](static/lib/echarts-6.1.0/licenses/LICENSE-d3)

See [section 4 of the Apache license](https://www.apache.org/licenses/LICENSE-2.0#redistribution).

## StratScorer favicon

The [vector artwork](static/favicon.svg) was created for DutchCryptoDad's
StratScorer project with AI assistance, using original geometric paths.
The [ICO fallback](static/favicon.ico) contains PNG renders at 16, 24, 32,
48, 64, 128 and 256 pixels. Both files are distributed with the project
under [AGPL-3.0-only](LICENSE).

## BTC/USDT daily data

The public source release includes a [checksum manifest](btc-data/binance-spot.sha256)
and a [local download tool](deployment/download_btc_benchmark.py). Market data is
excluded from the project's license grant and public export. Check the
[provider terms](https://www.binance.com/en/terms) before downloading or using
the data. Keep local copies out of source distributions.

The optional download reads 112 [Binance Spot monthly kline archives](https://github.com/binance/binance-public-data)
for BTCUSDT, interval 1d, from August 2017 through November 2026. Each pinned
SHA-256 was checked against the provider's corresponding .CHECKSUM file.
It selects 3,393 UTC days from 2017-08-17 through 2026-11-30 inclusive.
Open, high, low and close are USDT per BTC. Volume is in BTC. The downloader
converts Unix opening times to UTC midnight (milliseconds before 2025,
microseconds thereafter), keeps those five numeric fields as doubles, and
discards other columns and dates after the monthly cutoff. The installer, Admin
and the CLI flags `--latest` and `--update` extend this base with closed UTC days
from Binance Spot daily archives. Each daily ZIP is verified against the provider's
corresponding .CHECKSUM fetched at download time. These later checksums are not
pinned in the repository. No missing prices are interpolated.
Feather container bytes can vary by library version. The download reports
the SHA-256 of the file actually installed. The pinned archives identify
the input independently of Feather serialization.

See [installation](docs/01_INSTALLATION.md) and [coverage](docs/18_REGIME_STRESS_AND_BTC_COMPARISON.md).
