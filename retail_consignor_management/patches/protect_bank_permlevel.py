import frappe
from frappe.permissions import add_permission, update_permission_property

from retail_consignor_management.permissions import BANK_FIELDS, BANK_PERMLEVEL

# permlevel 1: staff who already manage these records, plus the owning consignor roles.
PERMLEVEL_RIGHTS = {
	"Store Consignor": {
		"System Manager": {"read": 1, "write": 1},
		"Consignor Manager": {"read": 1, "write": 1},
		"Consignor": {"read": 1, "write": 1},
		"Consignor User": {"read": 1, "write": 1},
	},
	"Consignor Applicant": {
		"System Manager": {"read": 1, "write": 1},
		"Consignor Manager": {"read": 1, "write": 1},
	},
	"Consignor Payout": {
		"System Manager": {"read": 1, "write": 1},
		"Consignor Manager": {"read": 1, "write": 1},
		"Consignor": {"read": 1},
		"Consignor User": {"read": 1},
	},
}


def execute():
	"""Keep bank numbers on permlevel 1 even when a site has Custom DocPerm rows."""
	for doctype, fields in BANK_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		for fieldname in fields:
			name = frappe.db.exists("DocField", {"parent": doctype, "fieldname": fieldname})
			if name:
				frappe.db.set_value("DocField", name, "permlevel", BANK_PERMLEVEL)
		for role, rights in PERMLEVEL_RIGHTS[doctype].items():
			if not frappe.db.exists("Role", role):
				continue
			if not (
				frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": BANK_PERMLEVEL})
				or frappe.db.exists("DocPerm", {"parent": doctype, "role": role, "permlevel": BANK_PERMLEVEL})
			):
				add_permission(doctype, role, BANK_PERMLEVEL)
			for ptype, value in rights.items():
				update_permission_property(doctype, role, BANK_PERMLEVEL, ptype, value)
	if hasattr(frappe, "clear_cache"):
		frappe.clear_cache()
