from __future__ import unicode_literals

import json
from time import strftime, strptime
import frappe
import frappe.handler
import frappe.client
from datetime import datetime, date, timedelta
from frappe import _
from frappe.utils import escape_html
from fieldservice.discounts import apply_work_discount, get_work_discount, restore_delivery_note_discounts

def get_work_units_for_position(work_position, report_type):
    #Logic for rounding and minimum Quantity: (TBD)
    if report_type == "Remote Service":
        return 1
    
    if report_type == "On-Site Service":
        return 1

    return False

def get_amount_of_hours(begin, end):
    if type(begin) == str:
        begin = datetime.fromisoformat(str(begin)) 
    if type(end) == str:
        end = datetime.fromisoformat(str(end))   
    timediff = end - begin
    #print("beginn: " + str(begin) + " end: " + str(end))
    modulus = (timediff.seconds / 3600) % 1
    #print("mod: " + str(modulus))
    #print("timediff: " + str(timediff.seconds))
    full_hours = (timediff.seconds / 3600) - modulus
    #print("full: " + str(full_hours))
    broken_hour = 0.0
    if modulus == 0.0:
        broken_hour = 0.0
    if modulus > 0.0 and modulus <= 0.25:
        broken_hour = 0.25
    if modulus > 0.25 and modulus <= 0.5:
        broken_hour = 0.5
    if modulus > 0.5 and modulus <= 0.75:
        broken_hour = 0.75
    if modulus > 0.75 and modulus <= 1:
        broken_hour = 1
    hours_rounded = 0
    hours_rounded = hours_rounded + (timediff.days * 24) 
    hours_rounded = hours_rounded + full_hours
    hours_rounded = hours_rounded + broken_hour
    return hours_rounded

def get_work_item_description(item_code, description, begin, end):
    work_item_doc = frappe.get_doc("Item", item_code)
    item_description = work_item_doc.description + "<br>" + begin.strftime("%d.%m.%Y %H:%M") + " - " + end.strftime("%d.%m.%Y %H:%M") + " Uhr"
    #print("######", description)
    item_description = item_description + "<br>" + description
    
    return item_description

def get_surcharge_item_description(item_code,description, begin, end):

    surcharge_item_doc = frappe.get_doc("Item", item_code)
    item_description = surcharge_item_doc.item_name + "<br>" + begin.strftime("%d.%m.%Y %H:%M") + " - " + end.strftime("%d.%m.%Y %H:%M") + " Uhr"
    item_description = item_description + "<br>" + description
    
    return item_description



def get_items_from_sr_work(work_positions, report_doc):
    delivery_note_items = []

    for work_position in work_positions:
        eff_employee = work_position.employee or report_doc.employee
        eff_service_type = work_position.service_type or report_doc.report_type

        employee_item = frappe.get_all('Employee Item Assignment',
                                        filters={'employee': eff_employee,
                                                 'service_type': eff_service_type},
                                        fields=['name', 'item'])
        if len(employee_item) != 1:
            frappe.throw(_('Employee Item Assignment ambiguous or not found for work position {0} (employee {1}, service type {2}).').format(work_position.idx, eff_employee, eff_service_type))
        item_code = employee_item[0].item

        if eff_service_type != "Remote Service" and work_position.travel_charges == 1:
            travel_address = work_position.address or report_doc.customer_address
            if not travel_address:
                frappe.throw(_("Work position {0} is charged with travel costs, but neither the position nor the report has an address.").format(work_position.idx))
            travel_costs_item = create_travel_item(travel_address, report_doc, work_position)
            if travel_costs_item:
                apply_work_discount(travel_costs_item, work_position)
                delivery_note_items.append(travel_costs_item)
            else:
                frappe.throw(_("No route item has been added for the selected address <a href=\"/app/address/{0}\">{1}</a>").format(travel_address, travel_address))

                #frappe.throw("Zu der ausgewählten Adresse <a href=\"/app/address/" + work_position.address + "\">" + work_position.address +"</a> wurde noch kein Anfahrt-Item hinzugefügt")
              
        #print(travel_costs_item)
        qty = get_amount_of_hours(work_position.begin, work_position.end)
        delivery_note_item = frappe.get_doc({"doctype": "Delivery Note Item",
                                                "item_code": item_code,
                                                "description": work_position.description,
                                                "qty": qty,
                                                "agains_service_report": report_doc.name,
                                                "ignore_surcharges":work_position.ignore_surcharges,
                                                "against_service_report_item":work_position.name,
                                                "service_report_item_begin": work_position.begin,
                                                "service_report_item_end": work_position.end,
                                                "service_report_item_hours":qty
                                                })
       
        description = "Titel: "+report_doc.titel+"<br>"+ work_position.description
        delivery_note_item.description = get_work_item_description(item_code, description, work_position.begin, work_position.end)
        apply_work_discount(delivery_note_item, work_position)
        # if work_position.ignore_surcharges == 1:
        #     delivery_note_item.description = delivery_note_item.description + "<br>"+settings.ignore_surcharges_text
        # #print("###delivery_note_item####")
        #print(delivery_note_item.name)
        delivery_note_items.append(delivery_note_item)
    return delivery_note_items
    

