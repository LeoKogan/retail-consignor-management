frappe.query_reports["Consignor Product Health"] = {
	filters: [
		{
			fieldname: "check",
			label: __("Check"),
			fieldtype: "Select",
			options: ["", "rate", "brand", "disabled", "sku"],
		},
		{ fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" },
	],
};
