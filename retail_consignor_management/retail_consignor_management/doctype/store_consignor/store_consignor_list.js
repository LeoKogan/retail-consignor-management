// Copyright (c) 2026, Nardo and contributors
frappe.listview_settings["Store Consignor"] = {
	add_fields: ["consignor_status", "contract_status"],
	get_indicator(doc) {
		const colors = {
			New: "blue",
			"Doing Business": "green",
			"On Hold": "cyan",
			"Leaving Selling Stock": "orange",
			"Leaving Return Stock": "purple",
			Terminated: "red",
		};
		const status = doc.consignor_status || doc.contract_status;
		const field = doc.consignor_status ? "consignor_status" : "contract_status";
		return status && [__(status), colors[status] || "gray", field + ",=," + status];
	},
};
