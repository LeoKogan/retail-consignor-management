# koganyyc01 portal-experience-v1
from urllib.parse import urlencode

import frappe
from frappe.utils import cint, flt
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.outlets import add_held_together, add_holdings, apply_warehouse_stock, describe
from retail_consignor_management.variants import get_option_list, get_options
from retail_consignor_management.permissions import is_staff
from retail_consignor_management import product_listing as listing
from retail_consignor_management import portal_lists as lists


PAGE_LENGTH = 100


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    name = frappe.form_dict.get("name")
    context.view = None
    context.photos = []
    if name:
        doc = frappe.get_doc("Consignor Product", name)
        if not is_staff() and doc.email_id != consignor:
            frappe.throw("Not permitted", frappe.PermissionError)
        context.view = doc
        context.rate = get_consignor_rate(doc)
        context.overall_rate = get_consignor_rate(frappe._dict(email_id=doc.email_id, variant_of=doc.variant_of))
        listed = {o["name"].lower(): o["values"] for o in get_option_list()}
        context.options = [{"name": name, "values": listed.get(name.lower(), [])} for name in get_options(doc)]
        context.variants = get_variant_rows(doc.name) if doc.has_variants else []
        parts = context.variants or apply_warehouse_stock(
            add_holdings([frappe._dict(name=doc.name, item=doc.item, qty_on_hand=doc.qty_on_hand)])
        )
        context.holding = sum(flt(p.qty_on_hand) for p in parts)
        context.outlet_lines = describe(hold_together(parts), context.holding)
        context.main_name = doc.variant_of and frappe.db.get_value("Consignor Product", doc.variant_of, "product_name")
        context.full_price = flt(doc.original_price) or flt(doc.product_sell_price) or flt(doc.sale_price)
        context.can_discount = context.is_manager or not context.is_staff
        photos = []
        seen = set()
        if doc.product_image:
            photos.append({"image": doc.product_image, "caption": "Main", "is_main": True})
            seen.add(doc.product_image)
        for row in doc.get("photos") or []:
            url = row.image
            if not url or url in seen:
                continue
            photos.append({"image": url, "caption": row.caption or "", "is_main": False})
            seen.add(url)
        if not photos and doc.variant_of:
            image = frappe.db.get_value("Consignor Product", doc.variant_of, "product_image")
            photos = [{"image": image, "caption": "Main", "is_main": True}] if image else []
        context.photos = photos
    else:
        build_list_context(context, consignor)


LIST_FIELDS = [
    "name",
    "email_id",
    "consignor_rate",
    "product_name",
    "product_sku",
    "sale_price",
    "product_sell_price",
    "original_price",
    "discount_percent",
    "discount_request",
    "has_variants",
    "item",
    "qty_on_hand",
    "quantity_in_stock",
    "approval_status",
    "can_be_sold_online",
    "online_url",
    "product_image",
    "modified",
]


def list_url(params, **changes):
    values = dict(params)
    values.update(changes)
    query = urlencode({key: value for key, value in values.items() if value not in (None, "")})
    return "/consignor-products" + ("?" + query if query else "")


def bulk_variant_rows(consignor, products):
    """Load variants once, without fetching the stock of each product separately."""
    parents = [p.name for p in products if p.has_variants]
    grouped = {name: [] for name in parents}
    if not parents or not consignor:
        return grouped
    rows = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor, "variant_of": ["in", parents]},
        fields=["name", "email_id", "variant_of", "item", "consignor_rate", "product_name", "product_sku",
                "product_sell_price", "qty_on_hand", "approval_status"],
        order_by="creation asc, name asc",
        limit_page_length=0,
    )
    for row in rows:
        if row.variant_of in grouped:
            grouped[row.variant_of].append(row)
    return grouped


