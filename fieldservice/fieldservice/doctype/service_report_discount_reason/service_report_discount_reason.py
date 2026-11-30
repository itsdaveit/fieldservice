# Copyright (c) 2026, itsdave GmbH and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class ServiceReportDiscountReason(Document):
	def validate(self):
		if not 0 < flt(self.default_percentage) <= 100:
			frappe.throw(_("Default Discount must be greater than 0 and at most 100 %."))