def create_travel_item(address, report_doc=None, work_position=None):

    address_doc = frappe.get_doc("Address",address)
    item_name = address_doc.travel_costs_item
    if item_name:
        item = frappe.get_doc("Item",item_name)
        doc_args = {
            "doctype": "Delivery Note Item",
            "item_code": item_name,
            "qty": 1,
        }
        if report_doc and work_position:
            doc_args["agains_service_report"] = report_doc.name
            doc_args["custom_created_from_service_report_item"] = work_position.name
        delivery_note_item = frappe.get_doc(doc_args)
        return delivery_note_item
    else:
        return False
    


@frappe.whitelist()
def get_preferred_customer_address(customer):
    """Return the address to prefill on a Service Report for the given customer,
    honouring Fieldservice Settings:
      - default_address_type: "Rechnungsadresse" (is_primary_address) or
        "Lieferadresse" (is_shipping_address)
      - enable_address_fallback: if no address of the preferred type is flagged,
        fall back to the first linked address; otherwise return None.
    """
    if not customer:
        return None

    settings = frappe.get_single("Fieldservice Settings")
    pref = settings.get("default_address_type") or "Rechnungsadresse"
    flag = "is_shipping_address" if pref == "Lieferadresse" else "is_primary_address"
    fallback = settings.get("enable_address_fallback")

    base_filters = [
        ["Dynamic Link", "link_doctype", "=", "Customer"],
        ["Dynamic Link", "link_name", "=", customer],
        ["disabled", "=", 0],
    ]

    flagged = frappe.get_all(
        "Address",
        filters=base_filters + [[flag, "=", 1]],
        order_by="modified desc",
        pluck="name",
        limit=1,
    )
    if flagged:
        return flagged[0]

    if fallback:
        any_addr = frappe.get_all(
            "Address",
            filters=base_filters,
            order_by="creation asc",
            pluck="name",
            limit=1,
        )
        return any_addr[0] if any_addr else None

    return None


def get_items_from_sr_items(items):
    delivery_note_items = []
    for item in items:
        print(item)
        #print(item.name)
        #print(item.item)
        #print(item.amount)

        delivery_note_item = frappe.get_doc({"doctype": "Delivery Note Item",
                                                "item_code": item.item_code,
                                                "description": item.item_name,
                                                "qty": item.qty
                                                })
        delivery_note_items.append(delivery_note_item)
    return delivery_note_items


def get_item_from_surcharge_in_percent(surcharge_dict,employee):
    delivery_note_items = []
    
    #surcharge_dict = check_surcharge(service_report)
    for el in surcharge_dict:
        if el.surcharge_in_percent != "0" and el.surcharge_in_percent != "None":
            #surcharge_item = frappe.get_all("Item", filters = {"item_name": "Arbeiten außerhalb der Arbeitszeit, Zuschlag"}, fields = ["item_code", "item_name"])
            employee_surcharge_item = frappe.get_all('Employee Item Assignment', 
                                    filters={'employee': employee,
                                            'service_type': "Surcharge"},
                                    fields=['name', 'item']
                                    )
            surcharge_item = frappe.get_doc("Item", employee_surcharge_item[0].item)
            if surcharge_item:
                print("surcharge_item")
                print(surcharge_item)
                item_code = surcharge_item.name
                
                a = surcharge_item.description.strip("<p><div>").strip("</p></div>") + " "+ el.surcharge_in_percent + "%"
                print(a)
                # print(surcharge_item.item_code)
                # print(surcharge_item.item_name)
                delivery_note_item = frappe.get_doc({"doctype": "Delivery Note Item",
                                                    "item_name": surcharge_item.item_name,
                                                    "item_code": item_code,
                                                    "description":a,
                                                    "qty": el.qty,
                                                    "uom": surcharge_item.stock_uom,
                                                    "conversion_factor": 1,
                                                    "parenttype": "Delivery Note",
                                                    "rate": float(el.surcharge_in_percent)/100
                                                    })
                                                 
                #print(delivery_note_item.description)
                delivery_note_item.description = get_surcharge_item_description(item_code,a,el.begin, el.end)
                print("Description")
                print(delivery_note_item.description)
                delivery_note_items.append(delivery_note_item)
                
    print(delivery_note_items)
    return delivery_note_items
