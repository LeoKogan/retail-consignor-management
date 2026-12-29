// Copyright (c) 2026, Nardo and contributors
frappe.query_reports["Consignor Inventory"] = {
	filters: [
		{ fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" },
		{ fieldname: "brand", label: __("Brand"), fieldtype: "Link", options: "Brand" },
		{ fieldname: "outlet", label: __("Store"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "include_empty", label: __("Include Products with No Stock"), fieldtype: "Check", default: 0 },
	],
};