def filtered_products(consignor, filters, selected, sort, direction):
    products = frappe.get_all(
        "Consignor Product",
        filters=filters,
        fields=LIST_FIELDS,
        order_by="modified desc, name asc",
        limit_page_length=0,
    )
    variants = bulk_variant_rows(consignor, products)
    need_stock = bool(selected["holding"]) or sort == "holding"
    holdings = {}
    if need_stock:
        rows = []
        for product in products:
            if product.has_variants:
                rows.extend(variants[product.name])
            else:
                rows.append(product)
        apply_warehouse_stock(rows)
        for product in products:
            if product.has_variants:
                quantity = sum(flt(v.qty_on_hand) for v in variants[product.name])
            else:
                quantity = product.qty_on_hand
            holdings[product.name] = int(flt(quantity))

    products = [
        product for product in products
        if listing.matches(product, variants.get(product.name, []), selected, holdings.get(product.name, 0))
    ]
    if not sort:
        return products

    rate_cache = {}

    def rate(row):
        key = (row.get("email_id"), row.get("consignor_rate"), row.get("variant_of"))
        if key not in rate_cache:
            rate_cache[key] = flt(get_consignor_rate(row))
        return rate_cache[key]

    def value(product):
        children = variants.get(product.name, [])
        if sort == "photo":
            return 0 if product.product_image else 1
        if sort == "sku":
            return (product.product_sku or product.name or "").casefold()
        if sort == "product_name":
            return (product.product_name or "").casefold()
        if sort == "price":
            amounts = listing.prices(product, children)
            return (min(amounts), max(amounts)) if amounts else None
        if sort == "rate":
            if children:
                amounts = [rate(v) for v in children]
                return (min(amounts), max(amounts))
            return (rate(product), rate(product))
        if sort == "holding":
            return holdings[product.name]
        if sort == "status":
            return str(listing.status_label(listing.status(product))).casefold()
        return None

    return listing.sort_products(products, sort, direction, value)