# def get_item_from_sur_per_hour(report_doc):
#     delivery_note_items = []
#     surcharge_dict = get_surcharge(report_doc)
#     for el in surcharge_dict:   

#         if el.surcharge_per_hour != '0'and el.surcharge_per_hour != '' and el.surcharge_per_hour != 0:
#             #print(el.surcharge_per_hour)
#             surcharge_item = frappe.get_all("Item", filters = {"item_name": "Arbeiten außerhalb der regulären Arbeitszeit, Zuschlag pro Stunde"}, fields = ["item_code", "item_name"])
#             #print(surcharge_item)
#             a = surcharge_item[0]["item_name"] +": " + str(el.surcharge_per_hour) + " Euro"
#             # print(surcharge_item.item_code)
#             # print(surcharge_item.item_name)
#             delivery_note_item = frappe.get_doc({"doctype": "Delivery Note Item",
#                                                 "item_code": surcharge_item[0]["item_code"],
#                                                 "description":a,
#                                                 "qty": el.qty,
#                                                 "rate": el.surcharge_per_hour 

#                                                 })
#             print(delivery_note_item.description)
#             delivery_note_item.description = get_surcharge_item_description(surcharge_item[0]["item_code"],a, el.begin, el.end)
#             delivery_note_items.append(delivery_note_item)
#     return delivery_note_items
# def get_item_from_sur_per_assignment(report_doc):
#     delivery_note_items = []
#     surcharge_dict = get_surcharge(report_doc)
#     for el in surcharge_dict:   

#         if el.surcharge_per_assignment != '0'and el.surcharge_per_assignment != '' and el.surcharge_per_assignment != 0:
#             #print(el.surcharge_per_assignment)
#             surcharge_item = frappe.get_all("Item", filters = {"item_name": "Arbeiten außerhalb der regulären Arbeitszeit, Zuschlag pro Einsatz"}, fields = ["item_code", "item_name"])
#             #print("surcharge_item")
#             #print(surcharge_item)
    
        
#             a =surcharge_item[0]["item_name"] +": " + str(el.surcharge_per_assignment) + " Euro"
#             # print(surcharge_item.item_code)
#             # print(surcharge_item.item_name)
#             delivery_note_item = frappe.get_doc({"doctype": "Delivery Note Item",
#                                                 "item_code": surcharge_item[0]["item_code"],
#                                                 "description":a,
#                                                 "qty": 1,
#                                                 "rate": el.surcharge_per_assignment 

#                                                 })
#             #print(delivery_note_item.description)
#             delivery_note_item.description = get_surcharge_item_description(surcharge_item[0]["item_code"],a, el.begin, el.end)
#             delivery_note_items.append(delivery_note_item)
#             break
#     return delivery_note_items
        
def create_delivery_note_items(items):
    pass

def apply_tax_template(doc):
    """Server-side, ERPNext may leave the rows of the tax template out and only add 0 % rows
    for the accounts of the item tax templates. Items without their own template are then untaxed."""
    if not doc.taxes_and_charges:
        return False
    template = frappe.get_cached_doc("Sales Taxes and Charges Template", doc.taxes_and_charges)
    kept = [row for row in doc.taxes if not row.get("set_by_item_tax_template")]
    if not template.taxes or {row.account_head for row in kept} & {row.account_head for row in template.taxes}:
        return False
    doc.set("taxes", kept)
    doc.append_taxes_from_master()
    doc.append_taxes_from_item_tax_template()
    return True

