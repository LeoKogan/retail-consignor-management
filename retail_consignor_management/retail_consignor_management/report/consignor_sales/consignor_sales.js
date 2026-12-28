// Copyright (c) 2026, Nardo and contributors
frappe.query_reports["Consignor Sales"] = {
	filters: [
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.month_start(), reqd: 1 },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" },
		{ fieldname: "outlet", label: __("Outlet / Warehouse"), fieldtype: "Data" },
		{ fieldname: "product", label: __("Product"), fieldtype: "Link", options: "Consignor Product" },
	],
};
