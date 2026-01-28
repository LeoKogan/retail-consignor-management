// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on('Consignor Dropoff', {
    setup: function(frm) {
        // Filter product_name to only show products belonging to the logged-in consignor
        frm.fields_dict["dropoff_items"].grid.get_field("product_name").get_query = function(doc) {
            return {
                filters: {
                    "consignor": frappe.session.user
                }
            };
        };
    }
});
