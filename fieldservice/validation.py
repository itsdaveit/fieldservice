# -*- coding: utf-8 -*-
# Copyright (c) 2023, itsdve GmbH and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from fieldservice.api import get_amount_of_hours
from fieldservice.discounts import check_work_discount

def check_work_duration(report_doc):
    """Check work duration and return error messages instead of throwing errors"""
    errors = []
    settings = frappe.get_single("Fieldservice Settings")
    for work_position in report_doc.work:
        if not work_position.begin or not work_position.end:
            errors.append(_("One Datetime is missing. Work Item No.: {}").format(str(work_position.idx)))
        else:
            qty = get_amount_of_hours(work_position.begin, work_position.end)
            if qty > settings.max_work_duration:
                errors.append(_("Work duration longer then expected. Work Item No.: {}").format(str(work_position.idx)))
    return errors

def check_empty_work_description(report_doc):
    """Check work description and return error messages instead of throwing errors"""
    errors = []
    for work_position in report_doc.work:
        if not work_position.description:
            errors.append(_("Work description empty. Work Item No.: {}").format(str(work_position.idx)))
        elif len(work_position.description) < 4:
            errors.append(_("Work description too short. Work Item No.: {}").format(str(work_position.idx)))
    return errors

def check_start_before_end(report_doc):
    """Check start before end and return error messages instead of throwing errors"""
    errors = []
    for work_position in report_doc.work:
        if work_position.begin and work_position.end:
            if work_position.begin == work_position.end:
                errors.append(_("Work times are equal. Check begin and end. Work Item No.: {}").format(str(work_position.idx)))
            if work_position.begin > work_position.end:
                errors.append(_("Work begin is after end. Check begin and end. Work Item No.: {}").format(str(work_position.idx)))
    return errors

def check_work_items(report_doc):
    """Check if work items exist and return error messages instead of throwing errors"""
    errors = []
    if not report_doc.work:
        errors.append(_("No work items found."))
    return errors

def check_empty_work_item_address(report_doc):
    """Check work item address and return error messages instead of throwing errors"""
    errors = []
    for work_position in report_doc.work:
        if work_position.service_type == "On-Site Service" and work_position.travel_charges == 1 and not work_position.address:
            errors.append(_("Work position {} is charged with travel costs but has no address.").format(str(work_position.idx)))
    return errors

def check_empty_service_type(report_doc):
    """Check that each work position has a service_type set"""
    errors = []
    for work_position in report_doc.work:
        if not work_position.service_type:
            errors.append(_("Service type missing. Work Item No.: {}").format(str(work_position.idx)))
    return errors


# Registered checks, run in order. Add new validators here.
_CHECKS = (
    check_work_items,
    check_work_duration,
    check_start_before_end,
    check_empty_work_description,
    check_empty_service_type,
    check_empty_work_item_address,
    check_work_discount,
)


def validate_service_report(report_doc, throw_errors=False):
    """
    Validate service report and either return error messages or raise.

    Args:
        report_doc: Service Report document
        throw_errors: If True, raise a single ValidationError listing all
            issues found. If False, return them as a list.

    Returns:
        List of error messages (always — also when throw_errors=True and no
        issues were found).
    """
    all_errors = []
    for check in _CHECKS:
        all_errors.extend(check(report_doc))

    if all_errors and throw_errors:
        msg = (
            _("Service Report kann nicht gebucht werden — bitte folgende Punkte beheben:")
            + "<br><br>"
            + "<br>".join("• " + e for e in all_errors)
        )
        frappe.throw(msg)

    return all_errors
