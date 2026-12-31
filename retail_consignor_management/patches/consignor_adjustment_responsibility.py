import frappe


def execute():
	"""Mark adjustments created before damage responsibility was introduced.

	Their stock and ledger entries stay as they are. Drafts that already exist are still
	posted as consignor stock returns when they are submitted.
	"""
	if not frappe.db.exists("DocType", "Consignor Adjustment"):
		return
	frappe.db.sql(
		"""update `tabConsignor Adjustment`
		set responsibility = 'Consignor', legacy_stock_return = 1, consignor_amount = 0
		where ifnull(responsibility, '') = ''"""
	)
