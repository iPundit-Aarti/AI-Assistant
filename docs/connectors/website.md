# Website connector

The website connector crawls HTML pages from explicitly allowed domains. It
honors each site's `robots.txt`, follows same-allow-list links when no sitemap
is configured, and limits each crawl by depth and page count. A configured
sitemap supplies the page list instead of recursive link discovery.

Configure:

- `start_urls`: one or more HTTP or HTTPS URLs.
- `allowed_domains`: exact hostnames that may be fetched. Add each hostname
  used by a start URL, redirect, sitemap, or page link.
- `max_depth`: recursive link depth (default 3, maximum 10).
- `max_pages`: maximum number of pages per crawl (default 1,000, maximum 10,000).
- `include_patterns` and `exclude_patterns`: optional glob patterns matched
  against the complete URL. Exclusions take precedence.
- `sitemap_url`: optional sitemap XML URL. Only its listed pages are crawled.
- `allow_private_network`: disabled by default. An administrator may enable
  this only for a trusted intranet; it permits loopback, private, and
  link-local addresses, including cloud metadata endpoints.

Redirect targets are checked against both the allowed domains and the
private-network policy. DNS hostnames are resolved before each request, and
the request is refused if any returned address is non-global. The connector
also rejects embedded URL credentials.

An optional `request_header_name` and `request_header_value` can be supplied
through the source's encrypted secrets fields for sites requiring a header.
HTML pages are passed downstream as `text/html` after navigation, footer,
script, and style elements have been removed; the existing Docling extractor
converts the cleaned page into document text. PDF responses are passed to
Docling as PDF bytes.

Use **Test connection** before saving a source. The connector returns page
URLs as document IDs and has no incremental cursor, so each sync lists the
current crawl and the normal source sync identifies removed pages.