def build_list_context(context, consignor):
    context.option_list = get_option_list()
    status_field = frappe.get_meta("Consignor Product").get_field("approval_status")
    statuses = [s for s in ((status_field.options if status_field else "") or "").split("\n") if s]
    selected, sort, direction, errors = listing.parse_filters(frappe.form_dict, statuses)
    context.product_filters = frappe._dict(selected)
    context.filter_errors = errors
    context.status_options = [frappe._dict(value=s, label=listing.status_label(s)) for s in statuses]
    context.holding_options = [frappe._dict(value=v, label=label) for v, label in listing.HOLDING_OPTIONS]
    context.filters_active = any(selected.values()) or bool(errors)
    context.search_text = selected["search"]
    context.sorted_by = sort
    context.sort_direction = direction

    params = dict(selected)
    if context.is_staff and consignor:
        # Keep the staff member's viewed consignor when filters, sorting or paging change.
        params["consignor"] = context.link_code
    links = dict(params)
    if sort:
        links.update(sort=sort, direction=direction)
    context.previous_page_url = None
    context.next_page_url = None
    context.clear_filters_url = list_url({"consignor": params.get("consignor")})
    context.filter_preserved = [
        frappe._dict(key=k, value=v)
        for k, v in (
            ("search", selected["search"]),
            ("sort", sort),
            ("direction", direction),
            ("consignor", params.get("consignor")),
        )
        if v
    ]
    context.sort_links = {}
    for column in listing.SORT_FIELDS:
        next_direction = "desc" if sort == column and direction == "asc" else "asc"
        context.sort_links[column] = list_url(params, sort=column, direction=next_direction)

    # Variants are listed on the page of their main product.
    filters = {"email_id": consignor, "variant_of": ["is", "not set"]}
    matching = find_products(consignor, context.search_text) if consignor and context.search_text else None
    if matching is not None:
        filters["name"] = ["in", matching or [""]]

    context.product_export_url = lists.export_url("products", links)
    if lists.is_export(context):
        if consignor and not errors:
            products = filtered_products(consignor, filters, selected, sort, direction)
            export_enrich_products(consignor, products)
        else:
            products = []
        context._portal_csv = [
            ["Photo", "SKU", "Name", "Retail price", "Rate", "Holding", "Status"]
        ] + [product_csv_row(product, context.is_staff) for product in products]
        context._portal_errors = errors
        return

    requested_page = cint(frappe.form_dict.get("page")) if isinstance(frappe.form_dict.get("page"), (str, int, type(None))) else 1
    use_filters = any(selected[key] for key in listing.FILTER_FIELDS if key != "search")
    if not consignor or errors:
        context.total = 0
        context.page_count = 1
        context.page_no = 1
        context.products = []
    elif use_filters or sort:
        products = filtered_products(consignor, filters, selected, sort, direction)
        context.total = len(products)
        context.page_count = max(1, -(-context.total // PAGE_LENGTH))
        context.page_no = min(max(1, requested_page), context.page_count)
        begin = (context.page_no - 1) * PAGE_LENGTH
        # Reload this page's rows so displayed details use the same enrichment as before.
        page = products[begin:begin + PAGE_LENGTH]
        if page:
            fresh = {
                row.name: row
                for row in frappe.get_all(
                    "Consignor Product",
                    filters={"email_id": consignor, "variant_of": ["is", "not set"],
                             "name": ["in", [row.name for row in page]]},
                    fields=LIST_FIELDS,
                    limit_page_length=0,
                )
            }
            context.products = [fresh[row.name] for row in page if row.name in fresh]
        else:
            context.products = []
    else:
        context.total = frappe.db.count("Consignor Product", filters)
        context.page_count = max(1, -(-context.total // PAGE_LENGTH))
        context.page_no = min(max(1, requested_page), context.page_count)
        context.products = frappe.get_all(
            "Consignor Product",
            filters=filters,
            fields=LIST_FIELDS,
            order_by="modified desc, name asc",
            limit_start=(context.page_no - 1) * PAGE_LENGTH,
            limit_page_length=PAGE_LENGTH,
        )

    if context.page_no > 1:
        context.previous_page_url = list_url(links, page=context.page_no - 1)
    if context.page_no < context.page_count:
        context.next_page_url = list_url(links, page=context.page_no + 1)

    for product in context.products:
        product.rate = get_consignor_rate(product)
        if product.has_variants:
            product.update(summarise_variants(get_variant_rows(product.name)))
    plain = apply_warehouse_stock(add_holdings([p for p in context.products if not p.has_variants]))
    for product in plain:
        product.outlet_lines = describe(product.held, product.qty_on_hand)


def export_enrich_products(consignor, products):
    """Batch-load the displayed values for every exported product."""
    parents = [product.name for product in products if product.has_variants] if consignor else []
    variants = {name: [] for name in parents}
    if parents:
        rows = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor, "variant_of": ["in", parents]},
            fields=["name", "email_id", "variant_of", "item", "consignor_rate", "product_sku",
                    "product_sell_price", "qty_on_hand", "approval_status", "discount_request"],
            order_by="creation asc, name asc",
            limit_page_length=0,
        )
        for row in rows:
            if row.variant_of in variants:
                variants[row.variant_of].append(row)
    rate_cache = {}

    def rate(row):
        key = (row.get("email_id"), row.get("consignor_rate"), row.get("variant_of"))
        if key not in rate_cache:
            rate_cache[key] = get_consignor_rate(row)
        return rate_cache[key]

    children = [v for group in variants.values() for v in group]
    apply_warehouse_stock(add_holdings(children))
    for child in children:
        child.rate = rate(child)
    for product in products:
        product.rate = rate(product)
        if product.has_variants:
            product.update(summarise_variants(variants.get(product.name, [])))
    plain = apply_warehouse_stock(add_holdings([p for p in products if not p.has_variants]))
    for product in plain:
        product.outlet_lines = describe(product.held, product.qty_on_hand)


def money(value):
    return "${:.2f}".format(flt(value))


def product_csv_row(p, staff=False):
    st = p.approval_status or "Pending Manager Approval"
    name = p.product_name or ""
    if p.has_variants:
        name += f" ({p.variant_count} variant{'s' if p.variant_count != 1 else ''})"
        if p.variant_count:
            price = money(p.lowest)
            if p.highest != p.lowest:
                price += " – " + money(p.highest)
        else:
            price = ""
    else:
        retail = p.product_sell_price if p.product_sell_price is not None else p.sale_price
        price = flt(flt(retail), 2)
        if p.discount_percent and p.original_price:
            price = f"{money(retail)} (was {money(p.original_price)}; {flt(p.discount_percent):g}% off)"

    if p.get("variant_count"):
        rate = f"{flt(p.lowest_rate):g}"
        if p.lowest_rate != p.highest_rate:
            rate += f"–{flt(p.highest_rate):g}"
    else:
        rate = f"{flt(p.rate):g}"
    rate = rate + "%"

    holding = str(int(flt(p.qty_on_hand)))
    holding_value = int(flt(p.qty_on_hand))
    if p.get("outlet_lines"):
        holding_value = holding + "; " + "; ".join(f"{line['label']}: {line['qty']}" for line in p.outlet_lines)

    statuses = [listing.status_label(st)]
    if staff and (p.get("needs_count") or flt(p.qty_on_hand) < 0):
        statuses.append("Needs a count")
    if p.online_url and p.can_be_sold_online:
        statuses.append("Online")
    elif p.online_url:
        statuses.append("To take offline")
    elif p.can_be_sold_online and st == "Approved":
        statuses.append("To put online")
    if p.discount_request:
        statuses.append(f"{flt(p.discount_request):g}% discount requested")
    if p.get("variants_waiting") and st == "Approved":
        count = p.variants_waiting
        statuses.append(f"{count} variant{'s' if count != 1 else ''} in review")
    return [p.product_image or "", p.product_sku or p.name, name, price, rate, holding_value, "; ".join(statuses)]


def find_products(consignor, search):
    """Products, or main products of variants, with the text in their name or SKU."""
    text = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor},
        or_filters={"product_name": ["like", text], "product_sku": ["like", text]},
        fields=["name", "variant_of"],
        limit_page_length=0,
    )
    return list({row.variant_of or row.name for row in rows})


