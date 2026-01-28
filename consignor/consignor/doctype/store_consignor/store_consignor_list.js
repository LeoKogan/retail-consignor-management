// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.listview_settings['Store Consignor'] = {
    add_fields: ["contract_status", "enabled"],

    get_indicator: function(doc) {
        // Return indicator based on contract_status
        const status = doc.contract_status;

        if (!status) {
            return [__("Unknown"), "gray", "contract_status,=,"];
        }

        if (["Doing Business", "On Hold"].includes(status)) {
            return [__(status), "orange", "contract_status,=," + status];
        }

        if (["Leaving Selling Stock", "Left CRAFTED"].includes(status)) {
            return [__(status), "green", "contract_status,=," + status];
        }

        if (status === "Leaving Return Stock") {
            return [__(status), "blue", "contract_status,=," + status];
        }

        return [__(status), "gray", "contract_status,=," + status];
    }
};
