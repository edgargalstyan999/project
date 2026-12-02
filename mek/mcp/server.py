#!/usr/bin/env python3
"""mek-catalog: pricing and product-data tools for the mek.am Shopify store.

Runs as an MCP server over stdio (no third-party packages), or as a CLI:

    python3 mek/mcp/server.py                      # MCP server (stdio)
    python3 mek/mcp/server.py call mek_price '{"price_eur": 39.99, "price_local_amd": 27900}'
    python3 mek/mcp/server.py tools                # list tools

The tools never touch the network or Shopify. They turn prices that a scout
found into the numbers, Armenian copy and Shopify inputs the store uses, so
every product follows the same formula and wording.
"""

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICING = json.loads((ROOT / "config" / "pricing.json").read_text(encoding="utf-8"))
BRANDS = json.loads((ROOT / "config" / "brands.json").read_text(encoding="utf-8"))
APIFY = json.loads((ROOT / "config" / "apify.json").read_text(encoding="utf-8"))
APIFY_API = "https://api.apify.com/v2"

COLLECTIONS = {"women": "gid://shopify/Collection/322105704517"}
SIZE_OPTION = "Չափս"
DEFAULT_SIZES = ["XS", "S", "M", "L", "XL"]
SERVER_INFO = {"name": "mek-catalog", "version": "1.0.0"}


# ---------- helpers ----------

def brand_key(brand):
    key = str(brand or "").strip().lower().replace(" ", "-")
    if key not in BRANDS:
        raise ValueError(f"Unknown brand '{brand}'. Known: {', '.join(BRANDS)}")
    return key


def fmt_amd(value):
    return f"{int(value):,} AMD"


def fmt_eur(value):
    return f"€{float(value):.2f}"


def round_to(value, step):
    # Round half up to the nearest step (Python's round() is banker's rounding).
    return int(math.floor(value / step + 0.5) * step)


def compute_mek(price_eur):
    raw = float(price_eur) * PRICING["eur_amd_rate"] + PRICING["service_fee_amd"]
    return round_to(raw, PRICING["round_to_amd"])


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return slug or "product"


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------- tools ----------

def tool_mek_price(args):
    price_eur = float(args["price_eur"])
    local = args.get("price_local_amd")
    mek = compute_mek(price_eur)
    out = {
        "price_eur": price_eur,
        "mek_amd": mek,
        "formula": f"round({price_eur} × {PRICING['eur_amd_rate']} + {PRICING['service_fee_amd']}, {PRICING['round_to_amd']})",
        "price_local_amd": local,
        "listable": True,
        "reason": "No Yerevan price to compare against; list without a compare-at price.",
    }
    if local is not None:
        local = int(local)
        saving = local - mek
        out.update(
            saving_amd=saving,
            saving_pct=round(saving * 100 / local, 1) if local else None,
            listable=saving >= PRICING["min_saving_amd"],
            reason=(
                f"mek is {fmt_amd(saving)} cheaper than the Yerevan shop."
                if saving >= PRICING["min_saving_amd"]
                else f"Saving {fmt_amd(saving)} is below the minimum {fmt_amd(PRICING['min_saving_amd'])}: do not list, or tag for review."
            ),
        )
    return out


def tool_brand_info(args):
    if args.get("brand"):
        key = brand_key(args["brand"])
        return {key: BRANDS[key]}
    return BRANDS


def description_html(brand, title_en, price_eur, price_local_amd, mek_amd):
    b = BRANDS[brand]
    items = [f"<li>{b['name']} Իսպանիա՝ {fmt_eur(price_eur)}</li>"]
    if price_local_amd is not None:
        items.append(f"<li>{b['name']} Հայաստան՝ {fmt_amd(price_local_amd)}</li>")
    items.append(f"<li>mek՝ {fmt_amd(mek_amd)}</li>")
    return (
        f"<p><strong>{b['name']} · {title_en}</strong></p>"
        "<p>Գինը վերջնական է․ այն ներառում է ապրանքի արժեքը, առաքումը մինչև Երևան և մեր ծառայությունը։</p>"
        "<ul>\n" + "\n".join(items) + "\n</ul>"
        f"<p>Ապրանքը գնում ենք {b['genitive_hy']} պաշտոնական կայքից Ձեր անունից և 2–3 շաբաթում առաքում Երևան։ "
        f"mek-ը {b['name']} ընկերության հետ կապված չէ։</p>"
    )