@frappe.whitelist()
def create_delivery_note(service_report):
    
    report_doc = frappe.get_doc("Service Report", service_report)
    
    if not report_doc.delivery_note:
        items = []

        if(len(report_doc.work) > 0):
            items = items + get_items_from_sr_work(report_doc.work, report_doc)
        if(len(report_doc.items) > 0):
            items = items + get_items_from_sr_items(report_doc.items)
           
        #print("items vorher------")
        for item in report_doc.items:
            print(item.item_code, item.name, item.qty)


        if len(items) > 0:
            delivery_note_doc = frappe.get_doc({"doctype": "Delivery Note",
                                                "title": "Lieferschein zu " + report_doc.name,
                                                "customer": report_doc.customer,
                                                "status": "Draft",
                                                "company": frappe.get_doc("Global Defaults").default_company,
                                                "delivery_note_introduction_text": "Lieferschein zu Serviceprotokoll " + report_doc.name,
                                                })
            #print(delivery_note_doc.customer)
            
            print("items zu dn------")
            for item in items:
                delivery_note_doc.append("items", item)
                print(item.item_code, item.name, item.qty)


            
            #debug
            print("items nachher------")
            for item in delivery_note_doc.items:
                print(item.item_code, item.name, item.qty)

            DN = frappe.get_doc("Delivery Note", delivery_note_doc.insert().name)
            needs_save = restore_delivery_note_discounts(DN, report_doc)
            if apply_tax_template(DN):
                needs_save = True
            if needs_save:
                DN.save()
            report_doc.delivery_note = DN.name
            report_doc.status = "Delivered"
            report_doc.save()
            frappe.msgprint(_("Delivery note <a href=\"/app/delivery-note/{0}\">{1}</a> created.").format(DN.name, DN.name))
            #frappe.msgprint("Lieferschein <a href=\"/app/delivery-note/" + DN.name + "\">" + DN.name + "</a> erstellt.")
            return True

        else:
            frappe.throw(_('No billable items available.'))
    else:
        frappe.msgprint(_("Delivery note <a href=\"/app/delivery-note/{0}\">{1}</a> already exists.").format(report_doc.delivery_note, report_doc.delivery_note))
        #frappe.msgprint("Lieferschein <a href=\"/app/delivery-note/" + report_doc.delivery_note + "\">" + report_doc.delivery_note + "</a> bereits vorhanden.")
        return False
        
def get_datetime_from_timedelta(time_delta_list,date_string):
    s_l_date =[]
    for x in time_delta_list:
        x_date = x.from_time
        s_l_d_st = date_string + " " + str(x_date)
        s_l_d_dt = datetime.strptime(s_l_d_st, '%d.%m.%Y %H:%M:%S')
        x.update({"from_time" : s_l_d_dt})
        s_l_date.append(x)
        #print(s_l_date)
    return s_l_date

