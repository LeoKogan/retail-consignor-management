"""Create Consignor Status records and link every existing consignor to its previous status."""

from retail_consignor_management.statuses import migrate_statuses


def execute():
	migrate_statuses(initial=True)
