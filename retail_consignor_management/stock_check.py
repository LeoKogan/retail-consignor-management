"""Compare a consignor's stock record with the stock of the Item.

The same pieces are kept twice: on the Consignor Product ("Stock We Are Holding") and on its Item, in
ERPNext's warehouses. Sales, drop-offs, returns, adjustments and counts change both. When they differ,
something changed only one of them, such as a Stock Reconciliation made in the Desk.

A daily job tells the Consignor Managers. It never corrects anything.
"""

import frappe
from frappe import _
from frappe.utils import cint, escape_html

from retail_consignor_management.consignment_dropoff import posting_enabled
from retail_consignor_management.outlets import get_holdings

REPORT = "Consignor Stock Differences"


def find_differences(products=None, consignor=None):
	"""Rows for products whose two records differ. An adjustment that waits for approval changes both later, so it isn't a difference."""
	if not posting_enabled():
		return []
	filters = {"has_variants": 0}
	if products is not None:
		filters["name"] = ["in", list(products)]
	if consignor:
		filters["email_id"] = consignor
	rows = frappe.get_all(
		"Consignor Product",
		filters=filters,
		fields=["name", "product_name", "email_id", "item", "qty_on_hand"],
		order_by="email_id asc, product_name asc",
		limit_page_length=0,
	)
	holdings = get_holdings([row.name for row in rows])
	used = {}
	if rows:
		for item in frappe.get_all(
			"Consignor Product", filters={"item": ["is", "set"], "has_variants": 0}, pluck="item", limit_page_length=0
		):
			used[item] = used.get(item, 0) + 1
	differences = []
	for row in rows:
		held, item_stock = cint(row.qty_on_hand), sum(holdings[row.name].values())
		if held == item_stock:
			continue
		if not row.item:
			reason = _("The product has no Item.")
		elif used.get(row.item, 0) > 1:
			reason = _("Two products use the same Item.")
		else:
			reason = ""
		differences.append(
			frappe._dict(
				product=row.name,
				product_name=row.product_name,
				consignor=row.email_id,
				item=row.item,
				consignor_stock=held,
				item_stock=item_stock,
				difference=held - item_stock,
				reason=reason,
			)
		)
	return differences


def check_daily():
	"""Scheduled every day: one notification for each Consignor Manager while there are differences."""
	differences = find_differences()
	if not differences:
		return 0
	if len(differences) == 1:
		subject = _("1 consigned product has a different stock on the consignor's record than on its Item")
	else:
		subject = _("{0} consigned products have a different stock on the consignor's record than on their Item").format(
			len(differences)
		)
	lines = [
		_("{0} ({1}): consignor's record {2}, Item stock {3}").format(
			row.product_name or row.product, row.product, row.consignor_stock, row.item_stock
		)
		for row in differences[:20]
	]
	if len(differences) > len(lines):
		lines.append(_("and {0} more in the report").format(len(differences) - len(lines)))
	for user in get_managers():
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"subject": subject,
				"email_content": "<br>".join(escape_html(line) for line in lines),
				"link": "/desk/query-report/" + REPORT.replace(" ", "%20"),
			}
		).insert(ignore_permissions=True)
	return len(differences)


def get_managers():
	users = frappe.get_all(
		"Has Role", filters={"role": "Consignor Manager", "parenttype": "User"}, pluck="parent", limit_page_length=0
	)
	if not users:
		return []
	return frappe.get_all(
		"User",
		filters={"name": ["in", sorted(set(users) - {"Administrator", "Guest"})], "enabled": 1},
		pluck="name",
		limit_page_length=0,
	)
