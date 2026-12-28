// Pre-fill Receiving / Return Warehouse with the staff member's store
// and restrict the dropdown to the configured company's warehouses.
// Staff can still override the default before approving.

function setup_consignment_warehouse(frm, fieldname) {
	if (!frm.fields_dict[fieldname]) return;

	if (
		frm.doc.docstatus === 0 &&
		!frm.is_new() &&
		(frappe.user.has_role("Consignor Manager") || frappe.user.has_role("System Manager"))
	) {
		// Workflow states name a single editing role; managers may edit drafts too.
		setTimeout(() => {
			if (frm.doc.docstatus === 0 && frm.perm && frm.perm[0] && frm.perm[0].write) {
				frm.enable_form();
			}
		}, 0);
	}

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

	if (frm.doc.docstatus === 0 && !frm.doc[fieldname] && !frm._consignment_wh_checked) {
		frm._consignment_wh_checked = true;
		frappe.call({
			method: "retail_consignor_management.consignment_dropoff.get_default_store_warehouse",
			callback(r) {
				if (r && r.message && frm.doc.docstatus === 0 && !frm.doc[fieldname]) {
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

frappe.ui.form.on("Consignor Adjustment", {
	onload(frm) {
		setup_consignment_warehouse(frm, "custom_source_warehouse");
	},
	refresh(frm) {
		setup_consignment_warehouse(frm, "custom_source_warehouse");
	},
});