@frappe.whitelist()
def insert_surchargs_in_delivery_note(service_report):
    a = create_delivery_note(service_report)
    if a:
        service_report_doc = frappe.get_doc("Service Report", service_report)
        employee = service_report_doc.employee
        # Effective employee per work position (override or header), keyed by work position name
        wp_employee_map = {wp.name: (wp.employee or service_report_doc.employee) for wp in service_report_doc.work}
        wp_map = {wp.name: wp for wp in service_report_doc.work}
        delivery_note = frappe.get_doc("Delivery Note", service_report_doc.delivery_note)
        customer_doc = frappe.get_doc("Customer", delivery_note.customer)
        surcharges_fur_current_surcharge_Determination = get_surcharges_fur_current_surcharge_Determination(customer_doc)
        # No surcharge rules configured (e.g. Customer.surcharge_determination == "None"):
        # the delivery note is already complete, skip surcharge processing.
        if not surcharges_fur_current_surcharge_Determination:
            return
        delivery_note_items = delivery_note.items
        delivery_note_items_copy = delivery_note_items.copy()
        work_items = [i for i in delivery_note_items_copy if i.agains_service_report and i.service_report_item_begin]
        holidays = get_public_holidays(
            min(i.service_report_item_begin for i in work_items) - timedelta(days=7),
            max(i.service_report_item_end or i.service_report_item_begin for i in work_items) + timedelta(days=2),
            delivery_note.company) if work_items else {}
        delivery_note.ignore_pricing_rule = 1
        
        count = 0
        index = 0
        while index < len(delivery_note_items_copy):
            item = delivery_note_items_copy[index]
            count += 1
            item.idx = count
            price = item.rate
            work_position = wp_map.get(item.against_service_report_item)
            discount = get_work_discount(work_position) if item.get("service_report_discount_reason") else 0
            if discount:
                price = item.price_list_rate
            
            if item.agains_service_report and item.ignore_surcharges == 0 and item.service_report_item_begin:
                surcharges_timeline, relevant_surcharge_dict = get_surcharges_timeline(surcharges_fur_current_surcharge_Determination, item, holidays)
                sorted_work_time_line = add_work_data_to_timeline(surcharges_timeline, item)
                start_surcharge = get_start_surcharge(surcharges_timeline, item)
                surcharge_dict = create_surcharge_dict_for_work(relevant_surcharge_dict, sorted_work_time_line, start_surcharge, delivery_note)
                wp_employee = wp_employee_map.get(item.against_service_report_item, employee)
                surcharge_item = get_item_from_surcharge_in_percent(surcharge_dict, wp_employee)

                if len(surcharge_item) > 0:
                    for el in surcharge_item:
                        count += 1
                        el.rate = el.rate * price
                        if discount:
                            el.price_list_rate = el.rate
                            el.rate = 0
                            el.discount_percentage = discount
                            el.service_report_discount_reason = item.service_report_discount_reason
                            if work_position.discount_note:
                                el.description = (el.description or "") + "<br><b>" + escape_html(work_position.discount_note) + "</b>"
                        el.idx = count
                        el.custom_created_from_service_report_item = item.name
                        delivery_note.append("items", el)
                        print(f"Added surcharge item {el} after item index {index}")
            
            index += 1
        
        delivery_note.save()




def get_surcharges_fur_current_surcharge_Determination(customer_doc):
    #Alle zu berücksichtigenden Zuschläge je nach Einstellung beim Kunden ermitteln
    fields = ["weekday","from_time", "surcharge_in_percent", "surcharge_per_hour","surcharge_per_assignment"]
    
    if customer_doc.surcharge_determination == "None":
        return []
    if customer_doc.surcharge_determination == "Specific":
        return frappe.get_all(
            "Service Report Surcharge", 
            filters={"customer": customer_doc.name}, 
            fields = fields) 
    if customer_doc.surcharge_determination == "Global":
        
        a= frappe.get_all(
            "Service Report Surcharge", 
            filters={"customer": ""},
            fields = fields)
        return(a)


def get_relevant_days(begin: datetime, end: datetime):
    days = []
    #gibt alle Tage Zurück, die für unsere Ermittlung relevant sein könnten.
    #wir brauchen (Begin - 6 Tage) bis (Ende + 1 Tage) damit alle Wochentagsbezogenen Regeln
    #mit Sicherheit abgebildet werden können
    no_of_days = (end.replace(hour=0, minute=0, second=0, microsecond=0) - begin.replace(hour=0, minute=0, second=0, microsecond=0)).days
    days_end = no_of_days + 2
    for x in range(-6, days_end):
        days.append((begin + timedelta(days=x)).replace(hour=0, minute=0, second=0, microsecond=0))
    
    return days


_WEEKLY_OFF_DESCRIPTIONS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"}


def _is_holiday_rule(surcharge):
    return (surcharge.weekday or "").strip().lower() == "public holiday"


def get_public_holidays(start, end, company=None):
    """Gesetzliche Feiertage {date: Bezeichnung} aus den ERPNext Holiday Lists.
    Wochenend-Einträge (weekly_off oder nur Wochentagsname als Bezeichnung) zählen nicht.
    Decken mehrere Listen ein Datum ab, gewinnt die Default-Liste der Firma."""
    from frappe.utils import getdate, strip_html
    rows = frappe.db.sql("""
        select h.holiday_date, h.description, hl.name as list_name
        from `tabHoliday` h join `tabHoliday List` hl on hl.name = h.parent
        where h.holiday_date between %s and %s
          and h.holiday_date between hl.from_date and hl.to_date
          and ifnull(h.weekly_off, 0) = 0
    """, (getdate(start), getdate(end)), as_dict=True)
    preferred = frappe.db.get_value("Company", company, "default_holiday_list") if company else None
    by_date = {}
    for r in rows:
        desc = strip_html(r.description or "").strip()
        if desc.lower() in _WEEKLY_OFF_DESCRIPTIONS:
            continue
        by_date.setdefault(r.holiday_date, {})[r.list_name] = desc or _("Public holiday")
    return {d: lists.get(preferred) or next(iter(lists.values())) for d, lists in by_date.items()}