def metafield_list(args, checked_at=None):
    fields = [
        ("brand", "single_line_text_field", BRANDS[brand_key(args["brand"])]["name"]),
        ("source_title_en", "single_line_text_field", args.get("title_en")),
        ("source_ref", "single_line_text_field", args.get("ref")),
        ("price_eur", "number_decimal", None if args.get("price_eur") is None else f"{float(args['price_eur']):.2f}"),
        ("price_local_amd", "number_integer", None if args.get("price_local_amd") is None else str(int(args["price_local_amd"]))),
        ("url_eu", "url", args.get("url_eu")),
        ("url_local", "url", args.get("url_local")),
        ("checked_at", "date_time", checked_at or args.get("checked_at") or now_iso()),
    ]
    return [
        {"namespace": "mek", "key": k, "type": t, "value": v}
        for k, t, v in fields
        if v not in (None, "")
    ]


def tool_product_input(args):
    brand = brand_key(args["brand"])
    price = tool_mek_price(args)
    if not price["listable"]:
        return {"ok": False, "reason": price["reason"], "price": price}
    mek = price["mek_amd"]
    local = args.get("price_local_amd")
    gender = args.get("gender", "women")
    sizes = args.get("sizes") or DEFAULT_SIZES
    collections = args.get("collection_ids")
    if collections is None:
        collections = [COLLECTIONS[gender]] if gender in COLLECTIONS else []
    variants = []
    for size in sizes:
        v = {
            "optionValues": [{"optionName": SIZE_OPTION, "name": size}],
            "price": str(mek),
            "inventoryPolicy": "CONTINUE",
        }
        if local is not None:
            v["compareAtPrice"] = str(int(local))
        variants.append(v)
    product = {
        "title": args["title_hy"],
        "handle": args.get("handle") or f"{brand}-{slugify(args['title_en'])}",
        "vendor": BRANDS[brand]["name"],
        "productType": args.get("product_type_hy", "Բլեյզեր"),
        "status": args.get("status", "DRAFT"),
        "tags": sorted({args.get("type_tag", "blazer"), gender, brand}),
        "collections": collections,
        "descriptionHtml": description_html(brand, args["title_en"], args["price_eur"], local, mek),
        "productOptions": [{"name": SIZE_OPTION, "values": [{"name": s} for s in sizes]}],
        "variants": variants,
        "metafields": metafield_list({**args, "brand": brand}),
    }
    warnings = []
    if gender not in COLLECTIONS and args.get("collection_ids") is None:
        warnings.append(f"No '{gender}' collection is known yet; pass collection_ids or create the collection first.")
    return {"ok": True, "price": price, "productSetInput": product, "warnings": warnings}


