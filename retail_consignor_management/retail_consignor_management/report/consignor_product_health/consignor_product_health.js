frappe.query_reports["Consignor Product Health"] = {
	filters: [
		{
			fieldname: "check",
			label: __("Check"),
			fieldtype: "Select",
			options: [
				{ value: "", label: "" },
				{ value: "rate", label: __("Consignor Rate Checks") },
				{ value: "brand", label: __("Brand Differs from Consignor Brand") },
				{ value: "disabled", label: __("Products of Consignors Not Enabled for Reports") },
				{ value: "sku", label: __("SKU Format and Prefix Warning") },
			],
		},
		{ fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" },
	],
	get_datatable_options(options) {
		options.inlineFilters = false;
		return options;
	},
};
