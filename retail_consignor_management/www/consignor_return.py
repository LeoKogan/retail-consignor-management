# koganyyc01 portal-experience-v1 — multi-product return orders
import frappe
from frappe import _
from frappe.utils import strip_html
from retail_consignor_management import portal_lists as lists
from retail_consignor_management import portal_stock_lists as stock_lists
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.outlets import add_holdings, add_outlets


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.title = "Consignor Stock Returns"
    context.returns = []
    context.products = []
    context.products_json = "[]"
    context.detail_mode = False
    exporting = lists.is_export(context)
    context.focus_name = "" if exporting else (frappe.form_dict.get("name") or "").strip()

    if not consignor:
        return
    if not exporting:
        add_outlets(context)

    context.detail_mode = bool(context.focus_name)
    if context.detail_mode:
        context.returns = get_returns(consignor, context.focus_name)
        return

    rows = get_returns(consignor, all_rows=True)
    context.returns = stock_lists.apply(
        context, rows, path="/consignor-return", kind="returns", consignor=consignor,
        date=lambda r: r.return_date,
        outlet=lambda r: r.get("list_outlet"),
        lines=lambda r: r.line_items,
        extra_label="Reason",
        extra=lambda r, line: line.get("reason") or r.get("remarks") or "",
        status_labels=stock_lists.RETURN_STATUS_LABELS,
        date_sort=lambda r: (str(r.return_date or ""), str(r.modified)),
    )
    if exporting:
        return

    context.products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor, "has_variants": 0},
        fields=["name", "product_name", "product_sku", "qty_on_hand"],
        order_by="product_name asc",
        limit_page_length=0,
    )
    context.products_json = frappe.as_json(add_holdings(context.products)).replace("<", "\\u003c")


def get_returns(consignor, name=None, all_rows=False):
    """Returns made here (Consignor Return) and those made directly in Desk (Consignor Adjustment)."""
    if name:
        # Approving a return creates an adjustment. Show the return it came from.
        name = (
            frappe.db.get_value("Consignor Adjustment", {"name": name, "consignor": consignor}, "consignor_return")
            or name
        )
    filters = {"consignor": consignor, **({"name": name} if name else {})}
    # The portal list filters and paginates across every document; details keep their own lookup.
    limit = 0 if all_rows else 100
    returns = frappe.get_all(
        "Consignor Return",
        filters=filters,
        fields=["name", "return_date", "status", "remarks", "modified", "return_warehouse"],
        order_by="return_date desc, modified desc",
        limit_page_length=limit,
    )
    adjustments = frappe.get_all(
        "Consignor Adjustment",
        filters={**filters, "consignor_return": ["is", "not set"]},
        fields=["name", "date", "status", "comments", "modified", "custom_source_warehouse",
                    "responsibility", "consignor_amount", "legacy_stock_return", "inventory_count", "stock_change"],
        order_by="date desc, modified desc",
        limit_page_length=limit,
    )
    return_lines = stock_lists.child_lines(
        "Consignor Return Item", returns, "Consignor Return",
        ["product", "product_name", "qty", "reason"],
    )
    adjustment_lines = stock_lists.child_lines(
        "Consignor Dropoff Products", adjustments, "Consignor Adjustment",
        ["product_name", "quantity", "notes"],
    )
    names = [line.get("product") for rows in return_lines.values() for line in rows]
    names += [line.get("product_name") for rows in adjustment_lines.values() for line in rows]
    products = stock_lists.products(consignor, names)
    label = stock_lists.outlet_labels()

    for r in returns:
        r["list_outlet"] = r.return_warehouse
        r["outlet"] = label(r.return_warehouse)
        r["line_items"] = return_lines[r.name]
        for line in r["line_items"]:
            product = products.get(line.get("product"))
            if product:
                line["product_sku"] = product.product_sku
                if not line.get("product_name"):
                    line["product_name"] = product.product_name

    for r in adjustments:
        r["return_date"] = r.date
        r["list_outlet"] = r.custom_source_warehouse
        r["outlet"] = label(r.custom_source_warehouse)
        r["remarks"] = strip_html(r.comments or "").strip()
        if r.get("responsibility") and not r.get("legacy_stock_return"):
            r["damage_summary"] = (
                _("Damaged in store (paid)") if r.responsibility == "Store" else _("Damaged/defective (not paid)")
            )
            if r.get("inventory_count"):
                r["damage_summary"] = _("Inventory count") + ": " + (
                    (_("extra pieces found (deducted)") if r.responsibility == "Store" else _("extra pieces found (not deducted)")) if r.stock_change == "Add"
                    else _("missing (paid)") if r.responsibility == "Store" else _("missing (not paid)")
                )
                if r.status in ("Prepared", "Cancelled"):
                    r["damage_summary"] += " · " + (_("Awaiting approval") if r.status == "Prepared" else _("Cancelled"))
            elif r.status == "Prepared":
                r["damage_summary"] = _("Awaiting approval") + ": " + r.responsibility
            elif r.status == "Cancelled":
                r["damage_summary"] = _("Cancelled") + ": " + r.responsibility
        r["line_items"] = adjustment_lines[r.name]
        for line in r["line_items"]:
            line["product"], line["qty"] = line["product_name"], line["quantity"]  # links to the product
            product = products.get(line["product"]) or {}
            line["product_name"] = product.get("product_name")
            line["product_sku"] = product.get("product_sku")
            line["reason"] = line.pop("notes", None) or ""
    # Most recent consignor stock return date first; last change breaks ties.
    merged = sorted(returns + adjustments, key=lambda r: (str(r.return_date or ""), str(r.modified)), reverse=True)
    return merged if all_rows else merged[:100]