def tool_price_update(args):
    """Decide what to do with an existing product after a fresh price check."""
    brand = brand_key(args["brand"])
    if args.get("available") is False:
        return {
            "action": "review",
            "reason": "The brand no longer sells this item. Tag 'mek-unavailable'; do not archive or delete without the owner.",
            "tags_to_add": ["mek-unavailable"],
        }
    price = tool_mek_price(args)
    cur_price = int(args["current_price_amd"])
    cur_compare = args.get("current_compare_amd")
    new_price = price["mek_amd"]
    new_compare = args.get("price_local_amd")
    change_pct = abs(new_price - cur_price) * 100 / cur_price if cur_price else 100
    base = {
        "brand": BRANDS[brand]["name"],
        "price": price,
        "current": {"price_amd": cur_price, "compare_amd": cur_compare},
        "new": {"price_amd": new_price, "compare_amd": new_compare},
        "change_pct": round(change_pct, 1),
    }
    if not price["listable"]:
        return {**base, "action": "review", "reason": price["reason"], "tags_to_add": ["mek-review"]}
    if change_pct > PRICING["max_price_change_pct_without_review"]:
        return {
            **base,
            "action": "review",
            "reason": f"Price would move {change_pct:.1f}% — over the {PRICING['max_price_change_pct_without_review']}% limit for automatic changes. Check it is the same item and not a misread.",
            "tags_to_add": ["mek-review"],
        }
    same_compare = (cur_compare is None and new_compare is None) or (
        cur_compare is not None and new_compare is not None and int(float(cur_compare)) == int(new_compare)
    )
    if new_price == cur_price and same_compare:
        return {**base, "action": "no_change", "reason": "Prices unchanged; refresh checked_at only.", "tags_to_remove": ["mek-review"]}
    return {
        **base,
        "action": "update",
        "reason": "Apply the new price, compare-at price and description; refresh the metafields.",
        "descriptionHtml": description_html(brand, args.get("title_en", ""), args["price_eur"], new_compare, new_price)
        if args.get("title_en")
        else None,
        "tags_to_remove": ["mek-review"],
    }


def tool_metafields(args):
    brand_key(args["brand"])
    return {"metafields": metafield_list(args)}


# ---------- Apify ----------

class ApifyError(ValueError):
    pass


