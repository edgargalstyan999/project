# mek.am

Yerevan shop (Shopify) that sells European brands (Zara, Mango, Massimo Dutti) at European prices, like Ably. The buyer pays in AMD; mek buys from the brand's Spain site on the buyer's behalf and ships with ONEX/Globbing in 2–3 weeks.

- Store: Shopify PreviewStore `dh2f-icabdv-my.myshopify.com` (pass as `store` to Shopify tools until the owner saves it to their account). Theme `gid://shopify/OnlineStoreTheme/157346955333` — block-based, Tailwind, no sections; read its `AGENTS.md` before editing.
- Customer-facing text: literary Armenian only ("Դուք", "է"), minimal black/white style, moderate symmetric headings. Theme copy lives in `locales/en.default.json`.
- Price: `mek = round(EUR × 475 + 4,400, 100)` AMD; compare-at = the brand's Armenia price. Config in `mek/config/pricing.json`; change it only on the owner's instruction.
- Each product keeps its sources in `mek.*` metafields (source_ref, price_eur, price_local_amd, url_eu, url_local, checked_at).

## Keeping prices fresh

- `/mek-refresh` (`.claude/skills/mek-refresh`) runs the per-brand scouts (`.claude/agents/*-scout.md`) in parallel, then `mek-sync`, which applies the results to Shopify.
- `mek-catalog` MCP server (`mek/mcp/server.py`, registered in `.mcp.json`): pricing formula, keep/update/review decisions, Armenian description and `productSet` input. Also usable as a CLI: `python3 mek/mcp/server.py call mek_price '{"price_eur": 39.99, "price_local_amd": 27900}'`.
- Live prices come from Apify (`apify_prices` in mek-catalog; actors and the per-run cost cap in `mek/config/apify.json`, category URLs per market in `mek/config/brands.json`). The Apify token is a saved network credential for `api.apify.com` in the cloud, or `APIFY_TOKEN` on a computer — never in the repo. The brands' own sites block direct fetches.
- Adding a brand: add it to `mek/config/brands.json` and copy a scout file.
- Never invent a price. Unconfirmed prices go to `mek-review`; new items are created as DRAFT for the owner to publish.
