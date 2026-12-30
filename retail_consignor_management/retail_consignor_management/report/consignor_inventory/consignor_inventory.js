// Copyright (c) 2026, Nardo and contributors
frappe.query_reports["Consignor Inventory"] = {
	filters: [
		frappe.model.can_select("Store Consignor")
			? { fieldname: "consignor", label: __("Consignor"), fieldtype: "Link", options: "Store Consignor" }
			: { fieldname: "consignor", label: __("Consignor"), fieldtype: "Autocomplete" },
		// Floor staff can't look up brands.
		...(frappe.model.can_select("Brand")
			? [{ fieldname: "brand", label: __("Brand"), fieldtype: "Link", options: "Brand" }]
			: []),
		{ fieldname: "outlet", label: __("Store"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "include_empty", label: __("Include Products with No Stock"), fieldtype: "Check", default: 0 },
	],
	onload(report) {
		// Sales Associates pick a consignor by name, without access to the records.
		const filter = report.get_filter("consignor");
		if (filter.df.fieldtype !== "Autocomplete") return;
		frappe
			.call({
				method: "retail_consignor_management.retail_consignor_management.report.consignor_inventory.consignor_inventory.get_consignor_names",
				type: "GET",
			})
			.then((r) => filter.set_data(r.message || []));
	},
};