def apify_request(method, path, body=None, query=None):
    url = APIFY_API + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    # In the cloud session the network proxy adds the saved Apify credential.
    # Elsewhere (the owner's computer) set APIFY_TOKEN.
    token = os.environ.get("APIFY_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=APIFY["poll_seconds"] + 30) as resp:
            return json.loads(resp.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        if e.code in (401, 403):
            raise ApifyError(f"Apify refused the request ({e.code}): no valid Apify token. Save it as the api.apify.com credential, or set APIFY_TOKEN. {detail}")
        raise ApifyError(f"Apify HTTP {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise ApifyError(f"Cannot reach api.apify.com: {e.reason}")


def fill_input(template, urls, max_results):
    out = {}
    for k, v in template.items():
        if v == "{url_objects}":
            out[k] = [{"url": u} for u in urls]
        elif v == "{urls}":
            out[k] = list(urls)
        elif v == "{max_results}":
            out[k] = int(max_results)
        else:
            out[k] = v
    return out


def market_of(url):
    m = re.search(r"(?:zara\.com|mango\.com|massimodutti\.com)/([a-z]{2})(?:/|$)", url or "")
    return m.group(1) if m else None


def parse_amount(value):
    """'9.99', '33 900,00', '33,900.00', 27900 -> float."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = re.sub(r"[^\d.,]", "", str(value))
    if not s:
        return None
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", "") if len(tail) == 3 else head.replace(",", "") + "." + tail
    elif s.count(".") > 1 or (s.count(".") == 1 and len(s.rpartition(".")[2]) == 3):
        s = s.replace(".", "")
    return float(s)


def normalise_item(brand, item):
    url = item.get("productPage") or item.get("url") or item.get("productUrl") or ""
    ref = str(item.get("reference") or item.get("productId") or item.get("id") or "")
    m = re.match(r"(\d{6,9})", ref)
    if m:
        ref = m.group(1)
    price = parse_amount(item.get("price"))
    original = parse_amount(item.get("originalPrice") or item.get("oldPrice") or item.get("compareAtPrice"))
    availability = item.get("availability")
    if isinstance(availability, str):
        available = availability.lower() not in ("out_of_stock", "unavailable", "sold_out", "no_stock")
    elif item.get("isSellable") is not None:
        available = bool(item.get("isSellable"))
    else:
        available = None
    return {
        "brand": brand,
        "ref": ref or None,
        "title_en": item.get("name") or item.get("nameEn") or item.get("title"),
        "market": market_of(url) or market_of(item.get("website") or ""),
        "price": price,
        "original_price": original if original and price and original > price else None,
        "on_sale": bool(original and price and original > price) or bool(item.get("isOnSpecial")),
        "currency": item.get("currency"),
        "raw_price": item.get("price"),
        "available": available,
        "url": url or None,
    }


def tool_apify_prices(args):
    brand = brand_key(args["brand"])
    if brand not in APIFY["actors"]:
        raise ValueError(f"No Apify actor configured for {brand}")
    urls = [u for u in (args.get("urls") or []) if u]
    if not urls:
        raise ValueError("Give at least one product or category URL")
    cfg = APIFY["actors"][brand]
    max_results = int(args.get("max_results") or APIFY["default_max_results"])
    max_charge = float(args.get("max_charge_usd") or APIFY["max_charge_usd_per_run"])
    actor_input = fill_input(cfg["input"], urls, max_results)
    run = apify_request(
        "POST", f"/acts/{cfg['actor']}/runs", actor_input,
        {"waitForFinish": APIFY["poll_seconds"], "maxItems": max_results, "maxTotalChargeUsd": max_charge},
    )["data"]
    waited = APIFY["poll_seconds"]
    while run["status"] in ("READY", "RUNNING") and waited < APIFY["max_wait_seconds"]:
        run = apify_request("GET", f"/actor-runs/{run['id']}", query={"waitForFinish": APIFY["poll_seconds"]})["data"]
        waited += APIFY["poll_seconds"]
    items = []
    if run.get("defaultDatasetId"):
        items = apify_request(
            "GET", f"/datasets/{run['defaultDatasetId']}/items", query={"clean": "true", "format": "json", "limit": max_results}
        ) or []
    products = [normalise_item(brand, it) for it in items if isinstance(it, dict)]
    by_market = {}
    for p in products:
        by_market[p["market"] or "?"] = by_market.get(p["market"] or "?", 0) + 1
    return {
        "actor": cfg["actor"],
        "run_id": run.get("id"),
        "status": run.get("status"),
        "status_message": run.get("statusMessage"),
        "cost_usd": (run.get("usageTotalUsd") if run.get("usageTotalUsd") is not None else None),
        "requested_urls": urls,
        "count": len(products),
        "count_by_market": by_market,
        "products": products,
        "note": "Prices are as the brand site showed them to Apify's browser at run time. Match markets by ref.",
    }


TOOLS = {
    "mek_price": (
        tool_mek_price,
        "Compute the mek price in AMD from the brand's Spain (EUR) price, and check it against the brand's Yerevan price.",
        {
            "type": "object",
            "properties": {
                "price_eur": {"type": "number", "description": "Price on the brand's Spain site, in EUR."},
                "price_local_amd": {"type": "integer", "description": "Price on the brand's Armenia site, in AMD, if it exists."},
            },
            "required": ["price_eur"],
        },
    ),
    "brand_info": (
        tool_brand_info,
        "Where to look for a brand's Armenia and Spain prices: site URLs, product-URL pattern, how to read the product ref, search hints, category pages.",
        {"type": "object", "properties": {"brand": {"type": "string", "description": "zara, mango or massimo-dutti. Omit for all."}}},
    ),
    "product_input": (
        tool_product_input,
        "Build the Shopify productSet input for a NEW product (Armenian title, description in the store's wording, size variants, prices, mek.* metafields). Status defaults to DRAFT. Returns ok=false when mek would not be cheaper enough than Yerevan.",
        {
            "type": "object",
            "properties": {
                "brand": {"type": "string"},
                "title_en": {"type": "string", "description": "Product name exactly as on the brand's site, in English."},
                "title_hy": {"type": "string", "description": "Product name in literary Armenian, short, like 'Բլեյզեր գոտիով'."},
                "price_eur": {"type": "number"},
                "price_local_amd": {"type": "integer"},
                "ref": {"type": "string"},
                "url_eu": {"type": "string"},
                "url_local": {"type": "string"},
                "gender": {"type": "string", "enum": ["women", "men"]},
                "sizes": {"type": "array", "items": {"type": "string"}},
                "product_type_hy": {"type": "string"},
                "type_tag": {"type": "string"},
                "handle": {"type": "string"},
                "collection_ids": {"type": "array", "items": {"type": "string"}},
                "status": {"type": "string", "enum": ["DRAFT", "ACTIVE"]},
            },
            "required": ["brand", "title_en", "title_hy", "price_eur"],
        },
    ),
    "price_update": (
        tool_price_update,
        "Decide whether an EXISTING product's prices should change after a fresh check: returns action update / no_change / review, the new numbers, the new description and tags to add or remove.",
        {
            "type": "object",
            "properties": {
                "brand": {"type": "string"},
                "title_en": {"type": "string"},
                "price_eur": {"type": "number"},
                "price_local_amd": {"type": "integer"},
                "current_price_amd": {"type": "number"},
                "current_compare_amd": {"type": "number"},
                "available": {"type": "boolean", "description": "false when the brand no longer sells the item."},
            },
            "required": ["brand", "current_price_amd"],
        },
    ),
    "metafields": (
        tool_metafields,
        "Build the mek.* metafields (brand, source_title_en, source_ref, price_eur, price_local_amd, url_eu, url_local, checked_at) for metafieldsSet. Add ownerId to each before sending.",
        {
            "type": "object",
            "properties": {
                "brand": {"type": "string"},
                "title_en": {"type": "string"},
                "ref": {"type": "string"},
                "price_eur": {"type": "number"},
                "price_local_amd": {"type": "integer"},
                "url_eu": {"type": "string"},
                "url_local": {"type": "string"},
                "checked_at": {"type": "string"},
            },
            "required": ["brand"],
        },
    ),
    "apify_prices": (
        tool_apify_prices,
        "Read live prices from the brand's own site through Apify (residential browsers, so the brand does not block it). Give product or category URLs from any market — e.g. the same item's zara.com/es and zara.com/am pages — and get back ref, English name, market, price, original price, currency, availability and URL for each product. Costs money per product (capped per run); takes 1–10 minutes.",
        {
            "type": "object",
            "properties": {
                "brand": {"type": "string", "description": "zara, mango or massimo-dutti"},
                "urls": {"type": "array", "items": {"type": "string"}, "description": "Product or category page URLs, any market (es, am...)."},
                "max_results": {"type": "integer", "description": "Cap on products returned and billed. Default 100."},
                "max_charge_usd": {"type": "number", "description": "Cap on the run's cost in USD. Default from mek/config/apify.json."},
            },
            "required": ["brand", "urls"],
        },
    ),
}


def call_tool(name, args):
    if name not in TOOLS:
        raise ValueError(f"Unknown tool '{name}'")
    if name == "price_update" and args.get("available") is not False and "price_eur" not in args:
        raise ValueError("price_eur is required unless available is false")
    return TOOLS[name][0](args or {})


# ---------- MCP stdio ----------

def tools_list():
    return [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in TOOLS.items()]


def handle(msg):
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:  # notification
        return None
    try:
        if method == "initialize":
            version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
            result = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": tools_list()}
        elif method == "tools/call":
            params = msg.get("params") or {}
            try:
                data = call_tool(params.get("name"), params.get("arguments") or {})
                text = json.dumps(data, ensure_ascii=False, indent=2)
                result = {"content": [{"type": "text", "text": text}], "isError": False}
            except (KeyError, ValueError, TypeError) as e:  # ApifyError is a ValueError
                result = {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:  # keep the server alive
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}


def serve():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def cli(argv):
    if argv[0] == "tools":
        print(json.dumps(tools_list(), ensure_ascii=False, indent=2))
    elif argv[0] == "call" and len(argv) >= 2:
        args = json.loads(argv[2]) if len(argv) > 2 else {}
        try:
            print(json.dumps(call_tool(argv[1], args), ensure_ascii=False, indent=2))
        except (KeyError, ValueError, TypeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    serve()
