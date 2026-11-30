# Copyright (c) 2026, itsdave GmbH and contributors
# For license information, please see license.txt

import frappe

DISCOUNT_REASONS = (
	("Im Hosting enthalten", 100),
	("Kulanz", 100),
	("Vertrieb / Demo", 100),
	("Pauschale", 100),
	("Teilkulanz", 50),
)


def execute():
	frappe.reload_doc("fieldservice", "doctype", "service_report_discount_reason")
	if frappe.db.count("Service Report Discount Reason"):
		return
	for sort_order, (title, percentage) in enumerate(DISCOUNT_REASONS, start=1):
		frappe.get_doc(
			{
				"doctype": "Service Report Discount Reason",
				"title": title,
				"enabled": 1,
				"default_percentage": percentage,
				"sort_order": sort_order * 10,
			}
		).insert(ignore_permissions=True)