def get_surcharges_timeline(surcharges_fur_current_surcharge_Determination, work_position, holidays=None):
    #Gibt die timeline und die für die timeline relevanten Zuschläge zurück
    #An Feiertagen ersetzen die "Public holiday"-Regeln die Regeln des Wochentags.
    projected_timeline = []
    relevant_surcharge_dict = []
    relevant_days = get_relevant_days(work_position.service_report_item_begin, work_position.service_report_item_end)
    if holidays is None:
        holidays = get_public_holidays(relevant_days[0], relevant_days[-1])
    holiday_rules = [s for s in surcharges_fur_current_surcharge_Determination if _is_holiday_rule(s)]
    weekday_rules = [s for s in surcharges_fur_current_surcharge_Determination if not _is_holiday_rule(s)]

    for rwd in relevant_days:
        if holiday_rules and rwd.date() in holidays:
            day_rules = holiday_rules
        else:
            day_rules = [s for s in weekday_rules if s.weekday == rwd.strftime('%A')]
        for surcharge in day_rules:
            a = rwd + surcharge.from_time
            projected_timeline.append(a)
            sur = surcharge.copy()
            sur.update({"from_time" : a})
            relevant_surcharge_dict.append(sur)
    
    sorted_projected_timeline = sorted(projected_timeline)
    # print("projected_timeline")
    # print(projected_timeline)
    # print("relevant_surcharge_dict")
    # print(relevant_surcharge_dict)
    return [sorted_projected_timeline, relevant_surcharge_dict]


def add_work_data_to_timeline(sorted_projected_timeline ,work_position):
    #Gibt die für die Berechnung relevante sortierte timeline zurück inklusive work.end und work.begin
    work_time_line = [x for x in sorted_projected_timeline if x > work_position.service_report_item_begin and x < work_position.service_report_item_end ]
    work_time_line += [work_position.service_report_item_begin,work_position.service_report_item_end]
    sorted_work_time_line = sorted(work_time_line)
    print("work_time_line")
    print(sorted_work_time_line)
    return sorted_work_time_line


def get_start_surcharge(sorted_projected_timeline,work_position):
    #Gibt die start surcharge zurück
    res = [x for x in sorted_projected_timeline if x <= work_position.service_report_item_begin]
    start_surcharge = max(res)
    print(start_surcharge)
    return start_surcharge

def create_surcharge_dict_for_work(relevant_surcharge_dict,sorted_work_time_line,start_surcharge, report_doc):
    #Gibt eine Liste von Dictionaries mit zu berechnenden Zuschlägen zurück

    surcharge_dict_list = []

    for el in sorted_work_time_line:
        if el == min(sorted_work_time_line):
            previous_element = start_surcharge
        else:
            previous_element= el
        index_previous_el = next((i for i, x in enumerate(relevant_surcharge_dict) if x["from_time"] == previous_element), None)
        next_el = sorted_work_time_line[sorted_work_time_line.index(el)+1]
        surcharge_dict = relevant_surcharge_dict[index_previous_el]
        qty = get_amount_of_hours(el, next_el)
        surcharge_dict["qty"] = qty
        surcharge_dict["begin"] = el
        surcharge_dict["end"] = next_el
        surcharge_dict_list.append(surcharge_dict)
        if next_el == max(sorted_work_time_line):
            break
    print('####****neu erzegt####')
    print(surcharge_dict_list)

    return surcharge_dict_list


