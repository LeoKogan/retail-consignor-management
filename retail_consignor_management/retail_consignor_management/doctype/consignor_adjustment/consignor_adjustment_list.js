frappe.listview_settings["Consignor Adjustment"] = {
	add_fields: ["responsibility", "consignor_amount"],
	formatters: {
		consignor_amount(value, df, doc) {
			return format_currency(value || 0);
		},
	},
};