def get_variant_rows(product):
    rows = frappe.get_all(
        "Consignor Product",
        filters={"variant_of": product},
        fields=["name", "email_id", "variant_of", "item", "consignor_rate", "product_sku", "product_sell_price", "original_price",
                "discount_percent", "discount_request", "qty_on_hand", "approval_status"],
        order_by="creation asc, name asc",
        limit_page_length=0,
    )
    for row in apply_warehouse_stock(add_holdings(rows)):
        row.outlet_lines = describe(row.held, row.qty_on_hand)
        row.rate = get_consignor_rate(row)
        row.options = " / ".join(
            frappe.get_all(
                "Consignor Product Option",
                filters={"parent": row.name, "parenttype": "Consignor Product"},
                order_by="idx asc",
                pluck="option_value",
            )
        )
    return rows


def hold_together(rows):
    held = {}
    for row in rows:
        add_held_together(held, row.held)
    return held


def summarise_variants(rows):
    """What the product list shows for a product with variants."""
    prices, rates = [flt(r.product_sell_price) for r in rows], [flt(r.rate) for r in rows]
    summary = {
        "variant_count": len(rows),
        "variants_waiting": len([r for r in rows if r.approval_status == "Pending Manager Approval"]),
        "qty_on_hand": sum(flt(r.qty_on_hand) for r in rows),
        "needs_count": any(flt(r.qty_on_hand) < 0 for r in rows),
        "discount_request": max([flt(r.discount_request) for r in rows], default=0),
    }
    summary["outlet_lines"] = describe(hold_together(rows), summary["qty_on_hand"])
    if rows:
        summary.update(lowest=min(prices), highest=max(prices), lowest_rate=min(rates), highest_rate=max(rates))
    return summary