def get_surcharge_segments(customer, begin, end, company=None):
    """Zuschlagsabschnitte eines Arbeitszeitraums laut gültiger Staffel des Kunden
    (gleiche Rechnung wie beim Lieferschein). Leer, wenn der Kunde keine Zuschläge hat."""
    from frappe.utils import flt, get_datetime
    rules = get_surcharges_fur_current_surcharge_Determination(frappe.get_cached_doc("Customer", customer))
    begin, end = get_datetime(begin), get_datetime(end)
    if not rules or not begin or not end or end <= begin:
        return []
    position = frappe._dict(service_report_item_begin=begin, service_report_item_end=end)
    holidays = get_public_holidays(begin - timedelta(days=7), end + timedelta(days=2), company)
    timeline, relevant = get_surcharges_timeline(rules, position, holidays)
    segments = create_surcharge_dict_for_work(
        relevant, add_work_data_to_timeline(timeline, position), get_start_surcharge(timeline, position), None)
    return [{
        "begin": seg.begin,
        "end": seg.end,
        "hours": seg.qty,
        "percent": flt(seg.surcharge_in_percent) if seg.surcharge_in_percent not in (None, "", "None") else None,
        "rule_weekday": seg.weekday,
        "holiday": holidays.get(seg.begin.date()),
    } for seg in segments]


# =============================================================================
# Service Report Work Times Calendar API
# =============================================================================

@frappe.whitelist()
def get_service_report_work_times(start, end, employees=None):
    """
    Holt Service Report Work Einträge für den Kalender.

    Args:
        start: Start-Datum (ISO Format YYYY-MM-DD)
        end: End-Datum (ISO Format YYYY-MM-DD)
        employees: JSON-Liste von Employee-Namen oder None für aktuellen User

    Returns:
        Liste von Events für FullCalendar
    """
    # Wenn keine Employees angegeben, aktuellen User ermitteln
    if not employees:
        current_user = frappe.session.user
        employee = frappe.db.get_value("Employee", {"user_id": current_user}, "name")
        if not employee:
            return []
        employees = [employee]
    else:
        if isinstance(employees, str):
            employees = json.loads(employees)

    if not employees:
        return []

    # SQL Query für Service Report Work mit Parent-Daten
    events = frappe.db.sql("""
        SELECT
            srw.name as id,
            srw.begin as start,
            srw.end as end,
            srw.description,
            srw.hours,
            srw.service_type,
            srw.parent as service_report,
            sr.customer,
            sr.customer_name,
            sr.titel as title,
            COALESCE(srw.employee, sr.employee) as employee,
            e.employee_name
        FROM `tabService Report Work` srw
        INNER JOIN `tabService Report` sr ON srw.parent = sr.name
        INNER JOIN `tabEmployee` e ON COALESCE(srw.employee, sr.employee) = e.name
        WHERE srw.begin >= %(start)s
        AND srw.begin <= %(end)s
        AND COALESCE(srw.employee, sr.employee) IN %(employees)s
        ORDER BY srw.begin
    """, {
        "start": start,
        "end": end,
        "employees": tuple(employees)
    }, as_dict=True)

    # Events für FullCalendar formatieren
    formatted_events = []
    for event in events:
        formatted_events.append({
            "id": event.id,
            "title": f"{event.customer_name}: {event.title or 'Arbeitszeit'}",
            "start": event.start.isoformat() if event.start else None,
            "end": event.end.isoformat() if event.end else None,
            "customer": event.customer,
            "customer_name": event.customer_name,
            "extendedProps": {
                "description": event.description,
                "service_report": event.service_report,
                "customer": event.customer,
                "customer_name": event.customer_name,
                "employee": event.employee,
                "employee_name": event.employee_name,
                "hours": event.hours,
                "service_type": event.service_type,
                "title": event.title
            }
        })

    return formatted_events


@frappe.whitelist()
def get_technicians():
    """
    Holt alle aktiven Techniker (Employees mit User-Verknüpfung).

    Returns:
        Liste von Employees mit name und employee_name
    """
    employees = frappe.get_all(
        "Employee",
        filters={"status": "Active", "user_id": ["is", "set"]},
        fields=["name", "employee_name", "user_id"],
        order_by="employee_name"
    )

    return employees


@frappe.whitelist()
def get_current_employee():
    """
    Ermittelt den Employee des aktuell eingeloggten Users.

    Returns:
        Dict mit Employee-Name und employee_name oder None
    """
    current_user = frappe.session.user
    employee = frappe.db.get_value(
        "Employee",
        {"user_id": current_user},
        ["name", "employee_name"],
        as_dict=True
    )
    return employee

