// Pre-fill Receiving / Return Warehouse with the staff member's store
// and restrict the dropdown to the stores (the warehouses under the Retail group).
// Staff can still override the default before approving.

function setup_consignment_warehouse(frm, fieldname) {
	if (!frm.fields_dict[fieldname]) return;

	frappe.call({
		method: "retail_consignor_management.consignment_dropoff.get_warehouse_options",
		callback(r) {
			const options = (r && r.message) || {};
			frm.set_query(fieldname, () => ({
				filters: options.company
					? { name: ["in", options.warehouses && options.warehouses.length ? options.warehouses : [""]] }
					: { company: "" },
			}));
		},
	});

	// Saved drafts are left alone: changing them here would hide the Approve button.
	// The server fills in a missing warehouse on approval.
	if (frm.is_new() && !frm.doc[fieldname] && !frm._consignment_wh_checked) {
		frm._consignment_wh_checked = true;
		frappe.call({
			method: "retail_consignor_management.consignment_dropoff.get_default_store_warehouse",
			callback(r) {
				if (r && r.message && frm.is_new() && !frm.doc[fieldname]) {
					frm.set_value(fieldname, r.message);
				}
			},
		});
	}
}

frappe.ui.form.on("Consignor Dropoff", {
	onload(frm) {
		setup_consignment_warehouse(frm, "custom_target_warehouse");
	},
	refresh(frm) {
		setup_consignment_warehouse(frm, "custom_target_warehouse");
	},
});

frappe.ui.form.on("Consignor Return", {
	onload(frm) {
		setup_consignment_warehouse(frm, "return_warehouse");
	},
	refresh(frm) {
		setup_consignment_warehouse(frm, "return_warehouse");
	},
});

frappe.ui.form.on("Consignor Adjustment", {
	onload(frm) {
		setup_consignment_warehouse(frm, "custom_source_warehouse");
	},
	refresh(frm) {
		setup_consignment_warehouse(frm, "custom_source_warehouse");
	},
});
