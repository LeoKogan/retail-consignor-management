// Copyright (c) 2026, Nardo and contributors
frappe.listview_settings["Store Consignor"] = {
	add_fields: ["contract_status"],
	get_indicator(doc) {
		const colors = {
			New: "blue",
			"Doing Business": "green",
			"On Hold": "orange",
			"Leaving Selling Stock": "yellow",
			"Leaving Return Stock": "yellow",
			Terminated: "red",
		};
		const status = doc.contract_status;
		return status && [__(status), colors[status] || "gray", `contract_status,=,${status}`];
	},
};
