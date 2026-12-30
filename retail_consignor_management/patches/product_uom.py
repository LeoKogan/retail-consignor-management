import frappe


def execute():
	"""New products default to Unit. Existing ones show the unit that their Item already has."""
	if not frappe.db.has_column("Consignor Product", "item"):
		return
	frappe.db.sql(
		"""
		update `tabConsignor Product` product
		join `tabItem` item on item.name = product.item
		set product.uom = item.stock_uom
		where ifnull(product.uom, '') != item.stock_uom
		"""
	)
