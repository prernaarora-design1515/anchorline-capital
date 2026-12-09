# Test fixtures

- `fed_press_all.xml` and `bea_rss.xml` are trimmed copies of the real public feeds, fetched 2026-12-09. They are US government works.
- `edgar_*.atom` and `form4.xml` are made up. They follow the EDGAR formats observed on 2026-12-09, but the companies, CIKs and accession numbers are fictional.
- The Alpaca news JSON, assets, bars and the SEC ticker map are built inside the tests. They are synthetic, and no Benzinga text is copied.
