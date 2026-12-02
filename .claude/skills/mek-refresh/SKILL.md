---
name: mek-refresh
description: Refreshes the mek.am Shopify store with today's brand prices — runs zara-scout, mango-scout and massimo-dutti-scout in parallel, then mek-sync to apply the results, and reports in Armenian. Use for "/mek-refresh", "tarmacru gnery", "lcru tarm info", "update prices", a scheduled daily run, or before adding new products. Optional arguments: brands to check (e.g. "mango"), and "new N women|men" to also look for N new items per brand.
---

# mek-refresh

1. **List what the store sells.** With the Shopify connector (`graphql_query`, `store: "dh2f-icabdv-my.myshopify.com"` while it is a PreviewStore), read all products: `id title vendor status tags descriptionHtml`, variants `price compareAtPrice`, `metafields(namespace: "mek")`. Group them by vendor. The English name is `mek.source_title_en`, or the bold first line of the description ("Zara · Satin Lapel Blazer").

2. **Run the scouts in parallel** — one `Agent` call each, in a single message, only for brands in the arguments (default: every brand the store sells, plus Massimo Dutti if new items were asked for):
   - `zara-scout`, `mango-scout`, `massimo-dutti-scout`.
   - Give each: its products (Shopify id, English name, `mek.source_ref`, `mek.url_eu`, `mek.url_local`, current price and compare-at price), today's date, and — only if asked — "find N new candidates, <gender>, blazers" (or the category asked for).
   - Tell each to return JSON only.

3. **Apply**: one `Agent` call to `mek-sync` with all scout JSON reports pasted in full, and whether new candidates were requested.

4. **Report** mek-sync's Armenian summary to the user as it is. If a scout was blocked or found nothing, say so plainly; do not fill gaps with guesses.

If the `mek-catalog` MCP tools are not loaded, everyone can run them from Bash: `python3 mek/mcp/server.py call <tool> '<json>'` (`python3 mek/mcp/server.py tools` lists them).
